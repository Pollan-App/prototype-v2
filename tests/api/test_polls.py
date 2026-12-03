"""Poll endpoints (spec: the *Polls* table, rule 6, *Deletion*)."""

from datetime import datetime

import pytest

from tests.helpers import assert_error

QUESTIONS = [
    {"type": "mcq", "prompt": "What is 2+2?", "options": ["3", "4"], "correct": [1]},
    {"type": "msq", "prompt": "Which are even?", "options": ["2", "3", "4"], "correct": [0, 2]},
    {"type": "frq", "prompt": "Any questions?"},
    {"type": "slider", "prompt": "How many hours?", "min": 0, "max": 30, "correct": 21},
    {"type": "order", "prompt": "Fastest first", "options": ["O(1)", "O(log n)", "O(n)"]},
]


def create(client, headers, title="Week 1", questions=QUESTIONS):
    return client.post("/polls", json={"title": title, "questions": questions}, headers=headers)


def use(client, headers, poll_id):
    """Runs the poll in a session and ends it, which makes the poll used (rule 6)."""
    s = client.post("/sessions", json={"poll_id": poll_id, "group_id": None}, headers=headers)
    assert s.status_code == 201, s.text
    assert client.post("/sessions/current/end", headers=headers).status_code == 200


def strip_ids(questions):
    return [{k: v for k, v in q.items() if k != "question_id"} for q in questions]


@pytest.fixture
def poll(client, host_headers):
    r = create(client, host_headers)
    assert r.status_code == 201, r.text
    return r.json()


# ---- who may call ----

ENDPOINTS = [
    ("GET", "/polls", None),
    ("POST", "/polls", {"title": "X", "questions": QUESTIONS}),
    ("GET", "/polls/1", None),
    ("PUT", "/polls/1", {"title": "X", "questions": QUESTIONS}),
    ("PATCH", "/polls/1", {"title": "Y"}),
    ("DELETE", "/polls/1", None),
    ("POST", "/polls/1/duplicate", {}),
]


@pytest.mark.parametrize("method, path, body", ENDPOINTS)
def test_without_a_token_is_401(client, method, path, body):
    assert_error(client.request(method, path, json=body), 401)


@pytest.mark.parametrize("method, path, body", ENDPOINTS)
def test_a_participant_is_403(client, make_participant, method, path, body):
    headers = make_participant("pat@example.test")
    assert_error(client.request(method, path, json=body, headers=headers), 403)


# ---- create and read ----

def test_no_polls_at_first(client, host_headers):
    assert client.get("/polls", headers=host_headers).json() == []


def test_create_returns_the_poll_with_every_field(client, host_headers, poll):
    assert set(poll) == {"poll_id", "title", "created_at", "used", "questions"}
    assert poll["title"] == "Week 1"
    assert poll["used"] is False
    datetime.strptime(poll["created_at"], "%Y-%m-%dT%H:%M:%S.%fZ")
    assert strip_ids(poll["questions"]) == [dict(q, position=i + 1) for i, q in enumerate(QUESTIONS)]
    assert len({q["question_id"] for q in poll["questions"]}) == len(QUESTIONS)
    assert client.get(f"/polls/{poll['poll_id']}", headers=host_headers).json() == poll


def test_list_shows_the_question_count_and_used(client, host_headers, poll):
    assert client.get("/polls", headers=host_headers).json() == [{
        "poll_id": poll["poll_id"], "title": "Week 1", "created_at": poll["created_at"],
        "question_count": len(QUESTIONS), "used": False}]


def test_the_host_sees_correct_answers(client, host_headers, poll):
    by_type = {q["type"]: q for q in poll["questions"]}
    assert by_type["mcq"]["correct"] == [1]
    assert by_type["msq"]["correct"] == [0, 2]
    assert by_type["slider"]["correct"] == 21


