"""Sessions: start, next, end and resume, answers, the device check and what the sockets show
(spec: *Rules* 1 to 4, 7 and 10, *Sessions*, *Websockets*, *Starting up*, *Ending a session*,
*When Redis fails*).

SQLite is the record of a session; Redis holds the live state of the running one. Whatever changes a
session holds the flush lock throughout, so the changes happen one at a time and never beside a flush.
Answers do not take the lock: they are written in a transaction that fails if the live state changes.
"""

import asyncio
import json
import logging
from contextlib import closing, contextmanager

from redis.exceptions import RedisError, WatchError

from src.errors import BadRequest, Conflict, NotFound, Unavailable
from src.logic import accounts, polls
from src.logic.accounts import now_iso
from src.logic.questions import REGISTRY
from src.logic.questions.base import SubmissionError, is_int, is_text
from src.storage import keys
from src.storage.flush import flush
from src.storage.sqlite import connect

logger = logging.getLogger(__name__)

_LISTING = (
    "SELECT s.session_id, s.poll_id, p.title, s.group_id, g.name AS group_name, s.status, s.start_time, "
    "s.end_time, CASE WHEN s.group_id IS NOT NULL THEN "
    "(SELECT count(*) FROM session_members m WHERE m.session_id = s.session_id) END AS roster_size "
    "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id LEFT JOIN groups g ON g.group_id = s.group_id")


# ---- reading ----

def list_sessions(conn):
    """Every session, newest first."""
    return [dict(row) for row in conn.execute(f"{_LISTING} ORDER BY s.session_id DESC")]


def get_listing(conn, session_id):
    """One session, as `list_sessions` shows it."""
    return dict(conn.execute(f"{_LISTING} WHERE s.session_id = ?", (session_id,)).fetchone())


def current_for(conn, account):
    """The running session as `account` sees it before connecting, and whether they may join it."""
    row = conn.execute(f"{_LISTING} WHERE s.status = 'running'").fetchone()
    if row is None:
        return {"session": None}
    allowed = account.role == "participant" and (row["group_id"] is None or conn.execute(
        "SELECT 1 FROM session_members WHERE session_id = ? AND email = ?",
        (row["session_id"], account.email)).fetchone() is not None)
    return {"session": {"session_id": row["session_id"], "title": row["title"],
                        "group_name": row["group_name"], "allowed": allowed}}


def is_running(conn, session_id):
    return conn.execute(
        "SELECT 1 FROM sessions WHERE session_id = ? AND status = 'running'",
        (session_id,)).fetchone() is not None


def _running(conn):
    """The running session's row, or None."""
    return conn.execute(
        "SELECT session_id, poll_id, group_id, current_question_id FROM sessions "
        "WHERE status = 'running'").fetchone()


def _require_running(conn):
    session = _running(conn)
    if session is None:
        raise NotFound("no session is running")
    return session


def _roster(conn, session):
    """The emails allowed in, or None for a session with no group."""
    if session["group_id"] is None:
        return None
    return [row["email"] for row in conn.execute(
        "SELECT email FROM session_members WHERE session_id = ?", (session["session_id"],))]


# ---- plumbing ----

async def _in_db(db_path, function, *args):
    """`function(conn, *args)` on a new connection, in a worker thread so the event loop is never blocked."""

    def call():
        with closing(connect(db_path)) as conn:
            return function(conn, *args)

    return await asyncio.to_thread(call)


@contextmanager
def _redis_errors():
    try:
        yield
    except RedisError as error:
        logger.warning("Redis failed: %s", error)
        raise Unavailable("storage is unavailable; try again") from None


# ---- the live state ----

def _put_question(pipe, session_id, question, total):
    """Queues the writes that make `question` (as `polls.get` returns it) the open one."""
    shared = ("question_id", "position", "type", "prompt")
    data = {key: value for key, value in question.items() if key not in shared}
    kind = REGISTRY[question["type"]]
    public = {**{key: question[key] for key in shared}, "total": total, **kind.public_view(data)}
    pipe.hset(keys.STATE, mapping={
        "session_id": session_id, "question_id": question["question_id"],
        "position": question["position"], "total": total, "closed": 0})
    pipe.set(keys.QUESTION_PUBLIC, json.dumps(public))
    if "correct" in data and kind.is_scored(data):
        pipe.set(keys.QUESTION_CORRECT, json.dumps(data["correct"]))
    else:
        pipe.delete(keys.QUESTION_CORRECT)


