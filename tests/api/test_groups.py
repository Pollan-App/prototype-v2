"""Groups and participants (spec: the *Groups and participants* table, rule 4, *Deletion*)."""

import pytest

from tests.helpers import HOST_EMAIL, assert_error


@pytest.fixture
def people(make_participant):
    """Three participants, registered out of name order."""
    make_participant("cara@example.test", "Cara", "Zhou")
    make_participant("ben@example.test", "Ben", "adams")
    make_participant("abe@example.test", "Abe", "Adams")
    return ["cara@example.test", "ben@example.test", "abe@example.test"]


def create(client, headers, name="CS101", members=None):
    body = {"name": name}
    if members is not None:
        body["members"] = members
    return client.post("/groups", json=body, headers=headers)


def start_and_end_session_with(client, headers, group_id):
    """Uses the group in a session (spec: *Polls*, *Sessions*), which makes it `used`."""
    poll = client.post("/polls", json={"title": "Check-in", "questions": [{"type": "frq", "prompt": "Hi?"}]},
                       headers=headers)
    assert poll.status_code == 201, poll.text
    s = client.post("/sessions", json={"poll_id": poll.json()["poll_id"], "group_id": group_id}, headers=headers)
    assert s.status_code == 201, s.text
    assert client.post("/sessions/current/end", headers=headers).status_code == 200


# ---- who may call ----

ENDPOINTS = [
    ("GET", "/groups", None),
    ("POST", "/groups", {"name": "X"}),
    ("GET", "/groups/1", None),
    ("PATCH", "/groups/1", {"name": "Y"}),
    ("PUT", "/groups/1/members", {"members": []}),
    ("DELETE", "/groups/1", None),
    ("GET", "/participants", None),
]


@pytest.mark.parametrize("method, path, body", ENDPOINTS)
def test_without_a_token_is_401(client, method, path, body):
    assert_error(client.request(method, path, json=body), 401)


@pytest.mark.parametrize("method, path, body", ENDPOINTS)
def test_a_participant_is_403(client, make_participant, method, path, body):
    headers = make_participant("pat@example.test")
    assert_error(client.request(method, path, json=body, headers=headers), 403)


# ---- create and read ----

def test_no_groups_at_first(client, host_headers):
    r = client.get("/groups", headers=host_headers)
    assert r.status_code == 200
    assert r.json() == []


def test_create_returns_the_group(client, host_headers):
    r = create(client, host_headers)
    assert r.status_code == 201, r.text
    g = r.json()
    assert set(g) == {"group_id", "name", "used", "members"}
    assert g["name"] == "CS101" and g["used"] is False and g["members"] == []
    assert client.get(f"/groups/{g['group_id']}", headers=host_headers).json() == g


def test_create_with_members_lists_them_by_last_then_first_name(client, host_headers, people):
    g = create(client, host_headers, members=people).json()
    assert g["members"] == [
        {"email": "abe@example.test", "first_name": "Abe", "last_name": "Adams"},
        {"email": "ben@example.test", "first_name": "Ben", "last_name": "adams"},
        {"email": "cara@example.test", "first_name": "Cara", "last_name": "Zhou"},
    ]


def test_list_shows_size_and_used(client, host_headers, people):
    a = create(client, host_headers, "A", members=people[:2]).json()
    b = create(client, host_headers, "B").json()
    listed = {g["group_id"]: g for g in client.get("/groups", headers=host_headers).json()}
    assert listed[a["group_id"]] == {"group_id": a["group_id"], "name": "A", "size": 2, "used": False}
    assert listed[b["group_id"]] == {"group_id": b["group_id"], "name": "B", "size": 0, "used": False}


def test_get_an_unknown_group_is_404(client, host_headers):
    assert_error(client.get("/groups/999", headers=host_headers), 404)


# ---- names ----

def test_name_is_trimmed(client, host_headers):
    assert create(client, host_headers, "  CS101  ").json()["name"] == "CS101"


@pytest.mark.parametrize("name", ["", "   ", "x" * 65])
def test_bad_name_is_400(client, host_headers, name):
    assert_error(create(client, host_headers, name), 400, field="name")


def test_name_limits(client, host_headers):
    assert create(client, host_headers, "x").status_code == 201
    assert create(client, host_headers, "y" * 64).status_code == 201


def test_missing_name_is_400(client, host_headers):
    assert_error(client.post("/groups", json={}, headers=host_headers), 400, field="name")


def test_name_taken_ignoring_case_is_409(client, host_headers):
    create(client, host_headers, "CS101")
    assert_error(create(client, host_headers, "cs101"), 409)


def test_rename(client, host_headers):
    g = create(client, host_headers).json()
    r = client.patch(f"/groups/{g['group_id']}", json={"name": "CS102"}, headers=host_headers)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "CS102"
    assert client.get(f"/groups/{g['group_id']}", headers=host_headers).json()["name"] == "CS102"


def test_rename_to_a_name_taken_by_another_group_is_409(client, host_headers):
    create(client, host_headers, "CS101")
    g = create(client, host_headers, "CS102").json()
    assert_error(client.patch(f"/groups/{g['group_id']}", json={"name": "CS101"}, headers=host_headers), 409)


def test_rename_changing_only_the_case_of_its_own_name(client, host_headers):
    g = create(client, host_headers, "cs101").json()
    r = client.patch(f"/groups/{g['group_id']}", json={"name": "CS101"}, headers=host_headers)
    assert r.status_code == 200
    assert r.json()["name"] == "CS101"


