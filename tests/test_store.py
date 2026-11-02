import json

import pytest

from pollan import config, store
from pollan.store import CLOSED, INVALID, NOT_MEMBER, OK, PollanError
from tests.conftest import TEMPLATE

IN = "0@gmail.com"  # CS101 member
OUT = "20@gmail.com"  # CS492 only


def answers(db, sid):
    return {(r["question_id"], r["user_email"]): r for r in
            db.execute("SELECT * FROM answers WHERE session_id = ?", (sid,))}


def qid(db, position):
    return db.execute("SELECT question_id FROM questions WHERE position = ?", (position,)).fetchone()[0]


# --- upload / start ------------------------------------------------------------------------

def test_upload_stores_questions(db, poll):
    rows = db.execute("SELECT type, answers, correct FROM questions ORDER BY position").fetchall()
    assert [r["type"] for r in rows] == ["mcq", "mcq", "mcq", "frq", "mcq"]
    assert json.loads(rows[0]["answers"]) == ["A", "B", "C", "D"] and json.loads(rows[0]["correct"]) == [0]
    assert rows[3]["answers"] == "[]" and rows[3]["correct"] is None
    assert rows[4]["correct"] == "[]"  # mcq with nothing marked: ungraded, but not NULL


def test_upload_duplicate_title_errors(db, poll):
    with pytest.raises(PollanError, match="already exists"):
        store.upload_poll(db, TEMPLATE.read_text(), store.default_creator(db))
    assert db.execute("SELECT COUNT(*) FROM polls").fetchone()[0] == 1


def test_start_validation(db, r, poll):
    with pytest.raises(PollanError, match="no poll"):
        store.start_session(db, r, "nope", "CS101")
    with pytest.raises(PollanError, match="no group"):
        store.start_session(db, r, poll, "nope")
    store.start_session(db, r, poll, "CS101")
    with pytest.raises(PollanError, match="already has a running session"):
        store.start_session(db, r, poll, "CS101")
    store.start_session(db, r, poll, "CS492")  # another group is fine, and users may overlap


def test_start_opens_first_question(db, r, session):
    state = r.hgetall(store.k_state(session))
    assert state["status"] == "running" and state["current_question_id"] == str(qid(db, 1))
    assert r.smembers(store.k_members(session)) == {f"{i}@gmail.com" for i in range(5)}
    row = db.execute("SELECT * FROM session_questions WHERE session_id = ?", (session,)).fetchone()
    assert row["opened_at"] and row["closed_at"] is None


# --- membership gate -----------------------------------------------------------------------

def test_non_member_cannot_receive_or_answer(db, r, session):
    assert store.get_current_question(r, session, OUT) is None
    assert store.submit_answer(r, session, qid(db, 1), OUT, [0], 5) == NOT_MEMBER
    assert not r.exists(store.k_answers(session, qid(db, 1)))


def test_member_receives_question_without_correct_answers(db, r, session):
    q = store.get_current_question(r, session, IN)
    assert q["prompt"] and q["options"] == ["A", "B", "C", "D"]
    assert "correct" not in q and "correct" not in json.dumps(q)


# --- submitting ----------------------------------------------------------------------------

def test_last_write_wins_and_flush_upserts(db, r, session):
    q1 = qid(db, 1)
    assert store.submit_answer(r, session, q1, IN, [0], 7) == OK
    assert store.submit_answer(r, session, q1, IN, [2], 8) == OK
    assert store.flush(db, r, session) == 1
    row = answers(db, session)[(q1, IN)]
    assert row["submission"] == "[2]" and row["fingerprint"] == "8"
    assert store.submit_answer(r, session, q1, IN, [1], 9) == OK
    store.flush(db, r, session)
    assert len(answers(db, session)) == 1 and answers(db, session)[(q1, IN)]["submission"] == "[1]"
    assert store.flush(db, r, session) == 0  # nothing dirty any more


def test_invalid_mcq_submissions(db, r, session):
    q1 = qid(db, 1)
    for bad in ([], [9], [-1], ["a"], "A", None, [True]):
        assert store.submit_answer(r, session, q1, IN, bad) == INVALID


def test_wrong_or_old_question_is_closed(db, r, session):
    q1, q2 = qid(db, 1), qid(db, 2)
    assert store.submit_answer(r, session, q2, IN, [0]) == CLOSED  # not open yet
    store.next_question(db, r, session)
    assert store.submit_answer(r, session, q1, IN, [0]) == CLOSED  # late
    assert store.submit_answer(r, session, q2, IN, [0]) == OK


def test_frq(db, r, session):
    for _ in range(3):
        store.next_question(db, r, session)
    q4 = qid(db, 4)
    assert store.submit_answer(r, session, q4, IN, "  Ada  ") == OK
    assert store.submit_answer(r, session, q4, IN, "x" * config.FRQ_MAX_CHARS) == OK
    assert store.submit_answer(r, session, q4, IN, "x" * (config.FRQ_MAX_CHARS + 1)) == INVALID
    assert store.submit_answer(r, session, q4, IN, "   ") == INVALID
    assert store.submit_answer(r, session, q4, IN, [0]) == INVALID
    assert store.submit_answer(r, session, q4, "1@gmail.com", "Ada") == OK
    store.flush(db, r, session)
    assert answers(db, session)[(q4, "1@gmail.com")]["submission"] == "Ada"


