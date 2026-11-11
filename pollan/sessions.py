"""Sessions: starting, advancing and ending a poll for a group, finding them again, and resuming after a crash.

The live state of a running session sits in Redis (see `keys`); this module moves it in and out. A session
with no group (`group_name` NULL) is open to every signed-in user.
"""
import json
import sqlite3

from . import keys, qtypes
from .db import now
from .errors import Conflict, NotFound
from .flush import flush


def _session(db, sid):
    row = db.execute("SELECT * FROM sessions WHERE session_id = ?", (sid,)).fetchone()
    if not row:
        raise NotFound(f"no session {sid}")
    return row


def question_ids(db, sid):
    """Question ids of the session's poll, in order."""
    return [r["question_id"] for r in db.execute(
        "SELECT q.question_id FROM questions q JOIN sessions s ON s.poll_id = q.poll_id "
        "WHERE s.session_id = ? ORDER BY q.position", (sid,))]


def list_sessions(db):
    """Every session, newest first, with how many took part (out of the group, or of those who joined)."""
    rows = db.execute(
        "SELECT s.session_id, p.title, s.group_name, s.status, s.start_time, s.end_time, "
        "(SELECT COUNT(DISTINCT a.user_email) FROM answers a WHERE a.session_id = s.session_id) AS present, "
        "(SELECT COUNT(*) FROM groups g WHERE g.group_name = s.group_name) AS total "
        "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id ORDER BY s.session_id DESC").fetchall()
    out = [dict(r) for r in rows]
    for s in out:
        if s["group_name"] is None:
            s["total"] = s["present"]  # an open session has no roster
    return out


