import json
import sqlite3

import pytest

from pollan import config, flush, flusher, keys, live, polls, sessions
from pollan import db as pdb
from pollan.errors import Conflict, Invalid, NotFound, PollanError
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
    s = live.live_stats(db, r, session)
    assert s["counts"] == [2, 1, 0, 0] and s["total_responses"] == 3 and s["roster_size"] == 5


def test_live_stats_frq_lists_latest(db, r, session):
    for _ in range(4):
        sessions.next_question(db, r, session)
    q4 = qid(db, 5)
    live.submit_answer(r, session, q4, "0@gmail.com", "first")
    live.submit_answer(r, session, q4, "1@gmail.com", "second")
    s = live.live_stats(db, r, session)
    assert s["counts"] is None and s["responses"][0] == ["1@gmail.com", "second"]


# --- switching / ending --------------------------------------------------------------------

def test_next_question_flushes_and_records_timing(db, r, session):
    q1, q2 = qid(db, 1), qid(db, 2)
    live.submit_answer(r, session, q1, IN, [0])
    assert sessions.next_question(db, r, session) == q2
    assert (q1, IN) in answers(db, session)  # flushed on switch
    rows = {r_["question_id"]: r_ for r_ in db.execute("SELECT * FROM session_questions")}
    assert rows[q1]["closed_at"] and rows[q2]["closed_at"] is None
    assert db.execute("SELECT current_question_id FROM sessions").fetchone()[0] == q2


def test_last_question_has_no_next_and_end_cleans_redis(db, r, session):
    live.submit_answer(r, session, qid(db, 1), IN, [0])
    results = [sessions.next_question(db, r, session) for _ in range(7)]
    assert results[-1] == qid(db, 8)
    with pytest.raises(Conflict, match="end the session"):
        sessions.next_question(db, r, session)
    assert db.execute("SELECT status FROM sessions").fetchone()[0] == "running"
    sessions.end_session(db, r, session)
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
    s = live.live_stats(db, r, session)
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
    s = live.live_stats(db, r, session)
    assert s["counts"] == [1, 1] and s["good"] == [0]


# --- resuming after a crash ------------------------------------------------------------------

def test_resume_keeps_a_running_session_going(db, r, session):
    live.submit_answer(r, session, qid(db, 1), IN, [2])
    assert sessions.resume(db, r) == [session]
    assert db.execute("SELECT status FROM sessions").fetchone()[0] == "running"
    assert live.get_current_question(r, session, IN)["question_id"] == qid(db, 1)
    assert live.my_answer(r, session, qid(db, 1), IN) == "[2]"


def test_resume_rebuilds_redis_from_sqlite(db, r, session):
    sessions.next_question(db, r, session)
    live.submit_answer(r, session, qid(db, 2), IN, [1], "dev-a")
    live.submit_answer(r, session, qid(db, 2), "1@gmail.com", [3], "dev-a")
    flush.flush(db, r, session)
    live.submit_answer(r, session, qid(db, 2), "2@gmail.com", [0])  # never flushed: lost with Redis
    r.flushall()
    assert sessions.resume(db, r) == [session]
    q = live.get_current_question(r, session, IN)
    assert q["question_id"] == qid(db, 2) and q["total"] == 8  # the same question, members restored
    assert live.get_current_question(r, session, OUT) is None
    assert live.my_answer(r, session, qid(db, 2), IN) == "[1]"  # flushed answers are back
    stats = live.live_stats(db, r, session)
    assert stats["total_responses"] == 2 and stats["roster_size"] == 5
    assert live.shared_devices(r, session) == [{"fingerprint": "dev-a", "emails": [IN, "1@gmail.com"]}]
    assert live.submit_answer(r, session, qid(db, 2), "2@gmail.com", [0]) == OK


def test_resume_reopens_a_question_left_half_switched(db, r, session):
    r.hset(keys.state(session), "current_question_id", "")  # crashed between closing q1 and opening q2
    sessions.resume(db, r)
    assert live.get_current_question(r, session, IN)["question_id"] == qid(db, 1)


