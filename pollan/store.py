"""Poll / session logic over SQLite (long-term) and Redis (live).

Redis keys (all per session):
    session:{id}:state             hash   status, current_question_id, opened_at, question (JSON, no answers key)
    session:{id}:members           set    emails allowed to receive questions and answer
    session:{id}:q:{qid}:answers   hash   email -> JSON {"s": submission, "ts": ..., "fp": ...}
    session:{id}:dirty             set    "qid:email" entries changed since the last flush
    session:{id}:events            pubsub question_changed / answer / ended
"""
import json
import logging
import random
import sqlite3
import threading
from datetime import datetime, timezone

from . import config
from .db import connect
from .parser import parse_markdown

log = logging.getLogger("pollan")

OK = "ok"
NOT_MEMBER = "not_member"
CLOSED = "closed"
INVALID = "invalid"


class PollanError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def k_state(sid):
    return f"session:{sid}:state"


def k_members(sid):
    return f"session:{sid}:members"


def k_answers(sid, qid):
    return f"session:{sid}:q:{qid}:answers"


def k_dirty(sid):
    return f"session:{sid}:dirty"


def k_events(sid):
    return f"session:{sid}:events"


# --- polls ---------------------------------------------------------------------------------

def default_creator(db):
    row = db.execute("SELECT email FROM users WHERE role = 'host' ORDER BY email LIMIT 1").fetchone()
    if not row:
        raise PollanError("no host user in the database; run `pollan.py seed` first")
    return row["email"]


def upload_poll(db, text, creator_email):
    """Parse md text and save it as a poll with its questions. Returns the poll_id."""
    title, questions = parse_markdown(text)
    if db.execute("SELECT 1 FROM polls WHERE title = ?", (title,)).fetchone():
        raise PollanError(f"a poll titled {title!r} already exists")
    if not db.execute("SELECT 1 FROM users WHERE email = ?", (creator_email,)).fetchone():
        raise PollanError(f"unknown creator {creator_email!r}")
    with db:
        poll_id = db.execute(
            "INSERT INTO polls (title, created_at, creator_email) VALUES (?, ?, ?)",
            (title, now(), creator_email),
        ).lastrowid
        db.executemany(
            "INSERT INTO questions (poll_id, position, prompt, type, answers, correct) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (poll_id, q.position, q.prompt, q.type, json.dumps(q.options),
                 None if q.correct is None else json.dumps(q.correct))
                for q in questions
            ],
        )
    return poll_id


# --- sessions ------------------------------------------------------------------------------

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


def start_session(db, r, title, group_name):
    """Create a running session of the poll for the group and open its first question."""
    poll = db.execute("SELECT poll_id FROM polls WHERE title = ?", (title,)).fetchone()
    if not poll:
        raise PollanError(f"no poll titled {title!r}")
    members = group_members(db, group_name)
    if not members:
        raise PollanError(f"no group named {group_name!r}")
    running = db.execute(
        "SELECT session_id FROM sessions WHERE group_name = ? AND status = 'running'", (group_name,)).fetchone()
    if running:
        raise PollanError(f"group {group_name!r} already has a running session ({running['session_id']})")
    try:
        with db:
            sid = db.execute(
                "INSERT INTO sessions (poll_id, group_name, status, start_time) VALUES (?, ?, 'running', ?)",
                (poll["poll_id"], group_name, now()),
            ).lastrowid
    except sqlite3.IntegrityError:
        raise PollanError(f"group {group_name!r} already has a running session")
    r.sadd(k_members(sid), *members)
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
    r.hset(k_state(sid), mapping={"status": "running", "current_question_id": qid, "opened_at": ts,
                                  "question": json.dumps(payload), "correct": q["correct"] or "[]"})
    r.publish(k_events(sid), json.dumps({"event": "question_changed", "question_id": qid}))


