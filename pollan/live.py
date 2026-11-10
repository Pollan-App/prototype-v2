"""What happens while a question is open: students fetching it and answering, and the host's live view."""
import json
import logging

from . import config, keys, sessions
from .db import now
from .tally import tally

log = logging.getLogger("pollan")

OK = "ok"
NOT_MEMBER = "not_member"
CLOSED = "closed"
INVALID = "invalid"


def get_current_question(r, sid, email):
    """The open question as a student receives it, or None if they are not in the session's group."""
    state = r.hgetall(keys.state(sid))
    if not state or state.get("status") != "running":
        return None
    if not r.sismember(keys.members(sid), email):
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


def submit_answer(r, sid, qid, email, submission, fingerprint=None):
    """Record a student's answer in Redis (last write wins). Returns OK, NOT_MEMBER, CLOSED or INVALID."""
    state = r.hgetall(keys.state(sid))
    if not state or state.get("status") != "running":
        return CLOSED
    if not r.sismember(keys.members(sid), email):
        log.warning("session %s: rejected answer from non-member %s", sid, email)
        return NOT_MEMBER
    if str(qid) != state.get("current_question_id"):
        log.info("session %s: rejected late answer from %s for question %s", sid, email, qid)
        return CLOSED
    stored = _normalise(json.loads(state["question"]), submission)
    if stored is None:
        return INVALID
    r.hset(keys.answers(sid, qid), email, json.dumps(
        {"s": stored, "ts": now(), "fp": None if fingerprint is None else str(fingerprint)}))
    r.sadd(keys.dirty(sid), keys.dirty_entry(qid, email))
    r.publish(keys.events(sid), json.dumps({"event": "answer"}))
    return OK


def my_answer(r, sid, qid, email):
    """The stored submission of this student for the question, or None."""
    raw = r.hget(keys.answers(sid, qid), email)
    return None if raw is None else json.loads(raw)["s"]


# --- host live view ------------------------------------------------------------------------

def live_stats(r, sid, latest=8):
    """Live numbers for the open question, straight from Redis. None if there is no open question."""
    state = r.hgetall(keys.state(sid))
    if not state or not state.get("current_question_id"):
        return None
    question = json.loads(state["question"])
    answers = {email: json.loads(raw) for email, raw in r.hgetall(keys.answers(sid, question["question_id"])).items()}
    correct = json.loads(state.get("correct") or "[]")
    out = {"question": question, "answered": len(answers), "total": r.scard(keys.members(sid)),
           "correct": correct, "counts": None, "responses": None}
    if question["type"] != "frq":
        bars = tally(question, correct, [json.loads(a["s"]) for a in answers.values()])
        out.update(bars)
    else:
        newest = sorted(answers.items(), key=lambda kv: kv[1]["ts"], reverse=True)[:latest]
        out["responses"] = [(email, a["s"]) for email, a in newest]
    return out


def host_view(db, r, sid):
    """Everything the host's live screen shows: the session's basics, and while it runs, the live numbers.

    None if there is no such session.
    """
    info = sessions.session_info(db, sid)
    if info is None:
        return None
    return {"session": info, "live": live_stats(r, sid) if info["status"] == "running" else None}