def test_ensure_live_does_nothing_while_redis_is_fine(db, r, session):
    assert sessions.ensure_live(db, r, session) is False
    r.flushall()
    assert sessions.ensure_live(db, r, session) is True


# --- sessions with no group --------------------------------------------------------------------

def test_open_session_takes_every_user(db, r, poll):
    sid = sessions.start_session(db, r, poll, None)
    assert sessions.find_running_session(db, OUT) == sid and sessions.may_join(db, sid, OUT)
    assert live.get_current_question(r, sid, OUT) is not None
    assert live.submit_answer(r, sid, qid(db, 1), OUT, [0]) == OK
    stats = live.live_stats(db, r, sid, connected={IN})
    assert [p["email"] for p in stats["roster"]] == [IN, OUT] and stats["total_responses"] == 1
    other = sessions.start_session(db, r, poll, "")  # several open sessions may run at once
    assert sessions.find_running_session(db, OUT) == other
    sessions.end_session(db, r, sid)
    from pollan.summary import session_summary
    s = session_summary(db, sid)
    assert s["open"] and s["total"] == s["present"] == 1 and s["absent"] == []
    assert [x["group_name"] for x in sessions.list_sessions(db)] == [None, None]


def test_start_needs_a_poll_with_questions(db, r, poll):
    with pytest.raises(NotFound):
        sessions.start_session(db, r, 999, "CS101")
    with pytest.raises(NotFound):
        sessions.start_session(db, r, poll, "nope")
    for q in polls.list_questions(db, poll):
        polls.delete_question(db, q["question_id"])
    with pytest.raises(Conflict, match="no questions"):
        sessions.start_session(db, r, poll, "CS101")


# --- devices ---------------------------------------------------------------------------------

def test_shared_device_alerts_once_per_pairing(db, r, session):
    assert live.check_device(r, session, IN, "dev") is True
    assert live.check_device(r, session, "1@gmail.com", "dev") is True
    assert live.check_device(r, session, "1@gmail.com", "dev") is True  # seen before: no new alert
    assert live.alerts(r, session) == [{"type": "fingerprint_alert", "fingerprint": "dev", "email": "1@gmail.com",
                                        "also_seen_as": [IN], "blocked": False}]
    assert live.alerts(r, session, 1) == []


def test_block_policy_refuses_the_second_student(db, r, session):
    assert live.check_device(r, session, IN, "dev", policy="block")
    assert not live.check_device(r, session, "1@gmail.com", "dev", policy="block")
    assert live.alerts(r, session)[0]["blocked"] is True
    assert live.shared_devices(r, session) == []  # the blocked student was never let on


# --- editing questions -----------------------------------------------------------------------

def test_edit_and_delete_unused_questions(db, r, poll):
    q1 = qid(db, 1)
    q = polls.update_question(db, q1, {"prompt": "First letter?", "options": ["A", "B"], "correct": [0, 1]})
    assert q["prompt"] == "First letter?" and q["options"] == ["A", "B"] and q["type"] == "mcq"
    q = polls.update_question(db, q1, {"type": "frq", "correct": None})
    assert q["options"] == [] and q["correct"] is None
    with pytest.raises(Invalid, match="slider"):
        polls.update_question(db, q1, {"type": "slider", "options": [0, 500], "correct": [1]})
    with pytest.raises(Invalid, match="prompt"):
        polls.update_question(db, q1, {"prompt": "  "})
    with pytest.raises(Invalid, match="cannot change"):
        polls.update_question(db, q1, {"poll_id": 3})
    polls.delete_question(db, qid(db, 8))
    assert len(polls.list_questions(db, poll)) == 7
    with pytest.raises(NotFound):
        polls.get_question(db, 12345)


def test_used_questions_cannot_change(db, r, session):
    with pytest.raises(Conflict, match="used in a session"):
        polls.update_question(db, qid(db, 1), {"prompt": "x"})
    sessions.end_session(db, r, session)
    with pytest.raises(Conflict):
        polls.delete_question(db, qid(db, 1))  # asked once: part of the record for good
    polls.delete_question(db, qid(db, 5))  # never asked, and its poll is no longer running