def next_question(db, r, sid):
    """Close the current question and open the next. Ends the session after the last one (returns None)."""
    sess = _session(db, sid)
    if sess["status"] != "running":
        raise PollanError(f"session {sid} is not running")
    r.hset(k_state(sid), "current_question_id", "")  # stop accepting answers, then flush what was accepted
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
    r.hset(k_state(sid), mapping={"status": "ended", "current_question_id": ""})
    flush(db, r, sid, full=True)
    ts = now()
    with db:
        db.execute("UPDATE session_questions SET closed_at = ? WHERE session_id = ? AND closed_at IS NULL",
                   (ts, sid))
        db.execute("UPDATE sessions SET status = 'ended', end_time = ?, current_question_id = NULL "
                   "WHERE session_id = ?", (ts, sid))
    r.publish(k_events(sid), json.dumps({"event": "ended"}))
    keys = list(r.scan_iter(f"session:{sid}:*"))
    if keys:
        r.delete(*keys)


def recover(db, r):
    """Boot recovery: force-end sessions left running (crash / unplug) after flushing Redis. Returns their ids."""
    ids = running_session_ids(db)
    for sid in ids:
        end_session(db, r, sid)
    return ids


# --- students ------------------------------------------------------------------------------

def get_current_question(r, sid, email):
    """The open question as a student receives it, or None if they are not in the session's group."""
    state = r.hgetall(k_state(sid))
    if not state or state.get("status") != "running":
        return None
    if not r.sismember(k_members(sid), email):
        log.warning("session %s: %s is not a member, question not sent", sid, email)
        return None
    if not state.get("current_question_id"):
        return None
    return json.loads(state["question"])


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _normalise(question, submission):
    """The stored form of a submission, or None if it is invalid for the question.

    Everything except free response is stored as a JSON list: mcq [i], msq [i, j, ...], slider [value],
    order [item index, ...] in the student's order.
    """
    kind = question["type"]
    if kind == "frq":
        if not isinstance(submission, str):
            return None
        text = submission.strip()
        if not text or len(text) > config.FRQ_MAX_CHARS:
            return None
        return text
    picks = [submission] if _is_int(submission) else submission
    if not isinstance(picks, (list, tuple)) or not picks or not all(_is_int(p) for p in picks):
        return None
    if kind in ("mcq", "msq"):
        if not all(0 <= p < len(question["options"]) for p in picks):
            return None
        if kind == "mcq" and len(set(picks)) != 1:
            return None
        return json.dumps(sorted(set(picks)))
    if kind == "slider":
        lo, hi = question["options"]
        return json.dumps(list(picks)) if len(picks) == 1 and lo <= picks[0] <= hi else None
    if kind == "order":
        return json.dumps(list(picks)) if sorted(picks) == sorted(question["ids"]) else None
    return None


def tally(question, correct, submissions):
    """The bars for a choice-type question: {"labels", "counts", "good"} (good = indexes of the right bars).

    `submissions` are the decoded JSON lists. mcq/msq: one bar per option; slider: one bar per value from
    min to max; order: two bars (right order / other order). None for free response.
    """
    kind = question["type"]
    if kind in ("mcq", "msq"):
        labels, counts = list(question["options"]), [0] * len(question["options"])
        for sub in submissions:
            for i in sub:
                counts[i] += 1
        return {"labels": labels, "counts": counts, "good": list(correct)}
    if kind == "slider":
        lo, hi = question["options"]
        counts = [0] * (hi - lo + 1)
        for sub in submissions:
            counts[sub[0] - lo] += 1
        return {"labels": [str(v) for v in range(lo, hi + 1)], "counts": counts, "good": [correct[0] - lo]}
    if kind == "order":
        right = sum(1 for sub in submissions if list(sub) == list(correct))
        return {"labels": ["Correct order", "Other order"], "counts": [right, len(submissions) - right],
                "good": [0]}
    return None


