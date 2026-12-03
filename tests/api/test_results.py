"""Results: the summary, attendance, scores, the device report and the CSV exports
(spec: *Results*, rules 8 and 9, *CSV files*)."""

import csv
import io
import json
import sqlite3

import pytest

from tests.helpers import (HOST_EMAIL, HOST_PASSWORD, answer, assert_error, bearer, join, login, receive,
                           start_session)

POLL = [
    {"type": "mcq", "prompt": "2+2?", "options": ["3", "4"], "correct": [1]},
    {"type": "msq", "prompt": "Even?", "options": ["2", "3", "4"], "correct": [0, 2]},
    {"type": "frq", "prompt": "Thoughts?"},
    {"type": "slider", "prompt": "Hours?", "min": 0, "max": 30, "correct": 21},
    {"type": "order", "prompt": "Fastest first", "options": ["O(1)", "O(log n)", "O(n)"]},
    {"type": "mcq", "prompt": "Enjoyed it?", "options": ["Yes", "No"]},  # not scored
]
TITLE = "Week 3: Sorting!"
SLUG = "week-3-sorting"

PEOPLE = [("abe@example.test", "Abe", "Adams"), ("ben@example.test", "Ben", "Brown"),
          ("cy@example.test", "Cy", "Cole"), ("dee@example.test", "Dee", "Diaz")]

# position -> [(email, submission, fingerprint)]
ANSWERS = {
    1: [("abe@example.test", 1, "dev-abe"), ("ben@example.test", 0, "shared"), ("cy@example.test", 1, "shared")],
    2: [("abe@example.test", [2, 0], "dev-abe"), ("ben@example.test", [0], "shared")],
    3: [("abe@example.test", "Hi", "dev-abe"), ("ben@example.test", "=SUM(A1)", "shared")],
    4: [("abe@example.test", 21, "dev-abe")],
    5: [("abe@example.test", [0, 1, 2], "dev-abe"), ("ben@example.test", [2, 1, 0], "shared")],
    6: [("abe@example.test", 0, "dev-abe")],
}


def headers_for(c):
    return bearer(login(c, HOST_EMAIL, HOST_PASSWORD).json()["token"])


def run(c, h, make_participant, group=True, end=True, upto=6, title=TITLE):
    """Registers PEOPLE (once), runs the poll with ANSWERS up to `upto`, and ends unless told not to.
    Returns (session_id, poll)."""
    tokens = {}
    for email, first, last in PEOPLE:
        r = c.post("/auth/login", json={"email": email, "password": "password1"})
        tokens[email] = bearer(r.json()["token"]) if r.status_code == 200 else make_participant(email, first, last)
    group_id = None
    if group:
        g = c.post("/groups", json={"name": f"G {title}", "members": [p[0] for p in PEOPLE]}, headers=h)
        group_id = g.json()["group_id"]
    session, poll = start_session(c, h, POLL, group_id=group_id, title=title)
    for position in range(1, upto + 1):
        if position > 1:
            assert c.post("/sessions/current/next", headers=h).status_code == 200
        qid = poll["questions"][position - 1]["question_id"]
        for email, submission, fp in ANSWERS[position]:
            with join(c, tokens[email], fp) as ws:
                receive(ws, "question")
                assert answer(ws, qid, submission, fp)["type"] == "answer_ack"
    if end:
        assert c.post("/sessions/current/end", headers=h).status_code == 200
    return session["session_id"], poll


@pytest.fixture
def ended(client, host_headers, make_participant):
    return run(client, host_headers, make_participant)


