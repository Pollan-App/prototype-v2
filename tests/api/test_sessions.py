"""Session endpoints (spec: the *Sessions* table, rules 1 and 2, *Ending a session*)."""

import pytest

from tests.helpers import HOST_EMAIL, HOST_PASSWORD, assert_error, bearer, db_rows, login, start_session

TWO = [{"type": "frq", "prompt": "One?"}, {"type": "frq", "prompt": "Two?"}]
SESSION_FIELDS = {"session_id", "poll_id", "title", "group_id", "group_name", "status", "start_time",
                  "end_time", "present", "roster_size"}


@pytest.fixture
def poll_id(client, host_headers):
    r = client.post("/polls", json={"title": "Two questions", "questions": TWO}, headers=host_headers)
    assert r.status_code == 201, r.text
    return r.json()["poll_id"]


def post_session(client, headers, poll_id, group_id=None):
    return client.post("/sessions", json={"poll_id": poll_id, "group_id": group_id}, headers=headers)


# ---- who may call ----

@pytest.mark.parametrize("method, path", [
    ("POST", "/sessions"), ("GET", "/sessions"), ("POST", "/sessions/current/next"),
    ("POST", "/sessions/current/end")])
def test_host_endpoints_need_a_token(client, method, path):
    assert_error(client.request(method, path, json={"poll_id": 1, "group_id": None}), 401)


@pytest.mark.parametrize("method, path", [
    ("POST", "/sessions"), ("GET", "/sessions"), ("POST", "/sessions/current/next"),
    ("POST", "/sessions/current/end")])
def test_host_endpoints_refuse_participants(client, make_participant, method, path):
    headers = make_participant("pat@example.test")
    assert_error(client.request(method, path, json={"poll_id": 1, "group_id": None}, headers=headers), 403)


def test_current_needs_a_token(client):
    assert_error(client.get("/sessions/current"), 401)


# ---- start ----

def test_start_returns_the_session_and_opens_question_one(client, host_headers, poll_id, data_dir):
    r = post_session(client, host_headers, poll_id)
    assert r.status_code == 201, r.text
    s = r.json()
    assert set(s) == SESSION_FIELDS
    assert s["poll_id"] == poll_id and s["title"] == "Two questions"
    assert s["status"] == "running" and s["end_time"] is None
    assert s["group_id"] is None and s["group_name"] is None and s["roster_size"] is None
    opened = db_rows(data_dir, "SELECT q.position, sq.opened_at, sq.closed_at FROM session_questions sq "
                               "JOIN questions q USING (question_id) WHERE sq.session_id = ?", (s["session_id"],))
    assert [(o["position"], o["closed_at"]) for o in opened] == [(1, None)]
    assert opened[0]["opened_at"]


def test_start_with_a_group_copies_its_roster(client, host_headers, make_participant, poll_id, data_dir):
    make_participant("a@example.test")
    make_participant("b@example.test")
    g = client.post("/groups", json={"name": "G", "members": ["a@example.test", "b@example.test"]},
                    headers=host_headers).json()
    s = post_session(client, host_headers, poll_id, g["group_id"]).json()
    assert s["group_id"] == g["group_id"] and s["group_name"] == "G" and s["roster_size"] == 2
    roster = db_rows(data_dir, "SELECT email FROM session_members WHERE session_id = ?", (s["session_id"],))
    assert sorted(r["email"] for r in roster) == ["a@example.test", "b@example.test"]


def test_start_copies_the_participation_rule(make_client, host, data_dir):
    c = make_client(participation__mode="fraction", participation__min_fraction=0.75)
    headers = bearer(login(c, HOST_EMAIL, HOST_PASSWORD).json()["token"])
    s, _ = start_session(c, headers, TWO)
    row = db_rows(data_dir, "SELECT participation_mode, participation_min_fraction FROM sessions "
                            "WHERE session_id = ?", (s["session_id"],))[0]
    assert row == {"participation_mode": "fraction", "participation_min_fraction": 0.75}


def test_only_one_session_at_a_time(client, host_headers, poll_id):
    assert post_session(client, host_headers, poll_id).status_code == 201
    assert_error(post_session(client, host_headers, poll_id), 409)


def test_start_with_an_unknown_poll_is_404(client, host_headers):
    assert_error(post_session(client, host_headers, 999), 404)


def test_start_with_an_unknown_group_is_404(client, host_headers, poll_id):
    assert_error(post_session(client, host_headers, poll_id, 999), 404)


@pytest.mark.parametrize("body, field", [
    ({"group_id": None}, "poll_id"),
    ({"poll_id": "1", "group_id": None}, "poll_id"),
    ({"poll_id": 1, "group_id": "G"}, "group_id"),
])
def test_start_with_a_bad_body_is_400(client, host_headers, poll_id, body, field):
    assert_error(client.post("/sessions", json=body, headers=host_headers), 400, field=field)


def test_a_new_session_can_start_once_the_last_one_ended(client, host_headers, poll_id):
    post_session(client, host_headers, poll_id)
    client.post("/sessions/current/end", headers=host_headers)
    assert post_session(client, host_headers, poll_id).status_code == 201