def test_upload_errors_have_http_statuses(db):
    with pytest.raises(Invalid, match="line 2"):
        polls.upload_poll(db, "# T\nstray\n", "host@gmail.com")
    with pytest.raises(Conflict, match="already exists"):
        polls.upload_poll(db, TEMPLATE.read_text(), "host@gmail.com")
        polls.upload_poll(db, TEMPLATE.read_text(), "host@gmail.com")


# --- fill in the blank -----------------------------------------------------------------------

FIB_MD = """# Blanks
1. A ____ is LIFO and a ___ is FIFO. #fib
\t- stack
\t- queue | line
2. Name a data structure: ____ #fib
"""


def fib_session(db, r):
    poll_id = polls.upload_poll(db, FIB_MD, polls.default_creator(db))
    q1, q2 = [q["question_id"] for q in polls.list_questions(db, poll_id)]
    return sessions.start_session(db, r, poll_id, "CS101"), q1, q2


def test_fill_in_the_blank_live(db, r):
    sid, q1, q2 = fib_session(db, r)
    student = live.get_current_question(r, sid, IN)
    assert student["type"] == "fib" and student["blanks"] == 2 and student["options"] == []
    assert "stack" not in json.dumps(student) and "correct" not in student  # the accepted answers stay hidden
    assert live.submit_answer(r, sid, q1, IN, ["Stack", "LINE"]) == OK
    assert live.submit_answer(r, sid, q1, "1@gmail.com", ["stack", "pile"]) == OK
    assert live.submit_answer(r, sid, q1, "2@gmail.com", ["stack"]) == INVALID  # one text per blank
    assert live.submit_answer(r, sid, q1, "2@gmail.com", "stack") == INVALID
    assert live.submit_answer(r, sid, q1, "2@gmail.com", ["", " "]) == INVALID
    assert live.submit_answer(r, sid, q2, IN, ["x", "y"]) == CLOSED  # not the open question
    s = live.live_stats(db, r, sid)
    assert s["correct"] == [["stack"], ["queue", "line"]]
    assert s["labels"] == ["Correct", "Not correct"] and s["counts"] == [1, 1] and s["good"] == [0]
    assert s["marks"] == {IN: True, "1@gmail.com": False}
    assert sorted(s["responses"]) == [[IN, "Stack | LINE"], ["1@gmail.com", "stack | pile"]]
    assert s["answer_counts"] == {"Stack | LINE": 1, "stack | pile": 1} and s["total_responses"] == 2
    flush.flush(db, r, sid)
    assert answers(db, sid)[(q1, IN)]["submission"] == '["Stack", "LINE"]'


def test_fill_in_the_blank_without_answers_lists_but_does_not_score(db, r):
    sid, q1, q2 = fib_session(db, r)
    sessions.next_question(db, r, sid)
    live.submit_answer(r, sid, q2, IN, " Queue ")
    live.submit_answer(r, sid, q2, "1@gmail.com", ["queue"])
    live.submit_answer(r, sid, q2, "2@gmail.com", ["Stack"])
    s = live.live_stats(db, r, sid)
    assert s["counts"] is None and s["marks"] is None and s["correct"] == []
    assert s["answer_counts"] == {"Queue": 2, "Stack": 1}  # case and spacing do not split an answer


def test_written_answers_keep_the_shape_the_host_page_reads(db, r, session):
    for _ in range(4):
        sessions.next_question(db, r, session)
    live.submit_answer(r, session, qid(db, 5), IN, "Ada")
    s = live.live_stats(db, r, session)
    assert s["responses"] == [[IN, "Ada"]] and s["marks"] is None and s["counts"] is None


def test_many_written_answers_are_all_listed(db, r, session):
    for _ in range(4):
        sessions.next_question(db, r, session)
    q = qid(db, 5)
    emails = [f"{i}@gmail.com" for i in range(5)]
    for email in emails:
        live.submit_answer(r, session, q, email, f"a{email[0]}")
    assert len(live.live_stats(db, r, session)["responses"]) == 5 and live.LATEST_RESPONSES >= 200