def summary(c, h, session_id):
    r = c.get(f"/sessions/{session_id}/summary", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def read_csv(response):
    assert response.content.startswith(b"\xef\xbb\xbf")  # UTF-8 with a BOM
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


# ---- who may read ----

@pytest.mark.parametrize("path", ["summary", "export/results.csv", "export/attendance.csv", "export/scores.csv"])
def test_results_are_for_the_host_only(client, make_participant, path):
    assert_error(client.get(f"/sessions/1/{path}"), 401)
    assert_error(client.get(f"/sessions/1/{path}", headers=make_participant("pat@example.test")), 403)


@pytest.mark.parametrize("path", ["summary", "export/results.csv", "export/attendance.csv", "export/scores.csv"])
def test_an_unknown_session_is_404(client, host_headers, path):
    assert_error(client.get(f"/sessions/999/{path}", headers=host_headers), 404)


# ---- the summary ----

def test_summary_session_part(client, host_headers, ended):
    session_id, _ = ended
    s = summary(client, host_headers, session_id)
    assert set(s) == {"session", "questions", "attendance", "scores", "shared_devices"}
    info = s["session"]
    assert info["session_id"] == session_id and info["title"] == TITLE and info["status"] == "ended"
    assert info["group_name"] == f"G {TITLE}" and info["start_time"] and info["end_time"]
    assert info["rule"] == {"mode": "any", "min_fraction": 0.5}


def test_summary_questions_part(client, host_headers, ended):
    session_id, poll = ended
    qs = summary(client, host_headers, session_id)["questions"]
    assert [(q["position"], q["type"], q["opened"], q["responded"]) for q in qs] == [
        (1, "mcq", True, 3), (2, "msq", True, 2), (3, "frq", True, 2),
        (4, "slider", True, 1), (5, "order", True, 2), (6, "mcq", True, 1)]
    assert [q["question_id"] for q in qs] == [q["question_id"] for q in poll["questions"]]
    assert qs[0]["prompt"] == "2+2?"
    # every scored question's tally has mean_credit, the unrounded average credit of its responses
    mean_credits = [q["tally"].pop("mean_credit", "none") for q in qs]
    assert mean_credits == [pytest.approx(2 / 3), pytest.approx(0.75), "none", pytest.approx(1),
                            pytest.approx(2 / 3), "none"]  # msq: 1 and 0.5; order: 1 and 1/3
    assert qs[0]["tally"] == {"labels": ["3", "4"], "counts": [1, 2], "correct": [1]}
    assert qs[1]["tally"] == {"labels": ["2", "3", "4"], "counts": [2, 0, 1], "correct": [0, 2]}
    assert qs[3]["tally"] == {"values": [[21, 1]], "correct": 21}
    assert qs[4]["tally"] == {"labels": ["O(1)", "O(log n)", "O(n)"], "mean_position": [2, 2, 2]}
    assert qs[5]["tally"] == {"labels": ["Yes", "No"], "counts": [1, 0], "correct": []}
    assert sorted(g["text"] for g in qs[2]["tally"]["groups"]) == ["=SUM(A1)", "Hi"]


def test_attendance_with_any(client, host_headers, ended):
    session_id, _ = ended
    a = summary(client, host_headers, session_id)["attendance"]
    assert a["question_total"] == 6
    assert a["present"] == [
        {"email": "abe@example.test", "first_name": "Abe", "last_name": "Adams", "responded": 6},
        {"email": "ben@example.test", "first_name": "Ben", "last_name": "Brown", "responded": 4},
        {"email": "cy@example.test", "first_name": "Cy", "last_name": "Cole", "responded": 1}]
    assert a["absent"] == [{"email": "dee@example.test", "first_name": "Dee", "last_name": "Diaz"}]


def test_attendance_with_fraction(make_client, host, make_participant):
    c = make_client(participation__mode="fraction", participation__min_fraction=0.5)
    h = headers_for(c)
    session_id, _ = run(c, h, make_participant)
    a = summary(c, h, session_id)["attendance"]
    assert [p["email"] for p in a["present"]] == ["abe@example.test", "ben@example.test"]  # 6/6 and 4/6
    assert [p["email"] for p in a["absent"]] == ["cy@example.test", "dee@example.test"]  # 1/6 and 0/6


def test_attendance_keeps_the_rule_copied_at_start(make_client, host, make_participant):
    first = make_client(participation__mode="fraction", participation__min_fraction=0.5)
    session_id, _ = run(first, headers_for(first), make_participant)
    later = make_client(participation__mode="any")  # the configuration changed afterwards
    s = summary(later, headers_for(later), session_id)
    assert s["session"]["rule"] == {"mode": "fraction", "min_fraction": 0.5}
    assert [p["email"] for p in s["attendance"]["present"]] == ["abe@example.test", "ben@example.test"]


def test_attendance_divides_by_every_question_even_when_ended_early(make_client, host, make_participant):
    c = make_client(participation__mode="fraction", participation__min_fraction=0.5)
    h = headers_for(c)
    session_id, _ = run(c, h, make_participant, upto=2)  # ended after question 2 of 6
    s = summary(c, h, session_id)
    assert s["attendance"]["question_total"] == 6
    assert s["attendance"]["present"] == []  # Abe answered 2 of 6, under half
    assert [q["opened"] for q in s["questions"]] == [True, True, False, False, False, False]
    assert s["questions"][2]["responded"] == 0
    assert s["questions"][3]["tally"] == {"values": [], "correct": 21, "mean_credit": None}


def test_a_session_with_no_group_has_no_absentees(client, host_headers, make_participant):
    session_id, _ = run(client, host_headers, make_participant, group=False)
    s = summary(client, host_headers, session_id)
    assert s["session"]["group_id"] is None and s["session"]["group_name"] is None
    assert [p["email"] for p in s["attendance"]["present"]] == ["abe@example.test", "ben@example.test",
                                                                "cy@example.test"]
    assert s["attendance"]["absent"] == []


def test_scores(client, host_headers, ended):
    """A score is the sum of credits, unrounded. Ben: mcq 0, msq 0.5 (one of two correct options), order 1/3
    (only the middle item in place)."""
    session_id, _ = ended
    scores = summary(client, host_headers, session_id)["scores"]
    assert scores["scored_total"] == 4  # mcq, msq, slider and order; not the frq or the mcq without correct
    assert scores["participants"] == [
        {"email": "abe@example.test", "first_name": "Abe", "last_name": "Adams", "score": pytest.approx(4)},
        {"email": "ben@example.test", "first_name": "Ben", "last_name": "Brown", "score": pytest.approx(5 / 6)},
        {"email": "cy@example.test", "first_name": "Cy", "last_name": "Cole", "score": pytest.approx(1)},
        {"email": "dee@example.test", "first_name": "Dee", "last_name": "Diaz", "score": pytest.approx(0)}]


def test_scores_do_not_affect_attendance(make_client, host, make_participant):
    """Under `fraction`, Ben scores 5/6 and is present, and Cy scores more, 1, and is absent."""
    c = make_client(participation__mode="fraction", participation__min_fraction=0.5)
    h = headers_for(c)
    session_id, _ = run(c, h, make_participant)
    s = summary(c, h, session_id)
    scores = {p["email"]: p["score"] for p in s["scores"]["participants"]}
    present = {p["email"] for p in s["attendance"]["present"]}
    assert scores["ben@example.test"] == pytest.approx(5 / 6) and "ben@example.test" in present
    assert scores["cy@example.test"] == 1 and "cy@example.test" not in present


def test_scores_without_a_group_list_only_those_who_responded(client, host_headers, make_participant):
    session_id, _ = run(client, host_headers, make_participant, group=False)
    emails = [p["email"] for p in summary(client, host_headers, session_id)["scores"]["participants"]]
    assert emails == ["abe@example.test", "ben@example.test", "cy@example.test"]


def test_a_poll_with_nothing_scored_has_no_scores(client, host_headers, make_participant):
    session, _ = start_session(client, host_headers, [{"type": "frq", "prompt": "Hi?"},
                                                      {"type": "mcq", "prompt": "Ok?", "options": ["Y", "N"]}])
    client.post("/sessions/current/end", headers=host_headers)
    assert summary(client, host_headers, session["session_id"])["scores"] is None


def test_shared_devices(client, host_headers, ended):
    session_id, _ = ended
    devices = summary(client, host_headers, session_id)["shared_devices"]
    assert devices == [{"emails": ["ben@example.test", "cy@example.test"], "responses": 5}]
    assert "shared" not in str(devices)  # raw fingerprints are never shown


def test_a_running_session_shows_what_is_saved_so_far(make_client, host, make_participant):
    c = make_client(flush_interval_seconds=10)
    h = headers_for(c)
    session_id, _ = run(c, h, make_participant, end=False, upto=2)  # question 1 flushed by "next"; 2 not yet
    s = summary(c, h, session_id)
    assert s["session"]["status"] == "running" and s["session"]["end_time"] is None
    assert [q["opened"] for q in s["questions"]] == [True, True, False, False, False, False]
    assert s["questions"][0]["responded"] == 3
    assert s["questions"][1]["responded"] == 0


def test_the_session_list_counts_present_with_the_sessions_rule(client, host_headers, ended):
    session_id, _ = ended
    listed = {s["session_id"]: s for s in client.get("/sessions", headers=host_headers).json()}
    assert listed[session_id]["present"] == 3
    assert listed[session_id]["roster_size"] == 4


# ---- the CSV exports ----

def test_results_csv(client, host_headers, ended):
    session_id, _ = ended
    r = client.get(f"/sessions/{session_id}/export/results.csv", headers=host_headers)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    assert f"pollan-{session_id}-{SLUG}-results.csv" in r.headers["content-disposition"]
    rows = read_csv(r)
    assert list(rows[0]) == ["session_id", "position", "type", "prompt", "email", "first_name", "last_name",
                             "response", "credit", "timestamp"]
    got = [(row["position"], row["email"], row["response"], row["credit"]) for row in rows]
    assert got == [
        ("1", "abe@example.test", "4", "1.00"), ("1", "ben@example.test", "3", "0.00"),
        ("1", "cy@example.test", "4", "1.00"),
        ("2", "abe@example.test", "2; 4", "1.00"), ("2", "ben@example.test", "2", "0.50"),
        ("3", "abe@example.test", "Hi", ""), ("3", "ben@example.test", "'=SUM(A1)", ""),
        ("4", "abe@example.test", "21", "1.00"),
        ("5", "abe@example.test", "O(1) > O(log n) > O(n)", "1.00"),
        ("5", "ben@example.test", "O(n) > O(log n) > O(1)", "0.33"),
        ("6", "abe@example.test", "Yes", ""),
    ]
    assert all(row["session_id"] == str(session_id) for row in rows)
    assert rows[0]["type"] == "mcq" and rows[0]["prompt"] == "2+2?"
    assert rows[0]["first_name"] == "Abe" and rows[0]["last_name"] == "Adams" and rows[0]["timestamp"]


def test_attendance_csv(client, host_headers, ended):
    session_id, _ = ended
    r = client.get(f"/sessions/{session_id}/export/attendance.csv", headers=host_headers)
    assert r.status_code == 200
    assert f"pollan-{session_id}-{SLUG}-attendance.csv" in r.headers["content-disposition"]
    rows = read_csv(r)
    assert list(rows[0]) == ["email", "first_name", "last_name", "status", "responded", "question_total"]
    assert [(row["email"], row["status"], row["responded"], row["question_total"]) for row in rows] == [
        ("abe@example.test", "present", "6", "6"), ("ben@example.test", "present", "4", "6"),
        ("cy@example.test", "present", "1", "6"), ("dee@example.test", "absent", "0", "6")]


def test_scores_csv(client, host_headers, ended):
    session_id, _ = ended
    r = client.get(f"/sessions/{session_id}/export/scores.csv", headers=host_headers)
    assert r.status_code == 200
    assert f"pollan-{session_id}-{SLUG}-scores.csv" in r.headers["content-disposition"]
    rows = read_csv(r)
    assert list(rows[0]) == ["email", "first_name", "last_name", "score", "scored_total"]
    assert [(row["email"], row["score"], row["scored_total"]) for row in rows] == [
        ("abe@example.test", "4.00", "4"), ("ben@example.test", "0.83", "4"),
        ("cy@example.test", "1.00", "4"), ("dee@example.test", "0.00", "4")]


def test_scores_csv_without_scored_questions_is_409(client, host_headers):
    session, _ = start_session(client, host_headers, [{"type": "frq", "prompt": "Hi?"}])
    client.post("/sessions/current/end", headers=host_headers)
    assert_error(client.get(f"/sessions/{session['session_id']}/export/scores.csv", headers=host_headers), 409)


@pytest.mark.parametrize("title, slug", [
    ("Week 1", "week-1"), ("  Café & Co.  ", "caf-co"), ("***", "poll"), ("A--B", "a-b")])
def test_file_names_use_the_title_slug(client, host_headers, title, slug):
    session, _ = start_session(client, host_headers, [{"type": "frq", "prompt": "Hi?"}], title=title)
    r = client.get(f"/sessions/{session['session_id']}/export/attendance.csv", headers=host_headers)
    assert f"pollan-{session['session_id']}-{slug}-attendance.csv" in r.headers["content-disposition"]


def test_formula_injection_is_guarded_but_numbers_are_kept(client, host_headers, make_participant):
    pat = make_participant("pat@example.test", "@Pat", "+Plus")
    _, poll = start_session(client, host_headers, [
        {"type": "slider", "prompt": "-Temperature?", "min": -10, "max": 10, "correct": -5},
        {"type": "frq", "prompt": "Note?"}])
    with join(client, pat) as ws:
        receive(ws, "question")
        answer(ws, poll["questions"][0]["question_id"], -5)
    client.post("/sessions/current/next", headers=host_headers)
    with join(client, pat) as ws:
        receive(ws, "question")
        answer(ws, poll["questions"][1]["question_id"], "-1+2")
    session_id = client.post("/sessions/current/end", headers=host_headers).json()["session_id"]
    rows = read_csv(client.get(f"/sessions/{session_id}/export/results.csv", headers=host_headers))
    assert rows[0]["response"] == "-5"  # a number stays a number
    assert rows[0]["prompt"] == "'-Temperature?"
    assert rows[0]["first_name"] == "'@Pat" and rows[0]["last_name"] == "'+Plus"
    assert rows[1]["response"] == "'-1+2"  # not a number, so guarded


# ---- partial credit (spec: rule 8, *Question types*) ----

def answer_one(c, headers, qid, submission, fp):
    with join(c, headers, fp) as ws:
        receive(ws, "question")
        assert answer(ws, qid, submission, fp)["type"] == "answer_ack"


def test_the_credit_examples(client, host_headers, make_participant):
    """The examples under *Question types*: msq with correct A and C among A to E, order 1 2 3 4."""
    who = [make_participant(f"p{i}@example.test", "P", last) for i, last in enumerate("ABCDE")]
    _, poll = start_session(client, host_headers, [
        {"type": "msq", "prompt": "Pick", "options": list("ABCDE"), "correct": [0, 2]},
        {"type": "order", "prompt": "Rank", "options": ["1", "2", "3", "4"]}])
    for headers, ticked, i in zip(who, [[0, 2], [0], [0, 2, 3], [0, 1], [0, 1, 2, 3, 4]], range(5)):
        answer_one(client, headers, poll["questions"][0]["question_id"], ticked, f"d{i}")
    client.post("/sessions/current/next", headers=host_headers)
    for headers, order, i in zip(who, [[0, 1, 3, 2], [1, 2, 3, 0]], range(2)):
        answer_one(client, headers, poll["questions"][1]["question_id"], order, f"d{i}")
    session_id = client.post("/sessions/current/end", headers=host_headers).json()["session_id"]
    rows = read_csv(client.get(f"/sessions/{session_id}/export/results.csv", headers=host_headers))
    assert [(row["position"], row["credit"]) for row in rows] == [
        ("1", "1.00"), ("1", "0.50"), ("1", "0.50"), ("1", "0.00"), ("1", "0.00"),
        ("2", "0.50"), ("2", "0.00")]


def test_scores_add_unrounded_credits(client, host_headers, make_participant):
    """Three credits of 1/3 make 1.00, not 0.99: rounding happens only when shown."""
    pat = make_participant("pat@example.test")
    order = {"type": "order", "prompt": "Rank", "options": ["A", "B", "C"]}
    _, poll = start_session(client, host_headers, [order, dict(order, prompt="Again"), dict(order, prompt="More")])
    for position in range(3):
        if position:
            client.post("/sessions/current/next", headers=host_headers)
        answer_one(client, pat, poll["questions"][position]["question_id"], [0, 2, 1], "d")  # only A in place
    session_id = client.post("/sessions/current/end", headers=host_headers).json()["session_id"]
    assert summary(client, host_headers, session_id)["scores"]["participants"][0]["score"] == pytest.approx(1)
    rows = read_csv(client.get(f"/sessions/{session_id}/export/results.csv", headers=host_headers))
    assert [row["credit"] for row in rows] == ["0.33", "0.33", "0.33"]
    rows = read_csv(client.get(f"/sessions/{session_id}/export/scores.csv", headers=host_headers))
    assert [(row["score"], row["scored_total"]) for row in rows] == [("1.00", "3")]


# ---- fill in the blank in the results (spec: *Results*, *CSV files*, *One-line text*) ----

FIB_POLL = [
    {"type": "fib", "prompt": "A ___ is LIFO; a ___ is FIFO.", "correct": [["Stack"], ["queue", "line"]]},
    {"type": "fib", "prompt": "The capital of France is ___."},  # not scored
]


@pytest.fixture
def fib_ended(client, host_headers, make_participant):
    abe = make_participant("abe@example.test", "Abe", "Adams")
    ben = make_participant("ben@example.test", "Ben", "Brown")
    _, poll = start_session(client, host_headers, FIB_POLL, title="Blanks")
    q1, q2 = (q["question_id"] for q in poll["questions"])
    answer_one(client, abe, q1, ["  stack ", "LINE"], "d-abe")
    answer_one(client, ben, q1, ["stack", ""], "d-ben")
    client.post("/sessions/current/next", headers=host_headers)
    answer_one(client, abe, q2, ["Paris"], "d-abe")
    answer_one(client, ben, q2, [" paris "], "d-ben")
    return client.post("/sessions/current/end", headers=host_headers).json()["session_id"]


def test_the_summary_shows_fib_tallies(client, host_headers, fib_ended):
    scored, unscored = (q["tally"] for q in summary(client, host_headers, fib_ended)["questions"])
    assert scored["blanks"] == 2 and scored["right"] == [2, 1]
    assert scored["mean_credit"] == pytest.approx(0.75)
    assert sorted((g["text"], g["count"]) for g in scored["groups"]) == [("stack | LINE", 1), ("stack | –", 1)]
    assert [(x["email"], x["text"], x["credit"]) for x in scored["latest"]] == [
        ("ben@example.test", "stack | –", 0.5), ("abe@example.test", "stack | LINE", 1)]
    assert set(unscored) == {"blanks", "groups", "latest"}
    assert [g["count"] for g in unscored["groups"]] == [2]
    assert [x["text"] for x in unscored["latest"]] == ["paris", "Paris"]
    assert all("credit" not in x for x in unscored["latest"])


def test_scores_include_fib_credit(client, host_headers, fib_ended):
    scores = summary(client, host_headers, fib_ended)["scores"]
    assert scores["scored_total"] == 1  # the unscored fib does not count
    assert [(p["email"], p["score"]) for p in scores["participants"]] == [
        ("abe@example.test", pytest.approx(1)), ("ben@example.test", pytest.approx(0.5))]
    rows = read_csv(client.get(f"/sessions/{fib_ended}/export/scores.csv", headers=host_headers))
    assert [(row["email"], row["score"]) for row in rows] == [("abe@example.test", "1.00"),
                                                              ("ben@example.test", "0.50")]


def test_results_csv_has_the_fib_one_line_text_and_credit(client, host_headers, fib_ended):
    rows = read_csv(client.get(f"/sessions/{fib_ended}/export/results.csv", headers=host_headers))
    assert [(row["position"], row["type"], row["email"], row["response"], row["credit"]) for row in rows] == [
        ("1", "fib", "abe@example.test", "stack | LINE", "1.00"),
        ("1", "fib", "ben@example.test", "stack | –", "0.50"),
        ("2", "fib", "abe@example.test", "Paris", ""),
        ("2", "fib", "ben@example.test", "paris", "")]


# ---- the written-answer list after the session (spec: *Tallies*, *Results*) ----

def test_the_summary_keeps_the_newest_500_written_answers(client, host_headers, data_dir):
    """The responses are added straight to SQLite after the session ends, since signing up 501 people through
    argon2 would take minutes. The summary is computed on demand from what is stored."""
    session, poll = start_session(client, host_headers, [{"type": "frq", "prompt": "Thoughts?"}])
    client.post("/sessions/current/end", headers=host_headers)
    people = [(f"w{i:03d}@example.test", f"answer {i}", f"2026-12-02T10:{i // 60:02d}:{i % 60:02d}.000Z")
              for i in range(501)]
    db = sqlite3.connect(data_dir / "pollan.db")
    db.executemany("INSERT INTO accounts VALUES (?, 'not-a-hash', 'W', ?, 'participant')",
                   [(email, email[:4]) for email, _, _ in people])
    db.executemany("INSERT INTO responses VALUES (?, ?, ?, ?, ?, ?)",
                   [(session["session_id"], poll["questions"][0]["question_id"], email, json.dumps(text), ts,
                     f"d-{email}") for email, text, ts in people])
    db.commit()
    db.close()
    tally = summary(client, host_headers, session["session_id"])["questions"][0]["tally"]
    assert len(tally["latest"]) == 500
    assert tally["latest"][0]["text"] == "answer 500" and tally["latest"][-1]["text"] == "answer 1"
    assert len(tally["groups"]) == 501