async def load_live(redis, session_id, question, total, roster, saved=()):
    """Writes the live state of a session into an empty Redis, all at once.

    `saved` are the session's stored responses, oldest first; a new session has none.
    """
    async with redis.pipeline() as pipe:  # MULTI: a half-written state is never seen
        _put_question(pipe, session_id, question, total)
        if roster:
            pipe.sadd(keys.ROSTER, *roster)
        for row in saved:
            pipe.hset(keys.responses(row["question_id"]), row["email"], json.dumps({
                "submission": json.loads(row["submission"]), "timestamp": row["timestamp"],
                "fingerprint": row["fingerprint"]}))
            pipe.sadd(keys.SEEN, row["email"])
            if row["fingerprint"]:
                # the first to answer from a device owns it, and these come oldest first
                pipe.hsetnx(keys.DEVICES, row["fingerprint"], row["email"])
        await pipe.execute()


async def _close_and_flush(redis, db_path, session_id):
    """Stops answers to the open question and saves the responses. If that fails, it is reopened."""
    try:
        await redis.hset(keys.STATE, "closed", 1)
        await flush(redis, db_path, session_id)
    except Exception as error:
        logger.warning("the question could not be closed", exc_info=True)
        await _reopen(redis)
        raise Unavailable("the responses could not be saved; try again") from error


async def _reopen(redis):
    try:
        await redis.hset(keys.STATE, "closed", 0)
    except RedisError:
        logger.warning("the question could not be reopened")


# ---- start ----

def _check_start(body):
    poll_id, group_id = body.get("poll_id"), body.get("group_id")
    if not is_int(poll_id):
        raise BadRequest("poll_id must be a whole number", "poll_id")
    if group_id is not None and not is_int(group_id):
        raise BadRequest("group_id must be a whole number or null", "group_id")
    return poll_id, group_id


def _check_can_start(conn, poll_id, group_id):
    """The poll, once it and the group exist and no session is running."""
    poll = polls.get(conn, poll_id)
    if group_id is not None:
        accounts.get_group(conn, group_id)
    if _running(conn) is not None:
        raise Conflict("a session is already running")
    return poll


def _insert_session(conn, config, poll_id, group_id):
    """The new session with its roster and open first question: (session_id, poll, roster)."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        poll = _check_can_start(conn, poll_id, group_id)  # again, now that nothing can change
        first = poll["questions"][0]["question_id"]
        now = now_iso()
        session_id = conn.execute(
            "INSERT INTO sessions (poll_id, group_id, status, current_question_id, start_time, "
            "participation_mode, participation_min_fraction) VALUES (?, ?, 'running', ?, ?, ?, ?)",
            (poll_id, group_id, first, now, config.participation.mode,
             config.participation.min_fraction)).lastrowid
        conn.execute(
            "INSERT INTO session_members (session_id, email) "
            "SELECT ?, email FROM group_members WHERE group_id = ?", (session_id, group_id))
        conn.execute("INSERT INTO session_questions (session_id, question_id, opened_at) VALUES (?, ?, ?)",
                     (session_id, first, now))
        roster = _roster(conn, {"session_id": session_id, "group_id": group_id})
    return session_id, poll, roster


def _discard_session(conn, session_id):
    """Removes a session that never got going. Its roster and questions go with it."""
    with conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


async def start(db_path, redis, lock, config, body):
    """Starts a session on a poll and opens its first question. Returns the session's id."""
    poll_id, group_id = _check_start(body)
    async with lock:
        await _in_db(db_path, _check_can_start, poll_id, group_id)
        with _redis_errors():
            await redis.ping()  # so that nothing is written when Redis is down
            await keys.delete_all(redis)
        session_id, poll, roster = await _in_db(db_path, _insert_session, config, poll_id, group_id)
        try:
            with _redis_errors():
                await load_live(redis, session_id, poll["questions"][0], len(poll["questions"]), roster)
        except Unavailable:
            await _in_db(db_path, _discard_session, session_id)
            raise
    return session_id


