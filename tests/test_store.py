import json

import pytest

from pollan import config, flush, flusher, keys, live, polls, sessions
from pollan.errors import PollanError
from pollan.live import CLOSED, INVALID, NOT_MEMBER, OK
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
    assert [r["type"] for r in rows] == ["mcq", "mcq", "msq", "mcq", "frq", "mcq", "slider", "order"]
    assert json.loads(rows[0]["answers"]) == ["A", "B", "C", "D"] and json.loads(rows[0]["correct"]) == [0]
    assert json.loads(rows[1]["correct"]) == [1, 3]  # #mcq_1 may have several right answers
    assert rows[4]["answers"] == "[]" and rows[4]["correct"] is None
    assert rows[5]["correct"] == "[]"  # mcq with nothing marked: ungraded, but not NULL
    assert json.loads(rows[6]["answers"]) == [0, 30] and json.loads(rows[6]["correct"]) == [21]
    assert json.loads(rows[7]["correct"]) == [0, 1, 2, 3] and len(json.loads(rows[7]["answers"])) == 4


def test_upload_duplicate_title_errors(db, poll):
    with pytest.raises(PollanError, match="already exists"):
        polls.upload_poll(db, TEMPLATE.read_text(), polls.default_creator(db))
    assert db.execute("SELECT COUNT(*) FROM polls").fetchone()[0] == 1


def test_start_validation(db, r, poll):
    with pytest.raises(PollanError, match="no poll"):
        sessions.start_session(db, r, 9999, "CS101")
    with pytest.raises(PollanError, match="no group"):
        sessions.start_session(db, r, poll, "nope")
    sessions.start_session(db, r, poll, "CS101")
    with pytest.raises(PollanError, match="already has a running session"):
        sessions.start_session(db, r, poll, "CS101")
    sessions.start_session(db, r, poll, "CS492")  # another group is fine, and users may overlap


def test_start_opens_first_question(db, r, session):
    state = r.hgetall(keys.state(session))
    assert state["status"] == "running" and state["current_question_id"] == str(qid(db, 1))
    assert r.smembers(keys.members(session)) == {f"{i}@gmail.com" for i in range(5)}
    row = db.execute("SELECT * FROM session_questions WHERE session_id = ?", (session,)).fetchone()
    assert row["opened_at"] and row["closed_at"] is None


# --- membership gate -----------------------------------------------------------------------

def test_non_member_cannot_receive_or_answer(db, r, session):
    assert live.get_current_question(r, session, OUT) is None
    assert live.submit_answer(r, session, qid(db, 1), OUT, [0], 5) == NOT_MEMBER
    assert not r.exists(keys.answers(session, qid(db, 1)))


def test_member_receives_question_without_correct_answers(db, r, session):
    q = live.get_current_question(r, session, IN)
    assert q["prompt"] and q["options"] == ["A", "B", "C", "D"]
    assert "correct" not in q and "correct" not in json.dumps(q)


# --- submitting ----------------------------------------------------------------------------

def test_last_write_wins_and_flush_upserts(db, r, session):
    q1 = qid(db, 1)
    assert live.submit_answer(r, session, q1, IN, [0], 7) == OK
    assert live.submit_answer(r, session, q1, IN, [2], 8) == OK
    assert flush.flush(db, r, session) == 1
    row = answers(db, session)[(q1, IN)]
    assert row["submission"] == "[2]" and row["fingerprint"] == "8"
    assert live.submit_answer(r, session, q1, IN, [1], 9) == OK
    flush.flush(db, r, session)
    assert len(answers(db, session)) == 1 and answers(db, session)[(q1, IN)]["submission"] == "[1]"
    assert flush.flush(db, r, session) == 0  # nothing dirty any more


def test_invalid_mcq_submissions(db, r, session):
    q1 = qid(db, 1)
    for bad in ([], [9], [-1], ["a"], "A", None, [True]):
        assert live.submit_answer(r, session, q1, IN, bad) == INVALID


def test_wrong_or_old_question_is_closed(db, r, session):
    q1, q2 = qid(db, 1), qid(db, 2)
    assert live.submit_answer(r, session, q2, IN, [0]) == CLOSED  # not open yet
    sessions.next_question(db, r, session)
    assert live.submit_answer(r, session, q1, IN, [0]) == CLOSED  # late
    assert live.submit_answer(r, session, q2, IN, [0]) == OK


