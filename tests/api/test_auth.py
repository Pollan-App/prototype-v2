"""Accounts and sign-in (spec: *Accounts and login*, and the *Auth endpoints* table)."""

import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from tests.helpers import HOST_EMAIL, HOST_PASSWORD, assert_error, bearer, contains_key, login, register

ISO_MS = "%Y-%m-%dT%H:%M:%S.%fZ"


def parse_ts(s):
    assert s.endswith("Z") and len(s.split(".")[-1]) == 4, s  # milliseconds, then Z
    return datetime.strptime(s, ISO_MS).replace(tzinfo=timezone.utc)


def assert_signed_in_body(body, email, first_name, last_name, role):
    assert set(body) == {"token", "expires_at", "account"}
    assert isinstance(body["token"], str) and len(body["token"]) >= 20
    parse_ts(body["expires_at"])
    assert body["account"] == {"email": email, "first_name": first_name, "last_name": last_name, "role": role}


# ---- register ----

def test_register_creates_a_participant_and_signs_them_in(client):
    r = register(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert_signed_in_body(body, "ann@example.test", "Ann", "Lee", "participant")
    me = client.get("/auth/me", headers=bearer(body["token"]))
    assert me.status_code == 200
    assert me.json() == {"email": "ann@example.test", "first_name": "Ann", "last_name": "Lee", "role": "participant"}


def test_register_normalizes_the_email_and_trims_names(client):
    r = register(client, email="  Ann.Lee@Example.TEST ", first_name="  Ann ", last_name=" Lee  ")
    assert r.status_code == 201, r.text
    assert r.json()["account"] == {"email": "ann.lee@example.test", "first_name": "Ann",
                                   "last_name": "Lee", "role": "participant"}


def test_register_never_creates_a_host(client):
    r = client.post("/auth/register", json={"email": "sneaky@example.test", "password": "password1",
                                            "first_name": "S", "last_name": "N", "role": "host"})
    if r.status_code == 201:
        assert r.json()["account"]["role"] == "participant"
    else:
        assert_error(r, 400)


def test_register_twice_is_409_ignoring_case(client):
    assert register(client).status_code == 201
    assert_error(register(client, email="ANN@example.test"), 409)


def test_register_with_the_hosts_email_is_409(host, client):
    assert_error(register(client, email=HOST_EMAIL), 409)


@pytest.mark.parametrize("email", ["ann", "ann@", "@example.test", "ann@@example.test", "a@b@example.test", ""])
def test_register_refuses_a_bad_email(client, email):
    assert_error(register(client, email=email), 400, field="email")


@pytest.mark.parametrize("missing", ["email", "password", "first_name", "last_name"])
def test_register_refuses_a_missing_field(client, missing):
    body = {"email": "ann@example.test", "password": "password1", "first_name": "Ann", "last_name": "Lee"}
    del body[missing]
    assert_error(client.post("/auth/register", json=body), 400, field=missing)


def test_register_refuses_a_field_of_the_wrong_type(client):
    r = client.post("/auth/register", json={"email": "ann@example.test", "password": 12345678,
                                            "first_name": "Ann", "last_name": "Lee"})
    assert_error(r, 400, field="password")


def test_password_length_follows_the_configuration(client):
    assert_error(register(client, email="a@example.test", password="x" * 7), 400, field="password")
    assert register(client, email="b@example.test", password="x" * 8).status_code == 201
    assert register(client, email="c@example.test", password="x" * 128).status_code == 201
    assert_error(register(client, email="d@example.test", password="x" * 129), 400, field="password")


def test_min_password_length_is_configurable(make_client):
    c = make_client(min_password_length=12)
    assert_error(register(c, email="a@example.test", password="x" * 11), 400, field="password")
    assert register(c, email="b@example.test", password="x" * 12).status_code == 201


@pytest.mark.parametrize("field", ["first_name", "last_name"])
def test_name_length_limits(client, field):
    assert_error(register(client, email="a@example.test", **{field: ""}), 400, field=field)
    assert_error(register(client, email="b@example.test", **{field: "   "}), 400, field=field)
    assert_error(register(client, email="c@example.test", **{field: "x" * 65}), 400, field=field)
    assert register(client, email="d@example.test", **{field: "x" * 64}).status_code == 201
    assert register(client, email="e@example.test", **{field: "x"}).status_code == 201


def test_names_need_not_be_unique(client):
    assert register(client, email="a@example.test").status_code == 201
    assert register(client, email="b@example.test").status_code == 201


def test_registration_domain_must_match_exactly(make_client):
    c = make_client(registration_email_domain="school.edu")
    assert register(c, email="a@school.edu").status_code == 201
    assert register(c, email="b@SCHOOL.EDU").status_code == 201
    assert_error(register(c, email="c@sub.school.edu"), 400, field="email")
    assert_error(register(c, email="d@school.edu.evil"), 400, field="email")
    assert_error(register(c, email="e@gmail.com"), 400, field="email")


def test_no_endpoint_returns_a_password_or_hash(client):
    bodies = [register(client).json(), login(client, "ann@example.test", "password1").json()]
    bodies.append(client.get("/auth/me", headers=bearer(bodies[1]["token"])).json())
    for b in bodies:
        assert not contains_key(b, "password")
        assert not contains_key(b, "hash")


# ---- login ----

def test_login_returns_a_token_and_the_account(client):
    register(client)
    r = login(client, "ann@example.test", "password1")
    assert r.status_code == 200, r.text
    assert_signed_in_body(r.json(), "ann@example.test", "Ann", "Lee", "participant")


def test_login_normalizes_the_email(client):
    register(client)
    assert login(client, "  ANN@Example.test ", "password1").status_code == 200


def test_login_works_for_the_host(host, client):
    r = login(client, HOST_EMAIL, HOST_PASSWORD)
    assert r.status_code == 200, r.text
    assert r.json()["account"]["role"] == "host"


def test_wrong_password_and_unknown_email_look_the_same(client):
    register(client)
    wrong = login(client, "ann@example.test", "not-the-password")
    unknown = login(client, "nobody@example.test", "password1")
    assert_error(wrong, 401)
    assert_error(unknown, 401)
    assert wrong.json() == unknown.json()
    assert "wrong email or password" in wrong.json()["error"].lower()


@pytest.mark.parametrize("missing", ["email", "password"])
def test_login_refuses_a_missing_field(client, missing):
    body = {"email": "ann@example.test", "password": "password1"}
    del body[missing]
    assert_error(client.post("/auth/login", json=body), 400, field=missing)


def test_token_expires_after_token_ttl_hours(make_client):
    c = make_client(token_ttl_hours=3)
    before = datetime.now(timezone.utc)
    expires = parse_ts(register(c).json()["expires_at"])
    assert timedelta(hours=3) - timedelta(minutes=1) <= expires - before <= timedelta(hours=3) + timedelta(minutes=1)


def test_several_devices_can_be_signed_in_at_once(client):
    register(client)
    t1 = login(client, "ann@example.test", "password1").json()["token"]
    t2 = login(client, "ann@example.test", "password1").json()["token"]
    assert t1 != t2
    assert client.get("/auth/me", headers=bearer(t1)).status_code == 200
    assert client.get("/auth/me", headers=bearer(t2)).status_code == 200


def test_only_the_tokens_hash_is_stored(client, data_dir):
    token = register(client).json()["token"]
    db = sqlite3.connect(data_dir / "pollan.db")
    rows = db.execute("SELECT token_hash FROM tokens").fetchall()
    db.close()
    assert (hashlib.sha256(token.encode()).hexdigest(),) in rows
    assert all(token not in r[0] for r in rows)


# ---- logout ----

def test_logout_ends_just_that_token(client):
    register(client)
    t1 = login(client, "ann@example.test", "password1").json()["token"]
    t2 = login(client, "ann@example.test", "password1").json()["token"]
    r = client.post("/auth/logout", headers=bearer(t1))
    assert r.status_code == 204
    assert_error(client.get("/auth/me", headers=bearer(t1)), 401)
    assert client.get("/auth/me", headers=bearer(t2)).status_code == 200


def test_logout_never_fails(client):
    assert client.post("/auth/logout").status_code == 204
    assert client.post("/auth/logout", headers=bearer("not-a-token")).status_code == 204
    token = register(client).json()["token"]
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 204
    assert client.post("/auth/logout", headers=bearer(token)).status_code == 204


# ---- me ----

def test_me_without_a_token_is_401(client):
    assert_error(client.get("/auth/me"), 401)


@pytest.mark.parametrize("header", ["Bearer not-a-token", "Bearer ", "Basic abc", "not-a-token"])
def test_me_with_a_bad_token_is_401(client, header):
    assert_error(client.get("/auth/me", headers={"Authorization": header}), 401)


def expire(data_dir, token):
    db = sqlite3.connect(data_dir / "pollan.db")
    db.execute("UPDATE tokens SET expires_at = '2000-01-01T00:00:00.000Z' WHERE token_hash = ?",
               (hashlib.sha256(token.encode()).hexdigest(),))
    db.commit()
    db.close()


def count_tokens(data_dir):
    db = sqlite3.connect(data_dir / "pollan.db")
    n = db.execute("SELECT count(*) FROM tokens").fetchone()[0]
    db.close()
    return n


def test_an_expired_token_is_401_and_deleted_when_presented(client, data_dir):
    token = register(client).json()["token"]
    expire(data_dir, token)
    assert_error(client.get("/auth/me", headers=bearer(token)), 401)
    assert count_tokens(data_dir) == 0


def test_startup_deletes_expired_tokens(make_client, data_dir):
    c = make_client()
    expired = register(c, email="a@example.test").json()["token"]
    register(c, email="b@example.test")
    expire(data_dir, expired)
    make_client()  # a second start on the same database
    assert count_tokens(data_dir) == 1
