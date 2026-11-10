"""Sessions: starting, advancing and ending a poll for a group, and finding them again.

The live state of a running session sits in Redis (see `keys`); this module moves it in and out.
"""
import json
import random
import sqlite3

from . import keys
from .db import now
from .errors import PollanError
from .flush import flush


def _session(db, sid):
    row = db.execute("SELECT * FROM sessions WHERE session_id = ?", (sid,)).fetchone()
    if not row:
        raise PollanError(f"no session {sid}")
    return row


def question_ids(db, sid):
    """Question ids of the session's poll, in order."""
    return [r["question_id"] for r in db.execute(
        "SELECT q.question_id FROM questions q JOIN sessions s ON s.poll_id = q.poll_id "
        "WHERE s.session_id = ? ORDER BY q.position", (sid,))]


def list_sessions(db):
    """Every session, newest first, with how many of the group's members took part."""
    rows = db.execute(
        "SELECT s.session_id, p.title, s.group_name, s.status, s.start_time, s.end_time, "
        "(SELECT COUNT(DISTINCT a.user_email) FROM answers a WHERE a.session_id = s.session_id) AS present, "
        "(SELECT COUNT(*) FROM groups g WHERE g.group_name = s.group_name) AS total "
        "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id ORDER BY s.session_id DESC").fetchall()
    return [dict(r) for r in rows]


def session_info(db, sid):
    """A session's basics for the host screen (with its poll title and question count), or None."""
    row = db.execute(
        "SELECT s.session_id, s.group_name, s.status, p.title, "
        "(SELECT COUNT(*) FROM questions q WHERE q.poll_id = s.poll_id) AS n_questions "
        "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id WHERE s.session_id = ?", (sid,)).fetchone()
    return dict(row) if row else None


def group_sizes(db):
    return [dict(x) for x in db.execute(
        "SELECT group_name, COUNT(*) AS size FROM groups GROUP BY group_name ORDER BY group_name")]


def running_session_ids(db):
    return [row["session_id"] for row in db.execute(
        "SELECT session_id FROM sessions WHERE status = 'running' ORDER BY session_id")]


def group_members(db, group_name):
    return [row["email"] for row in db.execute(
        "SELECT email FROM groups WHERE group_name = ? ORDER BY email", (group_name,))]


def outsiders(db, group_name):
    """Regular users who are not in the group."""
    return [row["email"] for row in db.execute(
        "SELECT email FROM users WHERE role = 'user' AND email NOT IN "
        "(SELECT email FROM groups WHERE group_name = ?) ORDER BY email", (group_name,))]


def find_running_session(db, email):
    """The newest running session of any group the user belongs to, or None."""
    row = db.execute(
        "SELECT s.session_id FROM sessions s JOIN groups g ON g.group_name = s.group_name "
        "WHERE g.email = ? AND s.status = 'running' ORDER BY s.session_id DESC LIMIT 1", (email,)).fetchone()
    return row["session_id"] if row else None


def start_session(db, r, poll_id, group_name):
    """Create a running session of the poll for the group and open its first question."""
    if not db.execute("SELECT 1 FROM polls WHERE poll_id = ?", (poll_id,)).fetchone():
        raise PollanError(f"no poll with id {poll_id!r}")
    members = group_members(db, group_name)
    if not members:
        raise PollanError(f"no group named {group_name!r}")
    try:  # the unique index one_running_per_group is what guarantees a single running session per group
        with db:
            sid = db.execute(
                "INSERT INTO sessions (poll_id, group_name, status, start_time) VALUES (?, ?, 'running', ?)",
                (poll_id, group_name, now()),
            ).lastrowid
    except sqlite3.IntegrityError:
        running = db.execute("SELECT session_id FROM sessions WHERE group_name = ? AND status = 'running'",
                             (group_name,)).fetchone()
        raise PollanError(f"group {group_name!r} already has a running session ({running['session_id']})")
    r.sadd(keys.members(sid), *members)
    open_question(db, r, sid, question_ids(db, sid)[0])
    return sid


def open_question(db, r, sid, qid):
    q = db.execute("SELECT * FROM questions WHERE question_id = ?", (qid,)).fetchone()
    ts = now()
    with db:
        db.execute("INSERT INTO session_questions (session_id, question_id, opened_at) VALUES (?, ?, ?)",
                   (sid, qid, ts))
        db.execute("UPDATE sessions SET current_question_id = ? WHERE session_id = ?", (qid, sid))
    # what students receive: never the correct answers
    payload = {"question_id": qid, "position": q["position"], "type": q["type"],
               "prompt": q["prompt"], "options": json.loads(q["answers"])}
    if q["type"] == "order":
        # the items are stored in the correct order; students get them shuffled, each with its stored index
        ids = list(range(len(payload["options"])))
        while ids == sorted(ids):
            random.shuffle(ids)
        payload["ids"] = ids
        payload["options"] = [payload["options"][i] for i in ids]
    # "correct" sits beside the student payload, in the host-only part of the state
    r.hset(keys.state(sid), mapping={"status": "running", "current_question_id": qid, "opened_at": ts,
                                  "question": json.dumps(payload), "correct": q["correct"] or "[]"})
    r.publish(keys.events(sid), json.dumps({"event": "question_changed", "question_id": qid}))


def next_question(db, r, sid):
    """Close the current question and open the next. Ends the session after the last one (returns None)."""
    sess = _session(db, sid)
    if sess["status"] != "running":
        raise PollanError(f"session {sid} is not running")
    r.hset(keys.state(sid), "current_question_id", "")  # stop accepting answers, then flush what was accepted
    flush(db, r, sid)
    qids = question_ids(db, sid)
    idx = qids.index(sess["current_question_id"])
    with db:
        db.execute("UPDATE session_questions SET closed_at = ? WHERE session_id = ? AND question_id = ?",
                   (now(), sid, sess["current_question_id"]))
    if idx + 1 >= len(qids):
        end_session(db, r, sid)
        return None
    open_question(db, r, sid, qids[idx + 1])
    return qids[idx + 1]


def end_session(db, r, sid):
    """Final flush of everything in Redis, mark the session ended, and drop its Redis keys."""
    sess = _session(db, sid)
    if sess["status"] != "running":
        return
    r.hset(keys.state(sid), mapping={"status": "ended", "current_question_id": ""})
    flush(db, r, sid, full=True)
    ts = now()
    with db:
        db.execute("UPDATE session_questions SET closed_at = ? WHERE session_id = ? AND closed_at IS NULL",
                   (ts, sid))
        db.execute("UPDATE sessions SET status = 'ended', end_time = ?, current_question_id = NULL "
                   "WHERE session_id = ?", (ts, sid))
    r.publish(keys.events(sid), json.dumps({"event": "ended"}))
    leftover = list(r.scan_iter(keys.session_pattern(sid)))
    if leftover:
        r.delete(*leftover)


def recover(db, r):
    """Boot recovery: force-end sessions left running (crash / unplug) after flushing Redis. Returns their ids."""
    ids = running_session_ids(db)
    for sid in ids:
        end_session(db, r, sid)
    return ids