def test_frq(db, r, session):
    for _ in range(4):
        sessions.next_question(db, r, session)
    q4 = qid(db, 5)
    assert live.submit_answer(r, session, q4, IN, "  Ada  ") == OK
    assert live.submit_answer(r, session, q4, IN, "x" * config.FRQ_MAX_CHARS) == OK
    assert live.submit_answer(r, session, q4, IN, "x" * (config.FRQ_MAX_CHARS + 1)) == INVALID
    assert live.submit_answer(r, session, q4, IN, "   ") == INVALID
    assert live.submit_answer(r, session, q4, IN, [0]) == INVALID
    assert live.submit_answer(r, session, q4, "1@gmail.com", "Ada") == OK
    flush.flush(db, r, session)
    assert answers(db, session)[(q4, "1@gmail.com")]["submission"] == "Ada"


# --- live view -----------------------------------------------------------------------------

def test_live_stats(db, r, session):
    q1 = qid(db, 1)
    live.submit_answer(r, session, q1, "0@gmail.com", [0])
    live.submit_answer(r, session, q1, "1@gmail.com", [0])
    live.submit_answer(r, session, q1, "2@gmail.com", [3])
    live.submit_answer(r, session, q1, "2@gmail.com", [1])  # changed: counted once, as the last choice
    s = live.live_stats(r, session)
    assert s["counts"] == [2, 1, 0, 0] and s["answered"] == 3 and s["total"] == 5


def test_live_stats_frq_lists_latest(db, r, session):
    for _ in range(4):
        sessions.next_question(db, r, session)
    q4 = qid(db, 5)
    live.submit_answer(r, session, q4, "0@gmail.com", "first")
    live.submit_answer(r, session, q4, "1@gmail.com", "second")
    s = live.live_stats(r, session)
    assert s["counts"] is None and s["responses"][0] == ("1@gmail.com", "second")


# --- switching / ending --------------------------------------------------------------------

def test_next_question_flushes_and_records_timing(db, r, session):
    q1, q2 = qid(db, 1), qid(db, 2)
    live.submit_answer(r, session, q1, IN, [0])
    assert sessions.next_question(db, r, session) == q2
    assert (q1, IN) in answers(db, session)  # flushed on switch
    rows = {r_["question_id"]: r_ for r_ in db.execute("SELECT * FROM session_questions")}
    assert rows[q1]["closed_at"] and rows[q2]["closed_at"] is None
    assert db.execute("SELECT current_question_id FROM sessions").fetchone()[0] == q2


def test_last_next_ends_session_and_cleans_redis(db, r, session):
    live.submit_answer(r, session, qid(db, 1), IN, [0])
    results = [sessions.next_question(db, r, session) for _ in range(8)]
    assert results[-1] is None
    s = db.execute("SELECT * FROM sessions").fetchone()
    assert s["status"] == "ended" and s["end_time"] and s["current_question_id"] is None
    assert db.execute("SELECT COUNT(*) FROM session_questions WHERE closed_at IS NULL").fetchone()[0] == 0
    assert list(r.scan_iter("session:*")) == []
    assert live.submit_answer(r, session, qid(db, 1), IN, [0]) == CLOSED
    assert len(answers(db, session)) == 1


def test_end_session_flushes_everything(db, r, session):
    live.submit_answer(r, session, qid(db, 1), IN, [1])
    sessions.end_session(db, r, session)
    assert answers(db, session)[(qid(db, 1), IN)]["submission"] == "[1]"
    sessions.end_session(db, r, session)  # ending twice is harmless


def test_group_can_run_the_same_poll_again(db, r, poll):
    first = sessions.start_session(db, r, poll, "CS101")
    sessions.end_session(db, r, first)
    second = sessions.start_session(db, r, poll, "CS101")
    assert second != first
    live.submit_answer(r, second, qid(db, 1), IN, [0])
    sessions.end_session(db, r, second)
    assert len(answers(db, first)) == 0 and len(answers(db, second)) == 1


# --- crash recovery ------------------------------------------------------------------------