# ---- next ----

def _next_step(conn):
    """(session_id, the open question, the one after it, how many there are)."""
    session = _require_running(conn)
    questions = polls.get(conn, session["poll_id"])["questions"]
    index = [q["question_id"] for q in questions].index(session["current_question_id"])
    if index + 1 == len(questions):
        raise Conflict("this is the last question; end the session")
    return session["session_id"], questions[index], questions[index + 1], len(questions)


def _advance(conn, session_id, closing_id, opening_id):
    now = now_iso()
    with conn:
        conn.execute("UPDATE session_questions SET closed_at = ? WHERE session_id = ? AND question_id = ?",
                     (now, session_id, closing_id))
        conn.execute("INSERT INTO session_questions (session_id, question_id, opened_at) VALUES (?, ?, ?)",
                     (session_id, opening_id, now_iso()))
        conn.execute("UPDATE sessions SET current_question_id = ? WHERE session_id = ?",
                     (opening_id, session_id))


def _undo_advance(conn, session_id, closed_id, opened_id):
    with conn:
        conn.execute("UPDATE sessions SET current_question_id = ? WHERE session_id = ?",
                     (closed_id, session_id))
        conn.execute("DELETE FROM session_questions WHERE session_id = ? AND question_id = ?",
                     (session_id, opened_id))
        conn.execute("UPDATE session_questions SET closed_at = NULL WHERE session_id = ? AND question_id = ?",
                     (session_id, closed_id))


async def next_question(db_path, redis, lock):
    """Closes the open question and opens the following one. Returns {position, total}."""
    async with lock:
        session_id, current, following, total = await _in_db(db_path, _next_step)
        await _close_and_flush(redis, db_path, session_id)
        ids = (session_id, current["question_id"], following["question_id"])
        await _in_db(db_path, _advance, *ids)
        try:
            with _redis_errors():
                async with redis.pipeline() as pipe:
                    _put_question(pipe, session_id, following, total)
                    pipe.publish(keys.EVENTS, json.dumps({"type": "question"}))
                    await pipe.execute()
        except Unavailable:
            # participants never saw the new question, so SQLite goes back to the one they have
            await _in_db(db_path, _undo_advance, *ids)
            await _reopen(redis)
            raise
    return {"position": following["position"], "total": total}


# ---- end ----

def _mark_ended(conn, session_id):
    now = now_iso()
    with conn:
        conn.execute("UPDATE session_questions SET closed_at = ? WHERE session_id = ? AND closed_at IS NULL",
                     (now, session_id))
        conn.execute("UPDATE sessions SET status = 'ended', end_time = ? WHERE session_id = ?",
                     (now, session_id))


async def end(db_path, redis, lock):
    """Ends the running session. Returns {session_id}."""
    async with lock:
        session_id = (await _in_db(db_path, _require_running))["session_id"]
        await _close_and_flush(redis, db_path, session_id)
        await _in_db(db_path, _mark_ended, session_id)
        try:
            await redis.publish(keys.EVENTS, json.dumps({"type": "session_ended"}))
            await keys.delete_all(redis)  # last, so an interrupted end can simply be repeated
        except RedisError:
            # the session has ended all the same; the next start or startup deletes the keys
            logger.warning("the live keys of session %s could not be deleted", session_id)
    return {"session_id": session_id}


# ---- starting up ----

def _rebuild_source(conn):
    """What the running session's live state is built from, or None if no session is running."""
    session = _running(conn)
    if session is None:
        return None
    questions = polls.get(conn, session["poll_id"])["questions"]
    current = next(q for q in questions if q["question_id"] == session["current_question_id"])
    saved = conn.execute(
        "SELECT question_id, email, submission, timestamp, fingerprint FROM responses "
        "WHERE session_id = ? ORDER BY timestamp", (session["session_id"],)).fetchall()
    return session["session_id"], current, len(questions), _roster(conn, session), saved