def submit_answer(r, sid, qid, email, submission, fingerprint=None):
    """Record a student's answer in Redis (last write wins). Returns OK, NOT_MEMBER, CLOSED or INVALID."""
    state = r.hgetall(k_state(sid))
    if not state or state.get("status") != "running":
        return CLOSED
    if not r.sismember(k_members(sid), email):
        log.warning("session %s: rejected answer from non-member %s", sid, email)
        return NOT_MEMBER
    if str(qid) != state.get("current_question_id"):
        log.info("session %s: rejected late answer from %s for question %s", sid, email, qid)
        return CLOSED
    stored = _normalise(json.loads(state["question"]), submission)
    if stored is None:
        return INVALID
    r.hset(k_answers(sid, qid), email, json.dumps(
        {"s": stored, "ts": now(), "fp": None if fingerprint is None else str(fingerprint)}))
    r.sadd(k_dirty(sid), f"{qid}:{email}")
    r.publish(k_events(sid), json.dumps({"event": "answer"}))
    return OK


def my_answer(r, sid, qid, email):
    """The stored submission of this student for the question, or None."""
    raw = r.hget(k_answers(sid, qid), email)
    return None if raw is None else json.loads(raw)["s"]


# --- host live view ------------------------------------------------------------------------

def live_stats(r, sid, latest=8):
    """Live numbers for the open question, straight from Redis. None if there is no open question."""
    state = r.hgetall(k_state(sid))
    if not state or not state.get("current_question_id"):
        return None
    question = json.loads(state["question"])
    answers = {email: json.loads(raw) for email, raw in r.hgetall(k_answers(sid, question["question_id"])).items()}
    correct = json.loads(state.get("correct") or "[]")
    out = {"question": question, "answered": len(answers), "total": r.scard(k_members(sid)),
           "correct": correct, "counts": None, "responses": None}
    if question["type"] != "frq":
        bars = tally(question, correct, [json.loads(a["s"]) for a in answers.values()])
        out.update(bars)
    else:
        newest = sorted(answers.items(), key=lambda kv: kv[1]["ts"], reverse=True)[:latest]
        out["responses"] = [(email, a["s"]) for email, a in newest]
    return out


# --- Redis -> SQLite flush -----------------------------------------------------------------

def _pop_dirty(r, sid):
    popped = []
    while batch := r.spop(k_dirty(sid), 1000):
        popped.extend(batch)
    return popped


def flush(db, r, sid, full=False):
    """Upsert changed answers (or, with full=True, every answer in Redis) into SQLite. Returns the row count."""
    popped = _pop_dirty(r, sid)  # popped first: a write after this re-marks the entry dirty
    rows = []
    try:
        if full:
            pairs = [(int(key.split(":")[3]), email)
                     for key in r.scan_iter(f"session:{sid}:q:*:answers") for email in r.hkeys(key)]
        else:
            pairs = [(int(e.split(":", 1)[0]), e.split(":", 1)[1]) for e in popped]
        for qid, email in pairs:
            raw = r.hget(k_answers(sid, qid), email)
            if raw is not None:
                a = json.loads(raw)
                rows.append((sid, qid, email, a["s"], a["ts"], a["fp"]))
        with db:
            db.executemany(
                "INSERT INTO answers (session_id, question_id, user_email, submission, timestamp, fingerprint) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (session_id, question_id, user_email) DO UPDATE SET "
                "submission = excluded.submission, timestamp = excluded.timestamp, "
                "fingerprint = excluded.fingerprint", rows)
    except Exception:
        if popped:
            r.sadd(k_dirty(sid), *popped)
        raise
    return len(rows)


class Flusher(threading.Thread):
    """Every `interval` seconds, flushes the Redis answers of every running session into SQLite."""

    def __init__(self, db_path, r, interval=None):
        super().__init__(daemon=True)
        self.db_path, self.r = db_path, r
        self.interval = config.FLUSH_INTERVAL if interval is None else interval
        self._halt = threading.Event()

    def run(self):
        db = connect(self.db_path, init=False)
        while not self._halt.wait(self.interval):
            try:
                for sid in running_session_ids(db):
                    flush(db, self.r, sid)
            except Exception:
                log.exception("flush failed")
        db.close()

    def stop(self):
        self._halt.set()
        if self.is_alive():
            self.join()