def test_omitted_correct_answers_come_back_empty(client, host_headers):
    p = create(client, host_headers, questions=[
        {"type": "mcq", "prompt": "Opinion?", "options": ["Yes", "No"]},
        {"type": "msq", "prompt": "Which?", "options": ["A", "B"]},
        {"type": "slider", "prompt": "Rate it", "min": 1, "max": 5},
    ]).json()
    assert [q["correct"] for q in p["questions"]] == [[], [], None]
    assert all("correct" not in q for q in create(client, host_headers, "Other", [
        {"type": "frq", "prompt": "Thoughts?"},
        {"type": "order", "prompt": "Rank", "options": ["A", "B"]}]).json()["questions"])


def test_prompts_and_options_are_stored_trimmed(client, host_headers):
    p = create(client, host_headers, questions=[
        {"type": "mcq", "prompt": "  Pick one  ", "options": [" A ", "B  "], "correct": [0]}]).json()
    assert p["questions"][0]["prompt"] == "Pick one"
    assert p["questions"][0]["options"] == ["A", "B"]


def test_a_fib_without_correct_comes_back_with_an_empty_list(client, host_headers):
    r = create(client, host_headers, questions=[{"type": "fib", "prompt": "The capital of France is ___."}])
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["questions"][0]["correct"] == []
    assert "options" not in p["questions"][0]


def test_fib_spellings_are_stored_trimmed(client, host_headers):
    r = create(client, host_headers, questions=[
        {"type": "fib", "prompt": "  A ___ is LIFO; a ___ is FIFO.  ",
         "correct": [["  stack "], ["queue", " line  "]]}])
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["questions"][0]["prompt"] == "A ___ is LIFO; a ___ is FIFO."
    assert p["questions"][0]["correct"] == [["stack"], ["queue", "line"]]


def test_get_an_unknown_poll_is_404(client, host_headers):
    assert_error(client.get("/polls/999", headers=host_headers), 404)


# ---- titles ----

def test_title_is_trimmed(client, host_headers):
    assert create(client, host_headers, "  Week 1  ").json()["title"] == "Week 1"


@pytest.mark.parametrize("title", ["", "   ", "x" * 121])
def test_bad_title_is_400(client, host_headers, title):
    assert_error(create(client, host_headers, title), 400, field="title")


def test_title_limits(client, host_headers):
    assert create(client, host_headers, "x").status_code == 201
    assert create(client, host_headers, "y" * 120).status_code == 201


def test_missing_title_is_400(client, host_headers):
    assert_error(client.post("/polls", json={"questions": QUESTIONS}, headers=host_headers), 400, field="title")


def test_title_taken_ignoring_case_is_409(client, host_headers, poll):
    assert_error(create(client, host_headers, "WEEK 1"), 409)


# ---- replace (PUT) ----

NEW_QUESTIONS = [
    {"type": "frq", "prompt": "First now"},
    {"type": "mcq", "prompt": "Second now", "options": ["A", "B", "C"], "correct": [2]},
]


def test_put_replaces_the_whole_poll(client, host_headers, poll):
    r = client.put(f"/polls/{poll['poll_id']}", json={"title": "Week 1b", "questions": NEW_QUESTIONS},
                   headers=host_headers)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["title"] == "Week 1b"
    assert strip_ids(p["questions"]) == [dict(q, position=i + 1) for i, q in enumerate(NEW_QUESTIONS)]
    assert client.get(f"/polls/{poll['poll_id']}", headers=host_headers).json() == p


def test_put_issues_new_question_ids(client, host_headers, poll):
    old = {q["question_id"] for q in poll["questions"]}
    p = client.put(f"/polls/{poll['poll_id']}", json={"title": "Week 1", "questions": QUESTIONS},
                   headers=host_headers).json()
    assert not old & {q["question_id"] for q in p["questions"]}


def test_put_reorders_by_array_order(client, host_headers, poll):
    p = client.put(f"/polls/{poll['poll_id']}", json={"title": "Week 1", "questions": QUESTIONS[::-1]},
                   headers=host_headers).json()
    assert [q["type"] for q in p["questions"]] == [q["type"] for q in QUESTIONS[::-1]]
    assert [q["position"] for q in p["questions"]] == [1, 2, 3, 4, 5]


def test_put_keeping_its_own_title_is_fine(client, host_headers, poll):
    r = client.put(f"/polls/{poll['poll_id']}", json={"title": "week 1", "questions": QUESTIONS},
                   headers=host_headers)
    assert r.status_code == 200


