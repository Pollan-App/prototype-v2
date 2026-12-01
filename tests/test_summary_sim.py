import csv
import random

from pollan import exports, live, polls, qtypes, sessions, sim, summary as summaries
from pollan.errors import Conflict
from tests.test_store import qid


def finish(db, r, sid, answers_by_q, end_early_after=None):
    """Submit {position: {email: (submission, fp)}}, advancing through the questions, then end."""
    for pos in sorted(answers_by_q):
        for email, (sub, fp) in answers_by_q[pos].items():
            assert live.submit_answer(r, sid, qid(db, pos), email, sub, fp) == live.OK
        if pos == end_early_after:
            break
        try:
            sessions.next_question(db, r, sid)
        except Conflict:  # that was the last question
            break
    sessions.end_session(db, r, sid)


def test_summary_scores_absentees_and_collisions(db, r, poll):
    sid = sessions.start_session(db, r, poll, "CS101")
    finish(db, r, sid, {
        1: {"0@gmail.com": ([0], 10), "1@gmail.com": ([1], 10), "2@gmail.com": ([0], 30)},
        2: {"0@gmail.com": ([3], 10), "1@gmail.com": ([1], 11)},  # #mcq_1: either marked option is right
        3: {"0@gmail.com": ([1, 3], 10)},
        4: {"0@gmail.com": ([0], 10)},
        5: {"0@gmail.com": ("Ada", 10)},
    }, end_early_after=5)
    s = summaries.session_summary(db, sid)
    assert s["graded_total"] == 4 and s["present"] == 3 and s["total"] == 5
    assert sorted(a["email"] for a in s["absent"]) == ["3@gmail.com", "4@gmail.com"]
    scores = {st["email"]: st["score"] for st in s["students"]}
    assert scores["0@gmail.com"] == 4 and scores["1@gmail.com"] == 1 and scores["2@gmail.com"] == 1
    q1 = s["questions"][0]
    assert q1["counts"] == [2, 1, 0, 0] and q1["n_answered"] == 3
    assert s["questions"][4]["responses"] == [("0@gmail.com", "Ada")]
    assert s["collisions"] == {"10": ["0@gmail.com", "1@gmail.com"]}  # 11 and 30 are single-user
    zero = next(st for st in s["students"] if st["email"] == "0@gmail.com")
    assert zero["fingerprints"] == {"10": 5}


def test_ungraded_mcq_and_early_end(db, r):
    poll = polls.upload_poll(db, "# Ungraded\n1. Q\n- [ ] a\n- [ ] b\n2. Q2\n- [x] a\n", polls.default_creator(db))
    sid = sessions.start_session(db, r, poll, "CS101")
    live.submit_answer(r, sid, qid_of(db, "Q"), "0@gmail.com", [0])
    sessions.end_session(db, r, sid)  # ended during question 1
    s = summaries.session_summary(db, sid)
    assert len(s["questions"]) == 1  # question 2 was never opened
    assert s["graded_total"] == 0  # nothing marked correct: ungraded
    assert all(st["score"] == 0 for st in s["students"])


def qid_of(db, prompt):
    return db.execute("SELECT question_id FROM questions WHERE prompt = ?", (prompt,)).fetchone()[0]


def test_csv_export(db, r, poll, tmp_path):
    sid = sessions.start_session(db, r, poll, "CS101")
    finish(db, r, sid, {1: {"0@gmail.com": ([0], 1)}, 2: {"0@gmail.com": ([1], 1)},
                        3: {}, 4: {"0@gmail.com": ([0], 1)}, 5: {"0@gmail.com": ("Ada", 1)}},
           end_early_after=5)
    [path] = exports.export_session(summaries.session_summary(db, sid), tmp_path / "out", ["results"])
    rows = list(csv.reader(path.open()))
    assert rows[0] == ["email", "first_name", "last_name", "Q1", "Q2", "Q3", "Q4", "Q5", "score (of 4)"]
    assert len(rows) == 1 + 5
    row = next(x for x in rows if x[0] == "0@gmail.com")
    assert row[3:] == ["A", "4", "", "yes", "Ada", "3"]
    absent = next(x for x in rows if x[0] == "4@gmail.com")
    assert absent[3:] == ["", "", "", "", "", "0"]


def test_simulator_respects_the_rules(db, r, poll):
    members = [m for m in (f"{i}@gmail.com" for i in range(50))]
    sid = sessions.start_session(db, r, poll, "CS492")
    outsiders = ["host@gmail.com"]  # not in CS492
    rng = random.Random(1)
    simu = sim.Simulator(members, outsiders, 40, rng=rng)
    assert len(set(simu.users)) == 40
    simu.open_question(r, sid, 0.0)
    answers = [e for e in simu.pending if e.kind == "answer"]
    assert 28 <= len(answers) <= 40  # about 90% of 40
    assert all(0.3 <= e.t <= 10 for e in simu.pending)
    verdicts = [sim.deliver(r, sid, e) for e in simu.due(10.0)]
    assert simu.pending == []
    assert verdicts.count(live.NOT_MEMBER) == 1 and set(verdicts) <= {live.OK, live.NOT_MEMBER}
    assert live.live_stats(db, r, sid)["total_responses"] == len(answers)


def test_simulator_late_events_are_rejected(db, r, poll):
    sid = sessions.start_session(db, r, poll, "CS101")
    simu = sim.Simulator([f"{i}@gmail.com" for i in range(5)], [], 5, rng=random.Random(2), rate=1.0)
    simu.open_question(r, sid, 0.0)
    sessions.next_question(db, r, sid)  # host moves on before anyone answered
    assert {sim.deliver(r, sid, e) for e in simu.due(10.0)} == {live.CLOSED}


