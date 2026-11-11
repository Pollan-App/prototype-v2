"""What happens while a question is open: students fetching it and answering, device checks, and the host's live
results."""
import json
import logging
import re
from collections import Counter

from . import config, keys, qtypes, sessions
from .db import now

log = logging.getLogger("pollan")

OK = "ok"
NOT_MEMBER = "not_member"
CLOSED = "closed"
INVALID = "invalid"
BLOCKED = "device_blocked"

LATEST_RESPONSES = 50  # free-response answers the host's live view lists (the word cloud counts every answer)
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?")
_STOPWORDS = frozenset(
    "a an and are as at be but by for from has have i in is it its of on or that the this to was were with".split())


def _may_answer(r, sid, state, email):
    return state.get("open") == "1" or r.sismember(keys.members(sid), email)


def get_current_question(r, sid, email):
    """The open question as a student receives it, or None if they may not take part or none is open."""
    state = r.hgetall(keys.state(sid))
    if not state or state.get("status") != "running":
        return None
    if not _may_answer(r, sid, state, email):
        log.warning("session %s: %s is not a member, question not sent", sid, email)
        return None
    if not state.get("current_question_id"):
        return None
    return json.loads(state["question"])


def submit_answer(r, sid, qid, email, submission, fingerprint=None):
    """Record a student's answer in Redis (last write wins). Returns OK, NOT_MEMBER, CLOSED or INVALID."""
    state = r.hgetall(keys.state(sid))
    if not state or state.get("status") != "running":
        return CLOSED
    if not _may_answer(r, sid, state, email):
        log.warning("session %s: rejected answer from non-member %s", sid, email)
        return NOT_MEMBER
    if str(qid) != state.get("current_question_id"):
        log.info("session %s: rejected late answer from %s for question %s", sid, email, qid)
        return CLOSED
    question = json.loads(state["question"])
    stored = qtypes.get(question["type"]).normalise(question, submission)
    if stored is None:
        return INVALID
    r.hset(keys.answers(sid, qid), email, json.dumps(
        {"s": stored, "ts": now(), "fp": None if fingerprint is None else str(fingerprint)}))
    r.sadd(keys.dirty(sid), keys.dirty_entry(qid, email))
    r.publish(keys.events(sid), json.dumps({"event": "answer"}))
    return OK


def answer_record(r, sid, qid, email):
    """{"s": stored submission, "ts", "fp"} of this student for the question, or None."""
    raw = r.hget(keys.answers(sid, qid), email)
    return None if raw is None else json.loads(raw)


def my_answer(r, sid, qid, email):
    """The stored submission of this student for the question, or None."""
    rec = answer_record(r, sid, qid, email)
    return None if rec is None else rec["s"]


def decoded(question_type, stored):
    """A stored submission as the client sent it: text for free response, a list for the rest."""
    return stored if stored is None or question_type == "frq" else json.loads(stored)


# --- devices -------------------------------------------------------------------------------

def check_device(r, sid, email, fingerprint, policy=None):
    """Note that this student uses this device. If the device was already seen as another student, add an alert
    for the host; with the "block" policy, also refuse it. Returns True if the student may go on."""
    policy = policy or config.FINGERPRINT_POLICY
    key = keys.device(sid, fingerprint)
    is_new = bool(r.sadd(key, email))
    others = sorted(set(r.smembers(key)) - {email})
    if not others:
        return True
    blocked = policy == "block"
    if blocked:
        r.srem(key, email)
    if is_new or blocked:
        alert = {"type": "fingerprint_alert", "fingerprint": fingerprint, "email": email,
                 "also_seen_as": others, "blocked": blocked}
        r.rpush(keys.alerts(sid), json.dumps(alert))
        r.publish(keys.events(sid), json.dumps({"event": "alert"}))
    return not blocked


def alerts(r, sid, start=0):
    """The session's shared-device alerts from index `start` on."""
    return [json.loads(a) for a in r.lrange(keys.alerts(sid), start, -1)]


def shared_devices(r, sid):
    """Every device seen as two or more students so far: [{"fingerprint", "emails"}]."""
    prefix = keys.device(sid, "")
    out = []
    for key in r.scan_iter(keys.device(sid, "*")):
        emails = sorted(r.smembers(key))
        if len(emails) > 1:
            out.append({"fingerprint": key[len(prefix):], "emails": emails})
    return sorted(out, key=lambda d: d["emails"])


# --- results -------------------------------------------------------------------------------

def word_counts(texts):
    """How often each word appears across the answers (common words left out), most frequent first."""
    words = Counter(w for text in texts for w in _WORD.findall(text.lower()) if w not in _STOPWORDS)
    return dict(words.most_common())


def _names(db, emails):
    if not emails:
        return {}
    marks = ",".join("?" * len(emails))
    return {row["email"]: f"{row['first_name']} {row['last_name']}" for row in db.execute(
        f"SELECT email, first_name, last_name FROM users WHERE email IN ({marks})", list(emails))}


def live_stats(db, r, sid, connected=()):
    """Live numbers for the open question, straight from Redis. None if there is no open question.

    `roster` lists who may answer (the group, or for an open session whoever answered or is connected) and
    whether each has answered.
    """
    state = r.hgetall(keys.state(sid))
    if not state or not state.get("current_question_id"):
        return None
    question = json.loads(state["question"])
    answers = {email: json.loads(raw) for email, raw in r.hgetall(keys.answers(sid, question["question_id"])).items()}
    correct = json.loads(state.get("correct") or "[]")
    people = (set(answers) | set(connected)) if state.get("open") == "1" else set(r.smembers(keys.members(sid)))
    names = _names(db, people)
    roster = sorted(({"email": e, "name": names.get(e, e), "answered": e in answers} for e in people),
                    key=lambda p: (p["name"].lower(), p["email"]))
    out = {"question": question, "total_responses": len(answers), "roster_size": len(roster), "roster": roster,
           "correct": correct, "labels": None, "counts": None, "good": None, "responses": None, "word_counts": None}
    bars = qtypes.get(question["type"]).tally(question, correct, [a["s"] for a in answers.values()])
    if bars is not None:
        out.update(bars)
    else:  # free response: the latest answers and a word count instead of bars
        newest = sorted(answers.items(), key=lambda kv: kv[1]["ts"], reverse=True)
        out["responses"] = [[email, a["s"]] for email, a in newest[:LATEST_RESPONSES]]
        out["word_counts"] = word_counts(a["s"] for a in answers.values())
    return out


def host_results(db, r, sid, connected=()):
    """The host socket's `results` message, or None if there is no such session.

    `connected` is the set of students with a socket open on this server. `question` is None between two
    questions and once the session has ended; the live numbers (see live_stats) sit beside it.
    """
    info = sessions.session_info(db, sid)
    if info is None:
        return None
    running = info["status"] == "running"
    msg = {"type": "results", "session_id": sid, "session": info, "connected_students": len(connected),
           "shared_devices": shared_devices(r, sid) if running else [], "question": None}
    stats = live_stats(db, r, sid, connected) if running else None
    if stats:
        msg.update(stats)
    return msg