def test_put_with_a_title_taken_by_another_poll_is_409(client, host_headers, poll):
    create(client, host_headers, "Week 2")
    r = client.put(f"/polls/{poll['poll_id']}", json={"title": "Week 2", "questions": QUESTIONS},
                   headers=host_headers)
    assert_error(r, 409)


def test_put_with_a_bad_definition_is_400_and_changes_nothing(client, host_headers, poll):
    r = client.put(f"/polls/{poll['poll_id']}", json={"title": "Week 1", "questions": [{"type": "nope", "prompt": "?"}]},
                   headers=host_headers)
    assert_error(r, 400, field="questions[0].type")
    assert client.get(f"/polls/{poll['poll_id']}", headers=host_headers).json() == poll


def test_put_an_unknown_poll_is_404(client, host_headers):
    assert_error(client.put("/polls/999", json={"title": "X", "questions": QUESTIONS}, headers=host_headers), 404)


def test_put_a_used_poll_is_409(client, host_headers, poll):
    use(client, host_headers, poll["poll_id"])
    r = client.put(f"/polls/{poll['poll_id']}", json={"title": "Week 1", "questions": NEW_QUESTIONS},
                   headers=host_headers)
    assert_error(r, 409)
    assert strip_ids(client.get(f"/polls/{poll['poll_id']}", headers=host_headers).json()["questions"]) \
        == strip_ids(poll["questions"])


# ---- rename (PATCH) ----

def test_patch_renames(client, host_headers, poll):
    r = client.patch(f"/polls/{poll['poll_id']}", json={"title": "Renamed"}, headers=host_headers)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Renamed"
    assert r.json()["questions"] == poll["questions"]


def test_patch_works_on_a_used_poll(client, host_headers, poll):
    use(client, host_headers, poll["poll_id"])
    r = client.patch(f"/polls/{poll['poll_id']}", json={"title": "Renamed"}, headers=host_headers)
    assert r.status_code == 200
    assert r.json()["used"] is True


def test_patch_with_a_taken_title_is_409(client, host_headers, poll):
    create(client, host_headers, "Week 2")
    assert_error(client.patch(f"/polls/{poll['poll_id']}", json={"title": "week 2"}, headers=host_headers), 409)


def test_patch_with_a_bad_title_is_400(client, host_headers, poll):
    assert_error(client.patch(f"/polls/{poll['poll_id']}", json={"title": ""}, headers=host_headers), 400,
                 field="title")


def test_patch_an_unknown_poll_is_404(client, host_headers):
    assert_error(client.patch("/polls/999", json={"title": "X"}, headers=host_headers), 404)


# ---- delete ----

def test_delete_an_unused_poll(client, host_headers, poll):
    assert client.delete(f"/polls/{poll['poll_id']}", headers=host_headers).status_code == 204
    assert_error(client.get(f"/polls/{poll['poll_id']}", headers=host_headers), 404)
    assert client.get("/polls", headers=host_headers).json() == []


def test_delete_a_used_poll_is_409(client, host_headers, poll):
    use(client, host_headers, poll["poll_id"])
    assert_error(client.delete(f"/polls/{poll['poll_id']}", headers=host_headers), 409)
    assert client.get(f"/polls/{poll['poll_id']}", headers=host_headers).status_code == 200


def test_delete_an_unknown_poll_is_404(client, host_headers):
    assert_error(client.delete("/polls/999", headers=host_headers), 404)


# ---- used ----

def test_a_poll_is_used_once_a_session_ran_it(client, host_headers, poll):
    use(client, host_headers, poll["poll_id"])
    assert client.get(f"/polls/{poll['poll_id']}", headers=host_headers).json()["used"] is True
    assert client.get("/polls", headers=host_headers).json()[0]["used"] is True


# ---- duplicate ----

def test_duplicate_copies_the_questions_with_new_ids(client, host_headers, poll):
    r = client.post(f"/polls/{poll['poll_id']}/duplicate", json={}, headers=host_headers)
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["poll_id"] != poll["poll_id"]
    assert copy["title"] == "Week 1 (copy)"
    assert copy["used"] is False
    assert strip_ids(copy["questions"]) == strip_ids(poll["questions"])
    assert not {q["question_id"] for q in copy["questions"]} & {q["question_id"] for q in poll["questions"]}