async def resume_on_startup(db_path, redis):
    """Makes Redis match SQLite: kept if it holds the running session, otherwise rebuilt or emptied.

    Responses that were never flushed are lost with Redis, and alerts are not raised again.
    """
    source = await _in_db(db_path, _rebuild_source)
    with _redis_errors():
        if source is not None:
            held = await redis.hget(keys.STATE, "session_id")
            if keys.text(held) == str(source[0]):
                return
        await keys.delete_all(redis)
        if source is not None:
            await load_live(redis, *source)


# ---- the participant's side ----

_ERRORS = {
    "unauthorized": "your sign-in has expired; sign in again",
    "question_closed": "this question is closed",
    "device_blocked": "someone else has already answered from this device",
    "unavailable": "your answer could not be saved; try again",
}


def error_msg(code, detail=None):
    return {"type": "error", "code": code, "detail": detail or _ERRORS[code]}


def is_fingerprint(value):
    return is_text(value) and value != ""


async def publish(redis, event_type):
    """Wakes the websockets. If Redis is down the event is lost, and the next one catches up."""
    try:
        await redis.publish(keys.EVENTS, json.dumps({"type": event_type}))
    except RedisError as error:
        logger.warning("Redis failed: %s", error)


async def announce_connect(redis, email):
    """Records that a participant is here (for the host's list with no group) and tells the host."""
    try:
        await redis.sadd(keys.SEEN, email)
    except RedisError as error:
        logger.warning("Redis failed: %s", error)
    await publish(redis, "connect")


async def participant_question_msg(redis, session, email):
    """The `question` message with this participant's stored submission.

    `session` is as `current_for` returns it. None if Redis no longer holds that session.
    """
    with _redis_errors():
        async with redis.pipeline() as pipe:  # both from the same moment
            pipe.hget(keys.STATE, "session_id")
            pipe.get(keys.QUESTION_PUBLIC)
            held, public = await pipe.execute()
        if keys.text(held) != str(session["session_id"]):
            return None
        question = json.loads(public)
        stored = await redis.hget(keys.responses(question["question_id"]), email)
    return {"type": "question",
            "session": {key: session[key] for key in ("session_id", "title", "group_name")},
            "question": question,
            "saved": None if stored is None else json.loads(stored)["submission"]}


def _answer_source(conn, token, question_id):
    """(the account signed in with `token`, the type and data of the question), each None if unknown."""
    account = accounts.account_for_token(conn, token)
    question = None
    if is_int(question_id) and 0 < question_id < 2**63:
        question = conn.execute(
            "SELECT type, data FROM questions WHERE question_id = ?", (question_id,)).fetchone()
    return account, question


async def answer(db_path, redis, config, session_id, token, fingerprint, msg):
    """Handles one `answer` from a participant who was let into `session_id`.

    `fingerprint` is the one the socket connected with, used if the answer carries none.
    Returns the `answer_ack` or `error` message to send back.
    """
    question_id = msg.get("question_id")
    account, question = await _in_db(db_path, _answer_source, token, question_id)
    if account is None or account.role != "participant":
        return error_msg("unauthorized")
    if is_fingerprint(msg.get("fingerprint")):
        fingerprint = msg["fingerprint"]
    try:
        with _redis_errors():
            async with redis.pipeline() as pipe:
                while True:
                    try:
                        return await _store_answer(
                            redis, pipe, config, session_id, account.email, question_id, question,
                            msg.get("submission"), fingerprint)
                    except WatchError:
                        continue  # the live state changed meanwhile: check everything again
    except Unavailable:
        return error_msg("unavailable")