def test_rename_with_a_bad_name_is_400(client, host_headers):
    g = create(client, host_headers).json()
    assert_error(client.patch(f"/groups/{g['group_id']}", json={"name": " "}, headers=host_headers), 400, field="name")


def test_rename_an_unknown_group_is_404(client, host_headers):
    assert_error(client.patch("/groups/999", json={"name": "X"}, headers=host_headers), 404)


# ---- members ----

def test_put_members_replaces_the_whole_set(client, host_headers, people):
    g = create(client, host_headers, members=people[:2]).json()
    r = client.put(f"/groups/{g['group_id']}/members", json={"members": [people[2]]}, headers=host_headers)
    assert r.status_code == 200, r.text
    assert [m["email"] for m in r.json()["members"]] == [people[2]]


def test_put_an_empty_member_list(client, host_headers, people):
    g = create(client, host_headers, members=people).json()
    r = client.put(f"/groups/{g['group_id']}/members", json={"members": []}, headers=host_headers)
    assert r.status_code == 200
    assert r.json()["members"] == []


def test_member_emails_are_normalized_and_duplicates_merged(client, host_headers, people):
    g = create(client, host_headers, members=["  ABE@example.test ", "abe@example.test", "Abe@Example.Test"]).json()
    assert [m["email"] for m in g["members"]] == ["abe@example.test"]


def test_an_unknown_email_refuses_the_whole_request_and_names_it(client, host_headers, people):
    r = create(client, host_headers, members=[people[0], "ghost@example.test"])
    body = assert_error(r, 400, field="members")
    assert "ghost@example.test" in body["error"]
    assert client.get("/groups", headers=host_headers).json() == []


def test_the_host_cannot_be_a_member(client, host_headers, people):
    body = assert_error(create(client, host_headers, members=[HOST_EMAIL]), 400, field="members")
    assert HOST_EMAIL in body["error"]


def test_a_refused_put_changes_nothing(client, host_headers, people):
    g = create(client, host_headers, members=people[:1]).json()
    r = client.put(f"/groups/{g['group_id']}/members", json={"members": [people[1], "ghost@example.test"]},
                   headers=host_headers)
    assert_error(r, 400, field="members")
    assert [m["email"] for m in client.get(f"/groups/{g['group_id']}", headers=host_headers).json()["members"]] \
        == people[:1]


def test_members_must_be_a_list_of_strings(client, host_headers):
    assert_error(create(client, host_headers, members="abe@example.test"), 400, field="members")


def test_put_members_of_an_unknown_group_is_404(client, host_headers):
    assert_error(client.put("/groups/999/members", json={"members": []}, headers=host_headers), 404)


def test_a_participant_may_be_in_several_groups(client, host_headers, people):
    create(client, host_headers, "A", members=[people[0]])
    create(client, host_headers, "B", members=[people[0]])
    sizes = {g["name"]: g["size"] for g in client.get("/groups", headers=host_headers).json()}
    assert sizes == {"A": 1, "B": 1}


# ---- delete ----

def test_delete_an_unused_group(client, host_headers, people):
    g = create(client, host_headers, members=people).json()
    assert client.delete(f"/groups/{g['group_id']}", headers=host_headers).status_code == 204
    assert_error(client.get(f"/groups/{g['group_id']}", headers=host_headers), 404)
    # the participants themselves are never deleted
    assert len(client.get("/participants", headers=host_headers).json()) == 3


def test_delete_an_unknown_group_is_404(client, host_headers):
    assert_error(client.delete("/groups/999", headers=host_headers), 404)


def test_a_group_used_by_a_session_is_used_and_cannot_be_deleted(client, host_headers, people):
    g = create(client, host_headers, members=people).json()
    start_and_end_session_with(client, host_headers, g["group_id"])
    assert client.get(f"/groups/{g['group_id']}", headers=host_headers).json()["used"] is True
    assert_error(client.delete(f"/groups/{g['group_id']}", headers=host_headers), 409)


def test_a_used_group_can_still_be_renamed_and_edited(client, host_headers, people):
    g = create(client, host_headers, members=people).json()
    start_and_end_session_with(client, host_headers, g["group_id"])
    assert client.patch(f"/groups/{g['group_id']}", json={"name": "Renamed"}, headers=host_headers).status_code == 200
    r = client.put(f"/groups/{g['group_id']}/members", json={"members": people[:1]}, headers=host_headers)
    assert r.status_code == 200


# ---- participants ----

def test_participants_lists_participant_accounts_only_by_last_then_first_name(client, host_headers, people):
    r = client.get("/participants", headers=host_headers)
    assert r.status_code == 200
    assert r.json() == [
        {"email": "abe@example.test", "first_name": "Abe", "last_name": "Adams", "group_ids": []},
        {"email": "ben@example.test", "first_name": "Ben", "last_name": "adams", "group_ids": []},
        {"email": "cara@example.test", "first_name": "Cara", "last_name": "Zhou", "group_ids": []},
    ]


def test_participants_shows_group_ids(client, host_headers, people):
    a = create(client, host_headers, "A", members=[people[0]]).json()["group_id"]
    b = create(client, host_headers, "B", members=[people[0], people[1]]).json()["group_id"]
    by_email = {p["email"]: p for p in client.get("/participants", headers=host_headers).json()}
    assert sorted(by_email["cara@example.test"]["group_ids"]) == sorted([a, b])
    assert by_email["ben@example.test"]["group_ids"] == [b]
    assert by_email["abe@example.test"]["group_ids"] == []