def test_editing_a_question_into_fill_in_the_blank(db, r, poll):
    q1 = qid(db, 1)
    q = polls.update_question(db, q1, {"type": "fib", "prompt": "The capital of France is ____.",
                                       "correct": [["Paris"]]})
    assert q["type"] == "fib" and q["options"] == [] and q["correct"] == [["Paris"]]  # the old options go
    with pytest.raises(Invalid, match="2 blanks but 1"):
        polls.update_question(db, q1, {"prompt": "A ___ and a ___", "correct": [["x"]]})
    with pytest.raises(Invalid, match="at least one blank"):
        polls.update_question(db, q1, {"prompt": "no blanks left"})


# --- creating a poll from structured data (the poll builder) ---------------------------------

BUILT = [
    {"prompt": "Pick one", "type": "mcq", "options": [" A ", "B"], "correct": [1]},
    {"prompt": "Pick some", "type": "msq", "options": ["x", "y", "z"], "correct": [0, 2]},
    {"prompt": "Why?", "type": "frq"},
    {"prompt": "How many?", "type": "slider", "options": [0, 10], "correct": [4]},
    {"prompt": "Order them", "type": "order", "options": ["first", "second", "third"]},
    {"prompt": "A ___ and a ___", "type": "fib", "correct": [[" x "], ["y", "z"]]},
    {"prompt": "Unscored ___", "type": "fib", "options": [], "correct": []},
]


def test_create_poll_saves_every_type(db):
    poll_id = polls.create_poll(db, "  Built   in the app ", BUILT, "host@gmail.com")
    assert db.execute("SELECT title FROM polls WHERE poll_id = ?", (poll_id,)).fetchone()[0] == "Built in the app"
    qs = polls.list_questions(db, poll_id)
    assert [q["position"] for q in qs] == list(range(1, 8))
    assert [q["type"] for q in qs] == ["mcq", "msq", "frq", "slider", "order", "fib", "fib"]
    assert qs[0]["options"] == ["A", "B"]  # trimmed
    assert qs[2]["options"] == [] and qs[2]["correct"] is None  # frq: nothing to give
    assert qs[4]["correct"] == [0, 1, 2]  # an order question's answer is its own order
    assert qs[5]["correct"] == [["x"], ["y", "z"]] and qs[6]["correct"] == []


def test_a_built_poll_can_be_run(db, r):
    poll_id = polls.create_poll(db, "Built", BUILT, "host@gmail.com")
    sid = sessions.start_session(db, r, poll_id, None)
    assert [sessions.next_question(db, r, sid) for _ in range(6)] == [q["question_id"] for q in
                                                                       polls.list_questions(db, poll_id)[1:]]


@pytest.mark.parametrize("title, questions, message", [
    ("", BUILT, "needs a title"),
    ("   ", BUILT, "needs a title"),
    (None, BUILT, "needs a title"),
    ("T" * 201, BUILT, "title is too long"),
    ("T", [], "at least one question"),
    ("T", None, "at least one question"),
    ("T", [{"prompt": "q", "type": "frq"}] * 201, "at most 200"),
    ("T", ["nope"], "question 1: expected an object"),
    ("T", [{"prompt": " ", "type": "frq"}], "question 1: the prompt cannot be empty"),
    ("T", [{"prompt": "x" * 10_001, "type": "frq"}], "prompt is too long"),
    ("T", [{"prompt": "q", "type": "essay"}], "question 1: type must be one of"),
    ("T", [{"prompt": "q", "type": "frq"}, {"prompt": "q", "type": "mcq", "options": [], "correct": []}],
     "question 2: a choice question needs at least one option"),
    ("T", [{"prompt": "q", "type": "mcq", "options": ["a", "b"], "correct": [5]}], "question 1: correct must list"),
    ("T", [{"prompt": "q", "type": "slider", "options": [0, 10]}], "slider"),  # no correct value to guess
    ("T", [{"prompt": "q", "type": "slider", "options": [10, 0], "correct": [5]}], "slider"),
    ("T", [{"prompt": "q", "type": "order", "options": ["only"]}], "at least two items"),
    ("T", [{"prompt": "q", "type": "frq", "options": ["a"]}], "no options"),
    ("T", [{"prompt": "no blank", "type": "fib"}], "at least one blank"),
    ("T", [{"prompt": "a ___ b ___", "type": "fib", "correct": [["x"]]}], "2 blanks but 1"),
    ("T", [{"prompt": "a ___", "type": "fib", "correct": [[]]}], "1 to 20 accepted"),
])
def test_create_poll_rejects_bad_input(db, title, questions, message):
    with pytest.raises(Invalid, match=message):
        polls.create_poll(db, title, questions, "host@gmail.com")
    assert db.execute("SELECT COUNT(*) FROM polls").fetchone()[0] == 0  # nothing half saved


