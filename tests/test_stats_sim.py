import csv
import random

from pollan import sim, stats, store
from tests.test_store import qid


def finish(db, r, sid, answers_by_q, end_early_after=None):
    """Submit {position: {email: (submission, fp)}}, advancing through the questions, then end."""
    for pos in sorted(answers_by_q):
        for email, (sub, fp) in answers_by_q[pos].items():
            assert store.submit_answer(r, sid, qid(db, pos), email, sub, fp) == store.OK
        if pos == end_early_after:
            break
        store.next_question(db, r, sid)
    store.end_session(db, r, sid)


def test_summary_scores_absentees_and_collisions(db, r, poll):
    sid = store.start_session(db, r, poll, "CS101")
    finish(db, r, sid, {
        1: {"0@gmail.com": ([0], 10), "1@gmail.com": ([1], 10), "2@gmail.com": ([0], 30)},
        2: {"0@gmail.com": ([1], 10), "1@gmail.com": ([1], 11)},
        3: {"0@gmail.com": ([0], 10)},
        4: {"0@gmail.com": ("Ada", 10)},
    })
    s = stats.session_summary(db, sid)
    assert s["graded_total"] == 3 and s["present"] == 3 and s["total"] == 5
    assert sorted(a["email"] for a in s["absent"]) == ["3@gmail.com", "4@gmail.com"]
    scores = {st["email"]: st["score"] for st in s["students"]}
    assert scores["0@gmail.com"] == 3 and scores["1@gmail.com"] == 1 and scores["2@gmail.com"] == 1
    q1 = s["questions"][0]
    assert q1["counts"] == [2, 1, 0, 0] and q1["n_answered"] == 3
    assert s["questions"][3]["responses"] == [("0@gmail.com", "Ada")]
    assert s["collisions"] == {"10": ["0@gmail.com", "1@gmail.com"]}  # 11 and 30 are single-user
    zero = next(st for st in s["students"] if st["email"] == "0@gmail.com")
    assert zero["fingerprints"] == {"10": 4}


def test_ungraded_mcq_and_early_end(db, r):
    store.upload_poll(db, "# Ungraded\n1. Q\n- [ ] a\n- [ ] b\n2. Q2\n- [x] a\n", store.default_creator(db))
    sid = store.start_session(db, r, "Ungraded", "CS101")
    store.submit_answer(r, sid, qid_of(db, "Q"), "0@gmail.com", [0])
    store.end_session(db, r, sid)  # ended during question 1
    s = stats.session_summary(db, sid)
    assert len(s["questions"]) == 1  # question 2 was never opened
    assert s["graded_total"] == 0  # nothing marked correct: ungraded
    assert all(st["score"] == 0 for st in s["students"])


def qid_of(db, prompt):
    return db.execute("SELECT question_id FROM questions WHERE prompt = ?", (prompt,)).fetchone()[0]


def test_csv_export(db, r, poll, tmp_path):
    sid = store.start_session(db, r, poll, "CS101")
    finish(db, r, sid, {1: {"0@gmail.com": ([0], 1)}, 2: {"0@gmail.com": ([1], 1)},
                        3: {}, 4: {"0@gmail.com": ("Ada", 1)}})
    path = stats.export_csv(stats.session_summary(db, sid), tmp_path / "out" / "s.csv")
    rows = list(csv.reader(path.open()))
    assert rows[0] == ["email", "first_name", "last_name", "Q1", "Q2", "Q3", "Q4", "Q5", "score (of 3)"]
    assert len(rows) == 1 + 5
    row = next(x for x in rows if x[0] == "0@gmail.com")
    assert row[3:] == ["A", "4", "", "Ada", "", "2"]  # Q5 has no correct answer: not scored
    absent = next(x for x in rows if x[0] == "4@gmail.com")
    assert absent[3:] == ["", "", "", "", "", "0"]


def test_simulator_respects_the_rules(db, r, poll):
    members = [m for m in (f"{i}@gmail.com" for i in range(50))]
    sid = store.start_session(db, r, poll, "CS492")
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
    assert verdicts.count(store.NOT_MEMBER) == 1 and set(verdicts) <= {store.OK, store.NOT_MEMBER}
    assert store.live_stats(r, sid)["answered"] == len(answers)


def test_simulator_late_events_are_rejected(db, r, poll):
    sid = store.start_session(db, r, poll, "CS101")
    simu = sim.Simulator([f"{i}@gmail.com" for i in range(5)], [], 5, rng=random.Random(2), rate=1.0)
    simu.open_question(r, sid, 0.0)
    store.next_question(db, r, sid)  # host moves on before anyone answered
    assert {sim.deliver(r, sid, e) for e in simu.due(10.0)} == {store.CLOSED}


def test_frq_answers_use_the_word_list():
    assert len(sim.WORDS) == 20
    simu = sim.Simulator(["a@x"], [], 1, rng=random.Random(3))
    text = simu._pick({"type": "frq", "options": []})
    assert text and all(w in sim.WORDS for w in text.split())