# --- live view -----------------------------------------------------------------------------

def test_live_stats(db, r, session):
    q1 = qid(db, 1)
    store.submit_answer(r, session, q1, "0@gmail.com", [0])
    store.submit_answer(r, session, q1, "1@gmail.com", [0])
    store.submit_answer(r, session, q1, "2@gmail.com", [3])
    store.submit_answer(r, session, q1, "2@gmail.com", [1])  # changed: counted once, as the last choice
    s = store.live_stats(r, session)
    assert s["counts"] == [2, 1, 0, 0] and s["answered"] == 3 and s["total"] == 5


def test_live_stats_frq_lists_latest(db, r, session):
    for _ in range(3):
        store.next_question(db, r, session)
    q4 = qid(db, 4)
    store.submit_answer(r, session, q4, "0@gmail.com", "first")
    store.submit_answer(r, session, q4, "1@gmail.com", "second")
    s = store.live_stats(r, session)
    assert s["counts"] is None and s["responses"][0] == ("1@gmail.com", "second")


# --- switching / ending --------------------------------------------------------------------

def test_next_question_flushes_and_records_timing(db, r, session):
    q1, q2 = qid(db, 1), qid(db, 2)
    store.submit_answer(r, session, q1, IN, [0])
    assert store.next_question(db, r, session) == q2
    assert (q1, IN) in answers(db, session)  # flushed on switch
    rows = {r_["question_id"]: r_ for r_ in db.execute("SELECT * FROM session_questions")}
    assert rows[q1]["closed_at"] and rows[q2]["closed_at"] is None
    assert db.execute("SELECT current_question_id FROM sessions").fetchone()[0] == q2


def test_last_next_ends_session_and_cleans_redis(db, r, session):
    store.submit_answer(r, session, qid(db, 1), IN, [0])
    results = [store.next_question(db, r, session) for _ in range(5)]
    assert results[-1] is None
    s = db.execute("SELECT * FROM sessions").fetchone()
    assert s["status"] == "ended" and s["end_time"] and s["current_question_id"] is None
    assert db.execute("SELECT COUNT(*) FROM session_questions WHERE closed_at IS NULL").fetchone()[0] == 0
    assert list(r.scan_iter("session:*")) == []
    assert store.submit_answer(r, session, qid(db, 1), IN, [0]) == CLOSED
    assert len(answers(db, session)) == 1


def test_end_session_flushes_everything(db, r, session):
    store.submit_answer(r, session, qid(db, 1), IN, [1])
    store.end_session(db, r, session)
    assert answers(db, session)[(qid(db, 1), IN)]["submission"] == "[1]"
    store.end_session(db, r, session)  # ending twice is harmless


def test_group_can_run_the_same_poll_again(db, r, poll):
    first = store.start_session(db, r, poll, "CS101")
    store.end_session(db, r, first)
    second = store.start_session(db, r, poll, "CS101")
    assert second != first
    store.submit_answer(r, second, qid(db, 1), IN, [0])
    store.end_session(db, r, second)
    assert len(answers(db, first)) == 0 and len(answers(db, second)) == 1


# --- crash recovery ------------------------------------------------------------------------

def test_recover_force_ends_running_session(db, r, session):
    q1 = qid(db, 1)
    store.submit_answer(r, session, q1, IN, [2])
    store.submit_answer(r, session, q1, "1@gmail.com", [0])
    r.delete(store.k_dirty(session))  # even if the dirty set was lost, the answers hashes are flushed
    assert store.recover(db, r) == [session]
    assert len(answers(db, session)) == 2
    s = db.execute("SELECT * FROM sessions").fetchone()
    assert s["status"] == "ended" and s["end_time"]
    assert list(r.scan_iter("session:*")) == []
    assert store.recover(db, r) == []


def test_recover_when_redis_was_wiped(db, r, session):
    r.flushall()
    assert store.recover(db, r) == [session]
    assert db.execute("SELECT status FROM sessions").fetchone()[0] == "ended"


def test_flush_failure_keeps_entries_dirty(db, r, session):
    q1 = qid(db, 1)
    store.submit_answer(r, session, q1, IN, [0])
    db.execute("PRAGMA foreign_keys = ON")
    r.hset(store.k_answers(session, q1), "ghost@gmail.com", json.dumps({"s": "[0]", "ts": "t", "fp": None}))
    r.sadd(store.k_dirty(session), f"{q1}:ghost@gmail.com")  # FK violation: unknown user
    with pytest.raises(Exception):
        store.flush(db, r, session)
    assert r.scard(store.k_dirty(session)) == 2
    assert answers(db, session) == {}


def test_flusher_thread(db_path, db, r, session):
    store.submit_answer(r, session, qid(db, 1), IN, [0])
    f = store.Flusher(db_path, r, interval=0.05)
    f.start()
    try:
        import time
        deadline = time.time() + 3
        while time.time() < deadline and not answers(db, session):
            time.sleep(0.05)
    finally:
        f.stop()
    assert (qid(db, 1), IN) in answers(db, session)