def test_create_poll_title_must_be_new(db, poll):
    with pytest.raises(Conflict, match="already exists"):
        polls.create_poll(db, "Test question", BUILT, "host@gmail.com")


# --- an older database -----------------------------------------------------------------------

def old_database(path):
    """A pollan.db made before fill in the blank: the same schema with the old CHECK on questions.type."""
    old = pdb.SCHEMA.read_text().replace(", 'fib'", "")
    assert "'fib'" not in old
    conn = sqlite3.connect(path)
    conn.executescript(old)
    conn.execute("INSERT INTO users VALUES ('host@gmail.com', 'x', 'H', 'H', 'host'), ('a@gmail.com', 'x', 'A', 'A', 'user')")
    conn.execute("INSERT INTO polls VALUES (1, 'Old', '2025-01-01T00:00:00', 'host@gmail.com')")
    conn.execute("INSERT INTO questions VALUES (1, 1, 1, 'Pick', 'mcq', '[\"a\",\"b\"]', '[0]')")
    conn.execute("INSERT INTO questions VALUES (2, 1, 2, 'Why?', 'frq', '[]', NULL)")
    conn.execute("DELETE FROM questions WHERE question_id = 2")  # the autoincrement counter now runs ahead of the rows
    conn.execute("INSERT INTO sessions VALUES (1, 1, NULL, 'ended', NULL, '2025-01-01T00:00:00', '2025-01-01T00:01:00')")
    conn.execute("INSERT INTO session_questions VALUES (1, 1, '2025-01-01T00:00:00', '2025-01-01T00:01:00')")
    conn.execute("INSERT INTO answers VALUES (1, 1, 'a@gmail.com', '[0]', '2025-01-01T00:00:30', '7')")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):  # the old table really refuses the new type
        conn.execute("INSERT INTO questions VALUES (9, 1, 9, 'x ___', 'fib', '[]', '[]')")
    conn.close()


def test_an_older_database_is_upgraded_in_place(tmp_path):
    path = tmp_path / "old.db"
    old_database(path)
    conn = pdb.connect(path)
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1  # back on after the rebuild
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert [tuple(row) for row in conn.execute("SELECT question_id, type, answers FROM questions")] == [
            (1, "mcq", '["a","b"]')]
        assert conn.execute("SELECT submission FROM answers").fetchone()[0] == "[0]"  # answers kept and still linked
        poll_id = polls.create_poll(conn, "New", [{"prompt": "A ___", "type": "fib", "correct": [["x"]]}],
                                    "host@gmail.com")
        assert polls.list_questions(conn, poll_id)[0]["question_id"] > 2  # ids carry on, none are reused
        with pytest.raises(sqlite3.IntegrityError):  # the rest of the constraints survived the rebuild
            conn.execute("INSERT INTO questions VALUES (50, 1, 1, 'dup position', 'frq', '[]', NULL)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO questions VALUES (51, 1, 9, 'x', 'essay', '[]', NULL)")
    finally:
        conn.close()
    again = pdb.connect(path)  # a second start does not rebuild anything
    assert again.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 2
    again.close()


def test_a_new_database_needs_no_upgrade(tmp_path):
    conn = pdb.connect(tmp_path / "new.db")
    assert "'fib'" in conn.execute("SELECT sql FROM sqlite_master WHERE name = 'questions'").fetchone()[0]
    assert not [t for t in conn.execute("SELECT name FROM sqlite_master") if "rebuilt" in t[0]]
    conn.close()