# ---- list ----

def test_list_is_newest_first(client, host_headers, poll_id):
    first = post_session(client, host_headers, poll_id).json()
    client.post("/sessions/current/end", headers=host_headers)
    second = post_session(client, host_headers, poll_id).json()
    listed = client.get("/sessions", headers=host_headers).json()
    assert [s["session_id"] for s in listed] == [second["session_id"], first["session_id"]]
    assert all(set(s) == SESSION_FIELDS for s in listed)
    assert [s["status"] for s in listed] == ["running", "ended"]
    assert listed[1]["end_time"]


# ---- current ----

def test_current_with_no_session(client, make_participant):
    headers = make_participant("pat@example.test")
    r = client.get("/sessions/current", headers=headers)
    assert r.status_code == 200
    assert r.json() == {"session": None}


def test_current_for_a_participant_of_an_open_session(client, host_headers, make_participant, poll_id):
    headers = make_participant("pat@example.test")
    s = post_session(client, host_headers, poll_id).json()
    assert client.get("/sessions/current", headers=headers).json() == {"session": {
        "session_id": s["session_id"], "title": "Two questions", "group_name": None, "allowed": True}}


def test_current_tells_who_is_on_the_roster(client, host_headers, make_participant, poll_id):
    inside = make_participant("in@example.test")
    outside = make_participant("out@example.test")
    g = client.post("/groups", json={"name": "G", "members": ["in@example.test"]}, headers=host_headers).json()
    post_session(client, host_headers, poll_id, g["group_id"])
    assert client.get("/sessions/current", headers=inside).json()["session"]["allowed"] is True
    assert client.get("/sessions/current", headers=outside).json()["session"]["allowed"] is False
    assert client.get("/sessions/current", headers=outside).json()["session"]["group_name"] == "G"


def test_current_is_never_allowed_for_the_host(client, host_headers, poll_id):
    post_session(client, host_headers, poll_id)
    assert client.get("/sessions/current", headers=host_headers).json()["session"]["allowed"] is False


# ---- next ----

def test_next_opens_the_following_question(client, host_headers, poll_id, data_dir):
    s = post_session(client, host_headers, poll_id).json()
    r = client.post("/sessions/current/next", headers=host_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"position": 2, "total": 2}
    rows = db_rows(data_dir, "SELECT q.position, sq.closed_at FROM session_questions sq "
                             "JOIN questions q USING (question_id) WHERE sq.session_id = ? ORDER BY q.position",
                   (s["session_id"],))
    assert rows[0]["closed_at"] is not None and rows[1]["closed_at"] is None


def test_next_on_the_last_question_is_409(client, host_headers, poll_id):
    post_session(client, host_headers, poll_id)
    client.post("/sessions/current/next", headers=host_headers)
    body = assert_error(client.post("/sessions/current/next", headers=host_headers), 409)
    assert "last question" in body["error"].lower()


def test_next_with_no_session_is_404(client, host_headers):
    assert_error(client.post("/sessions/current/next", headers=host_headers), 404)


# ---- end ----

def test_end_ends_the_session(client, host_headers, poll_id, data_dir):
    s = post_session(client, host_headers, poll_id).json()
    r = client.post("/sessions/current/end", headers=host_headers)
    assert r.status_code == 200
    assert r.json() == {"session_id": s["session_id"]}
    row = db_rows(data_dir, "SELECT status, end_time FROM sessions WHERE session_id = ?", (s["session_id"],))[0]
    assert row["status"] == "ended" and row["end_time"]
    closed = db_rows(data_dir, "SELECT closed_at FROM session_questions WHERE session_id = ?", (s["session_id"],))
    assert all(c["closed_at"] for c in closed)
    assert client.get("/sessions/current", headers=host_headers).json() == {"session": None}


def test_end_deletes_every_live_key(client, host_headers, poll_id):
    post_session(client, host_headers, poll_id)
    assert client.redis.keys("pollan:live:*")
    client.post("/sessions/current/end", headers=host_headers)
    assert client.redis.keys("pollan:live:*") == []


def test_end_with_no_session_is_404(client, host_headers):
    assert_error(client.post("/sessions/current/end", headers=host_headers), 404)


def test_end_from_loopback_needs_no_token(make_client, host, data_dir):
    local = make_client(client_addr=("127.0.0.1", 50000))
    headers = bearer(login(local, HOST_EMAIL, HOST_PASSWORD).json()["token"])
    s, _ = start_session(local, headers, TWO)
    r = local.post("/sessions/current/end")
    assert r.status_code == 200
    assert r.json() == {"session_id": s["session_id"]}


def test_loopback_skips_the_token_only_for_end_and_stop(make_client, host):
    local = make_client(client_addr=("127.0.0.1", 50000))
    for method, path in [("GET", "/sessions"), ("POST", "/sessions/current/next"), ("GET", "/polls"),
                         ("GET", "/groups"), ("GET", "/auth/me")]:
        assert_error(local.request(method, path), 401)