async def _store_answer(redis, pipe, config, session_id, email, question_id, question, submission, fingerprint):
    """The checks after sign-in, in order, then the write.

    The state is watched, so nothing is written if the question was closed after it was checked.
    """
    await pipe.watch(keys.STATE)
    held, open_id, closed = [
        keys.text(value) for value in await pipe.hmget(keys.STATE, "session_id", "question_id", "closed")]
    if question is None or held != str(session_id) or open_id != str(question_id) or closed == "1":
        return error_msg("question_closed")
    try:
        stored = REGISTRY[question["type"]].validate_submission(json.loads(question["data"]), submission)
    except SubmissionError as error:
        return error_msg("invalid_submission", error.reason)

    await pipe.hsetnx(keys.DEVICES, fingerprint, email)  # the first to answer from a device owns it
    owner = keys.text(await pipe.hget(keys.DEVICES, fingerprint))
    alert = None
    if owner != email:
        others = {owner} | {
            other for hashed in (await _all_responses(redis)).values()
            for other, response in hashed.items() if response["fingerprint"] == fingerprint}
        alert = {"email": email, "also_seen_as": sorted(others - {email}),
                 "blocked": config.fingerprint_policy == "block"}

    pipe.multi()
    if alert is not None:
        pipe.rpush(keys.ALERTS, json.dumps(alert))
        pipe.publish(keys.EVENTS, json.dumps({"type": "fingerprint_alert", **alert}))
    if alert is not None and alert["blocked"]:
        await pipe.execute()
        return error_msg("device_blocked")
    timestamp = now_iso()
    pipe.hset(keys.responses(question_id), email, json.dumps(
        {"submission": stored, "timestamp": timestamp, "fingerprint": fingerprint}))
    pipe.sadd(keys.UNFLUSHED, f"{question_id}:{email}")
    pipe.sadd(keys.SEEN, email)
    pipe.publish(keys.EVENTS, json.dumps({"type": "response"}))
    await pipe.execute()
    return {"type": "answer_ack", "question_id": question_id, "submission": stored, "timestamp": timestamp}


# ---- the host's side ----

async def _all_responses(redis):
    """{question_id: {email: response}} for every response Redis holds."""
    found = [keys.text(key) async for key in redis.scan_iter(match=keys.RESPONSES_PATTERN)]
    async with redis.pipeline() as pipe:
        for key in found:
            pipe.hgetall(key)
        hashes = await pipe.execute()
    return {int(key.rpartition(":")[2]): {keys.text(email): json.loads(value) for email, value in held.items()}
            for key, held in zip(found, hashes)}


def _shared_devices(responses):
    """The devices that two or more participants' stored responses came from."""
    users = {}
    for hashed in responses.values():
        for email, response in hashed.items():
            users.setdefault(response["fingerprint"], set()).add(email)
    return [{"emails": emails} for emails in sorted(sorted(who) for who in users.values() if len(who) > 1)]


def _results_source(conn, session_id, seen):
    """(the session, its questions, the accounts by email, the emails to list), all from SQLite."""
    session = get_listing(conn, session_id)
    questions = polls.get(conn, session["poll_id"])["questions"]
    people = {row["email"]: dict(row) for row in conn.execute(
        "SELECT email, first_name, last_name FROM accounts WHERE role = 'participant'")}
    roster = _roster(conn, session)
    return session, questions, people, seen if roster is None else roster


async def host_results_msg(db_path, redis, session_id, connected):
    """The `results` message, recomputed from the raw responses.

    None if Redis no longer holds that session.
    """
    with _redis_errors():
        async with redis.pipeline() as pipe:
            pipe.hmget(keys.STATE, "session_id", "question_id")
            pipe.smembers(keys.SEEN)
            (held, open_id), seen = await pipe.execute()
        if keys.text(held) != str(session_id):
            return None
        responses = await _all_responses(redis)
    session, questions, people, listed = await _in_db(
        db_path, _results_source, session_id, [keys.text(email) for email in seen])
    question = next(q for q in questions if q["question_id"] == int(open_id))
    answers = responses.get(question["question_id"], {})
    data = {key: value for key, value in question.items()
            if key not in ("question_id", "position", "type", "prompt")}
    tallied = [
        {**people[email], "submission": response["submission"], "timestamp": response["timestamp"]}
        for email, response in answers.items()]
    return {
        "type": "results",
        "session": {key: session[key] for key in ("session_id", "title", "group_name")},
        "question": {**question, "total": len(questions)},
        "connected": connected,
        "people": accounts.sort_people(
            [{**people[email], "answered": email in answers} for email in sorted(listed)]),
        "responded": len(answers),
        "roster_size": session["roster_size"],
        "shared_devices": _shared_devices(responses),
        "tally": REGISTRY[question["type"]].tally(data, tallied),
    }