def session_info(db, sid):
    """A session's basics for the host screen (with its poll title and question count), or None."""
    row = db.execute(
        "SELECT s.session_id, s.poll_id, s.group_name, s.status, s.start_time, s.end_time, p.title, "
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
    """Regular users who are not in the group (nobody, for an open session)."""
    if group_name is None:
        return []
    return [row["email"] for row in db.execute(
        "SELECT email FROM users WHERE role = 'user' AND email NOT IN "
        "(SELECT email FROM groups WHERE group_name = ?) ORDER BY email", (group_name,))]


def participants(db, group_name):
    """Who may take part: the group's members, or every regular user for an open session."""
    if group_name is None:
        return [row["email"] for row in db.execute("SELECT email FROM users WHERE role = 'user' ORDER BY email")]
    return group_members(db, group_name)


def may_join(db, sid, email):
    sess = _session(db, sid)
    return sess["group_name"] is None or bool(db.execute(
        "SELECT 1 FROM groups WHERE group_name = ? AND email = ?", (sess["group_name"], email)).fetchone())


def find_running_session(db, email):
    """The newest running session the user may join (one of their groups', or an open one), or None."""
    row = db.execute(
        "SELECT session_id FROM sessions WHERE status = 'running' AND (group_name IS NULL OR group_name IN "
        "(SELECT group_name FROM groups WHERE email = ?)) ORDER BY session_id DESC LIMIT 1", (email,)).fetchone()
    return row["session_id"] if row else None


def start_session(db, r, poll_id, group_name=None):
    """Create a running session of the poll (for the group, or open to everyone) and open its first question."""
    group_name = group_name or None
    if not db.execute("SELECT 1 FROM polls WHERE poll_id = ?", (poll_id,)).fetchone():
        raise NotFound(f"no poll with id {poll_id!r}")
    if not db.execute("SELECT 1 FROM questions WHERE poll_id = ?", (poll_id,)).fetchone():
        raise Conflict("this poll has no questions")
    members = group_members(db, group_name) if group_name else []
    if group_name and not members:
        raise NotFound(f"no group named {group_name!r}")
    try:  # the unique index one_running_per_group is what guarantees a single running session per group
        with db:
            sid = db.execute(
                "INSERT INTO sessions (poll_id, group_name, status, start_time) VALUES (?, ?, 'running', ?)",
                (poll_id, group_name, now()),
            ).lastrowid
    except sqlite3.IntegrityError:
        running = db.execute("SELECT session_id FROM sessions WHERE group_name = ? AND status = 'running'",
                             (group_name,)).fetchone()
        raise Conflict(f"group {group_name!r} already has a running session ({running['session_id']})")
    if members:
        r.sadd(keys.members(sid), *members)
    open_question(db, r, sid, question_ids(db, sid)[0])
    return sid


def open_question(db, r, sid, qid):
    ts = now()
    with db:
        db.execute("INSERT INTO session_questions (session_id, question_id, opened_at) VALUES (?, ?, ?)",
                   (sid, qid, ts))
        db.execute("UPDATE sessions SET current_question_id = ? WHERE session_id = ?", (qid, sid))
    _publish_question(db, r, sid, qid, ts)


def _publish_question(db, r, sid, qid, opened_at):
    """Write the open question into the Redis state and tell every socket."""
    q = db.execute("SELECT * FROM questions WHERE question_id = ?", (qid,)).fetchone()
    sess = _session(db, sid)
    total = db.execute("SELECT COUNT(*) FROM questions WHERE poll_id = ?", (q["poll_id"],)).fetchone()[0]
    # what students receive: never the correct answers
    payload = {"question_id": qid, "position": q["position"], "total": total, "type": q["type"],
               "prompt": q["prompt"], "options": json.loads(q["answers"])}
    payload = qtypes.get(q["type"]).for_students(payload)
    # "correct" sits beside the student payload, in the host-only part of the state
    r.hset(keys.state(sid), mapping={"status": "running", "current_question_id": qid, "opened_at": opened_at,
                                  "question": json.dumps(payload), "correct": q["correct"] or "[]",
                                  "open": "1" if sess["group_name"] is None else ""})
    r.publish(keys.events(sid), json.dumps({"event": "question_changed", "question_id": qid}))


def next_question(db, r, sid):
    """Close the current question and open the next. The last question has no next: end the session instead."""
    sess = _session(db, sid)
    if sess["status"] != "running":
        raise Conflict(f"session {sid} has ended")
    qids = question_ids(db, sid)
    idx = qids.index(sess["current_question_id"])
    if idx + 1 >= len(qids):
        raise Conflict("no more questions: end the session to finish")
    r.hset(keys.state(sid), "current_question_id", "")  # stop accepting answers, then flush what was accepted
    flush(db, r, sid)
    with db:
        db.execute("UPDATE session_questions SET closed_at = ? WHERE session_id = ? AND question_id = ?",
                   (now(), sid, sess["current_question_id"]))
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


# --- after a crash -------------------------------------------------------------------------

def ensure_live(db, r, sid):
    """Rebuild a running session's Redis state from SQLite if Redis lost it. Returns True if it did.

    SQLite knows the open question and every flushed answer; those answers go back into Redis so the live view
    and each student's saved answer survive. Answers that were never flushed are gone with Redis.
    """
    sess = _session(db, sid)
    if sess["status"] != "running" or r.exists(keys.state(sid)):
        return False
    if sess["group_name"] and (members := group_members(db, sess["group_name"])):
        r.sadd(keys.members(sid), *members)
    qid = sess["current_question_id"] or question_ids(db, sid)[0]
    for row in db.execute("SELECT * FROM answers WHERE session_id = ?", (sid,)):
        if row["fingerprint"] is not None:
            r.sadd(keys.device(sid, row["fingerprint"]), row["user_email"])
        if row["question_id"] == qid:
            r.hset(keys.answers(sid, qid), row["user_email"], json.dumps(
                {"s": row["submission"], "ts": row["timestamp"], "fp": row["fingerprint"]}))
    _reopen(db, r, sid, qid)
    return True


def _reopen(db, r, sid, qid):
    row = db.execute("SELECT opened_at FROM session_questions WHERE session_id = ? AND question_id = ?",
                     (sid, qid)).fetchone()
    with db:
        if row is None:
            db.execute("INSERT INTO session_questions (session_id, question_id, opened_at) VALUES (?, ?, ?)",
                       (sid, qid, now()))
        db.execute("UPDATE session_questions SET closed_at = NULL WHERE session_id = ? AND question_id = ?",
                   (sid, qid))
        db.execute("UPDATE sessions SET current_question_id = ? WHERE session_id = ?", (qid, sid))
    _publish_question(db, r, sid, qid, row["opened_at"] if row else now())


def resume(db, r):
    """Boot: pick up every session a crash left running, so the host can continue or end it. Returns their ids.

    Redis normally still has them (append-only file). If it lost them, they are rebuilt from SQLite. If the
    crash came in the middle of moving to the next question, the question SQLite has open is opened again.
    """
    ids = running_session_ids(db)
    for sid in ids:
        if ensure_live(db, r, sid):
            continue
        sess = _session(db, sid)
        if r.hget(keys.state(sid), "current_question_id") != str(sess["current_question_id"]):
            _reopen(db, r, sid, sess["current_question_id"] or question_ids(db, sid)[0])
    return ids


def recover(db, r):
    """Force-end sessions left running (crash / unplug) after flushing Redis. Returns their ids."""
    ids = running_session_ids(db)
    for sid in ids:
        end_session(db, r, sid)
    return ids