def test_duplicate_without_a_body(client, host_headers, poll):
    r = client.post(f"/polls/{poll['poll_id']}/duplicate", headers=host_headers)
    assert r.status_code == 201
    assert r.json()["title"] == "Week 1 (copy)"


def test_duplicate_names_count_up(client, host_headers, poll):
    titles = [client.post(f"/polls/{poll['poll_id']}/duplicate", json={}, headers=host_headers).json()["title"]
              for _ in range(3)]
    assert titles == ["Week 1 (copy)", "Week 1 (copy 2)", "Week 1 (copy 3)"]


def test_duplicate_with_a_title(client, host_headers, poll):
    r = client.post(f"/polls/{poll['poll_id']}/duplicate", json={"title": "  Week 2 "}, headers=host_headers)
    assert r.status_code == 201
    assert r.json()["title"] == "Week 2"


def test_duplicate_with_a_taken_title_is_409(client, host_headers, poll):
    assert_error(client.post(f"/polls/{poll['poll_id']}/duplicate", json={"title": "week 1"}, headers=host_headers), 409)


def test_duplicate_with_a_bad_title_is_400(client, host_headers, poll):
    assert_error(client.post(f"/polls/{poll['poll_id']}/duplicate", json={"title": " "}, headers=host_headers), 400,
                 field="title")


def test_duplicate_an_unknown_poll_is_404(client, host_headers):
    assert_error(client.post("/polls/999/duplicate", json={}, headers=host_headers), 404)


def test_a_used_poll_can_be_duplicated_and_the_copy_edited(client, host_headers, poll):
    use(client, host_headers, poll["poll_id"])
    copy = client.post(f"/polls/{poll['poll_id']}/duplicate", json={}, headers=host_headers).json()
    assert copy["used"] is False
    r = client.put(f"/polls/{copy['poll_id']}", json={"title": copy["title"], "questions": NEW_QUESTIONS},
                   headers=host_headers)
    assert r.status_code == 200


# ---- fill in the blank, through the poll endpoints ----

FIB = {"type": "fib", "prompt": "A ___ is LIFO; a ___ is FIFO.", "correct": [["stack"], ["queue", "line"]]}


def test_put_replaces_an_mcq_with_a_fib(client, host_headers):
    p = create(client, host_headers, questions=[QUESTIONS[0]]).json()
    r = client.put(f"/polls/{p['poll_id']}", json={"title": "Week 1", "questions": [FIB]}, headers=host_headers)
    assert r.status_code == 200, r.text
    assert strip_ids(r.json()["questions"]) == [dict(FIB, position=1)]


@pytest.mark.parametrize("question, field", [
    ({"type": "fib", "prompt": "No blank here"}, "questions[0].prompt"),
    (dict(FIB, correct=[["stack"]]), "questions[0].correct"),  # 2 blanks, 1 list of spellings
])
def test_put_with_a_bad_fib_is_400_and_changes_nothing(client, host_headers, poll, question, field):
    r = client.put(f"/polls/{poll['poll_id']}", json={"title": "Week 1", "questions": [question]},
                   headers=host_headers)
    assert_error(r, 400, field=field)
    assert client.get(f"/polls/{poll['poll_id']}", headers=host_headers).json() == poll


def test_a_poll_with_every_type_runs_to_the_end(client, host_headers):
    questions = QUESTIONS + [FIB, {"type": "fib", "prompt": "The capital of France is ___."}]
    p = create(client, host_headers, questions=questions)
    assert p.status_code == 201, p.text
    s = client.post("/sessions", json={"poll_id": p.json()["poll_id"], "group_id": None}, headers=host_headers)
    assert s.status_code == 201, s.text
    for position in range(2, len(questions) + 1):
        r = client.post("/sessions/current/next", headers=host_headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"position": position, "total": len(questions)}
    assert_error(client.post("/sessions/current/next", headers=host_headers), 409)  # the last question
    assert client.post("/sessions/current/end", headers=host_headers).status_code == 200