def test_recover_force_ends_running_session(db, r, session):
    q1 = qid(db, 1)
    live.submit_answer(r, session, q1, IN, [2])
    live.submit_answer(r, session, q1, "1@gmail.com", [0])
    r.delete(keys.dirty(session))  # even if the dirty set was lost, the answers hashes are flushed
    assert sessions.recover(db, r) == [session]
    assert len(answers(db, session)) == 2
    s = db.execute("SELECT * FROM sessions").fetchone()
    assert s["status"] == "ended" and s["end_time"]
    assert list(r.scan_iter("session:*")) == []
    assert sessions.recover(db, r) == []


def test_recover_when_redis_was_wiped(db, r, session):
    r.flushall()
    assert sessions.recover(db, r) == [session]
    assert db.execute("SELECT status FROM sessions").fetchone()[0] == "ended"


def test_flush_failure_keeps_entries_dirty(db, r, session):
    q1 = qid(db, 1)
    live.submit_answer(r, session, q1, IN, [0])
    db.execute("PRAGMA foreign_keys = ON")
    r.hset(keys.answers(session, q1), "ghost@gmail.com", json.dumps({"s": "[0]", "ts": "t", "fp": None}))
    r.sadd(keys.dirty(session), f"{q1}:ghost@gmail.com")  # FK violation: unknown user
    with pytest.raises(Exception):
        flush.flush(db, r, session)
    assert r.scard(keys.dirty(session)) == 2
    assert answers(db, session) == {}


def test_flusher_thread(db_path, db, r, session):
    live.submit_answer(r, session, qid(db, 1), IN, [0])
    f = flusher.Flusher(db_path, r, interval=0.05)
    f.start()
    try:
        import time
        deadline = time.time() + 3
        while time.time() < deadline and not answers(db, session):
            time.sleep(0.05)
    finally:
        f.stop()
    assert (qid(db, 1), IN) in answers(db, session)


# --- the other question types --------------------------------------------------------------

def open_at(db, r, session, position):
    for _ in range(position - 1):
        sessions.next_question(db, r, session)
    return qid(db, position)


def test_mcq_takes_exactly_one_pick_and_msq_several(db, r, session):
    q1 = qid(db, 1)
    assert live.submit_answer(r, session, q1, IN, [0, 1]) == INVALID  # #mcq_1: one only
    assert live.submit_answer(r, session, q1, IN, 2) == OK  # a bare int is accepted too
    q3 = open_at(db, r, session, 3)
    assert live.submit_answer(r, session, q3, IN, [1, 3]) == OK  # #mcq_m: several


def test_slider_validation_and_tally(db, r, session):
    q7 = open_at(db, r, session, 7)
    assert live.get_current_question(r, session, IN)["options"] == [0, 30]
    for bad in ([31], [-1], [], [1, 2], ["5"], [True], 2.5, "21"):
        assert live.submit_answer(r, session, q7, IN, bad) == INVALID
    assert live.submit_answer(r, session, q7, IN, [21]) == OK
    assert live.submit_answer(r, session, q7, "1@gmail.com", 21) == OK
    assert live.submit_answer(r, session, q7, "2@gmail.com", [20]) == OK
    s = live.live_stats(r, session)
    assert len(s["counts"]) == 31 and s["counts"][21] == 2 and s["counts"][20] == 1
    assert s["good"] == [21] and s["labels"][21] == "21"


def test_order_is_shuffled_and_graded_by_exact_order(db, r, session):
    q8 = open_at(db, r, session, 8)
    q = live.get_current_question(r, session, IN)
    assert sorted(q["ids"]) == [0, 1, 2, 3] and q["ids"] != [0, 1, 2, 3]  # shuffled, never already solved
    assert "correct" not in q
    items = ["$\\mathbb{O}(1)$", "$\\mathbb{O}(\\log{n})$", "$\\mathbb{O}(n)$", "$\\mathbb{O}(2^n)$"]
    assert [items[i] for i in q["ids"]] == q["options"]  # each shown item carries its stored index
    assert live.submit_answer(r, session, q8, IN, [0, 1, 2]) == INVALID  # not a full permutation
    assert live.submit_answer(r, session, q8, IN, [0, 0, 1, 2]) == INVALID
    assert live.submit_answer(r, session, q8, IN, [0, 1, 2, 3]) == OK
    assert live.submit_answer(r, session, q8, "1@gmail.com", [1, 0, 2, 3]) == OK
    s = live.live_stats(r, session)
    assert s["counts"] == [1, 1] and s["good"] == [0]