def test_frq_answers_use_the_word_list():
    assert len(qtypes.WORDS) == 20
    text = qtypes.get("frq").random_answer(random.Random(3), {"type": "frq", "options": []})
    assert text and all(w in qtypes.WORDS for w in text.split())


def test_grading_every_question_type(db, r, poll):
    sid = sessions.start_session(db, r, poll, "CS101")
    finish(db, r, sid, {
        1: {"0@gmail.com": ([0], 1), "1@gmail.com": ([1], 2)},
        2: {"0@gmail.com": ([1], 1), "1@gmail.com": ([3], 2), "2@gmail.com": ([0], 3)},  # #mcq_1: 1 or 3 is right
        3: {"0@gmail.com": ([1, 3], 1), "1@gmail.com": ([1], 2)},  # #mcq_m: all of them or nothing
        4: {}, 5: {}, 6: {},  # opened but unanswered
        7: {"0@gmail.com": ([21], 1), "1@gmail.com": ([20], 2)},
        8: {"0@gmail.com": ([0, 1, 2, 3], 1), "1@gmail.com": ([1, 0, 2, 3], 2)},
    })
    s = summaries.session_summary(db, sid)
    score = {st["email"]: st["score"] for st in s["students"]}
    assert score["0@gmail.com"] == 5 and score["1@gmail.com"] == 1 and score["2@gmail.com"] == 0
    q2, q7, q8 = s["questions"][1], s["questions"][6], s["questions"][7]
    assert q2["counts"] == [1, 1, 0, 1] and q2["good"] == [1, 3]
    assert q7["counts"][21] == 1 and q7["good"] == [21]
    assert q8["counts"] == [1, 1] and q8["labels"] == ["Correct order", "Other order"]
    zero = next(st for st in s["students"] if st["email"] == "0@gmail.com")
    one = next(st for st in s["students"] if st["email"] == "1@gmail.com")
    assert zero["answers"][q7["question_id"]] == "21"
    assert one["answers"][q8["question_id"]].startswith("$\\mathbb{O}(\\log{n})$ > $\\mathbb{O}(1)$")


def test_simulator_answers_every_type_validly(db, r, poll):
    sid = sessions.start_session(db, r, poll, "CS101")
    simu = sim.Simulator([f"{i}@gmail.com" for i in range(5)], [], 5, rng=random.Random(4), rate=1.0, window=0.5)
    for position in range(1, 9):
        simu.open_question(r, sid, 0.0)
        assert {sim.deliver(r, sid, e) for e in simu.due(10.0)} == {live.OK}, position
        sessions.next_question(db, r, sid) if position < 8 else None


def test_answer_counts_keeps_whole_answers_and_emoji():
    from pollan.live import answer_counts
    got = answer_counts(["Deadlock 🔒", "deadlock  🔒", "Deadlock 🔒", "race conditions", "   ", "🎉"])
    assert got == {"Deadlock 🔒": 3, "race conditions": 1, "🎉": 1}
    assert list(got)[0] == "Deadlock 🔒"


def test_summary_and_exports_of_fill_in_the_blank(db, r):
    md = "# Blanks\n1. A ____ is LIFO. #fib\n\t- stack\n2. Name one: ___ #fib\n"
    poll_id = polls.upload_poll(db, md, polls.default_creator(db))
    q1, q2 = [q["question_id"] for q in polls.list_questions(db, poll_id)]
    sid = sessions.start_session(db, r, poll_id, "CS101")
    for email, text in (("0@gmail.com", ["Stack"]), ("1@gmail.com", ["queue"])):
        assert live.submit_answer(r, sid, q1, email, text, 1) == live.OK
    sessions.next_question(db, r, sid)
    assert live.submit_answer(r, sid, q2, "0@gmail.com", ["Heap"], 1) == live.OK
    sessions.end_session(db, r, sid)
    s = summaries.session_summary(db, sid)
    first, second = s["questions"]
    assert first["graded"] and first["labels"] == ["Correct", "Not correct"] and first["counts"] == [1, 1]
    assert first["marks"] == {"0@gmail.com": True, "1@gmail.com": False}
    assert first["responses"] == [("0@gmail.com", "Stack"), ("1@gmail.com", "queue")]
    assert not second["graded"] and second["counts"] is None and second["marks"] is None
    assert second["responses"] == [("0@gmail.com", "Heap")] and second["answer_counts"] == {"Heap": 1}
    assert s["graded_total"] == 1 and {st["email"]: st["score"] for st in s["students"]}["0@gmail.com"] == 1
    rows = summaries.responses(db, session_id=sid)
    assert [(x["submission"], x["is_correct"]) for x in rows] == [("Stack", True), ("queue", False), ("Heap", None)]
    header, body = exports.results_table(s)
    zero = next(row for row in body if row[0] == "0@gmail.com")
    assert zero[3:6] == ["Stack", "Heap", 1]  # the text of each answer, then the score
    assert exports.render(s, "xlsx")[:2] == b"PK"  # the workbook builds


def test_simulated_students_can_answer_fill_in_the_blank(db, r):
    poll_id = polls.upload_poll(db, "# Sim\n1. Two ___ and ___ #fib\n\t- a\n\t- b\n", polls.default_creator(db))
    sid = sessions.start_session(db, r, poll_id, "CS101")
    question = live.get_current_question(r, sid, "0@gmail.com")
    rng = random.Random(3)
    for email in ("0@gmail.com", "1@gmail.com"):
        assert live.submit_answer(r, sid, question["question_id"], email,
                                  qtypes.get("fib").random_answer(rng, question)) == live.OK
    assert live.live_stats(db, r, sid)["total_responses"] == 2
