"""seed and simulate (spec: *Command line*)."""

import json
import threading
import time

import httpx2 as httpx
import pytest

from src.cli import main as cli_main
from tests.helpers import HOST_EMAIL, HOST_PASSWORD, bearer, db_rows, login, register, write_config

SEEDED = [f"p{i:02d}@example.test" for i in range(1, 31)]


def create_host(run_cli):
    code, _, err = run_cli("create-host", HOST_EMAIL, "--first", "Hana", "--last", "Host",
                           passwords=[HOST_PASSWORD, HOST_PASSWORD])
    assert code == 0, err


# ---- seed ----

def test_seed_loads_thirty_participants_who_can_sign_in(client, run_cli):
    code, _, err = run_cli("seed")
    assert code == 0, err
    for email in (SEEDED[0], SEEDED[14], SEEDED[29]):
        r = login(client, email, "pollan-demo")
        assert r.status_code == 200, email
        assert r.json()["account"]["role"] == "participant"


def test_seed_loads_two_groups_of_twenty_and_ten(client, run_cli, host_headers):
    run_cli("seed")
    groups = client.get("/groups", headers=host_headers).json()
    assert sorted(g["size"] for g in groups) == [10, 20]
    for g in groups:
        members = client.get(f"/groups/{g['group_id']}", headers=host_headers).json()["members"]
        assert {m["email"] for m in members} <= set(SEEDED)


def test_seed_loads_a_sample_poll_with_every_type(client, run_cli, host_headers):
    run_cli("seed")
    polls = client.get("/polls", headers=host_headers).json()
    assert len(polls) == 1
    poll = client.get(f"/polls/{polls[0]['poll_id']}", headers=host_headers).json()
    assert {q["type"] for q in poll["questions"]} == {"mcq", "msq", "frq", "slider", "order", "fib"}


def test_seed_twice_changes_nothing(client, run_cli, host_headers):
    run_cli("seed")
    before = (client.get("/participants", headers=host_headers).json(),
              client.get("/groups", headers=host_headers).json(),
              client.get("/polls", headers=host_headers).json())
    code, _, err = run_cli("seed")
    assert code == 0, err
    after = (client.get("/participants", headers=host_headers).json(),
             client.get("/groups", headers=host_headers).json(),
             client.get("/polls", headers=host_headers).json())
    assert after == before


def test_seed_skips_accounts_that_already_exist(client, run_cli):
    register(client, email=SEEDED[0], password="my-own-password", first_name="Real", last_name="Person")
    assert run_cli("seed")[0] == 0
    assert login(client, SEEDED[0], "my-own-password").status_code == 200
    assert login(client, SEEDED[0], "pollan-demo").status_code == 401
    assert login(client, SEEDED[1], "pollan-demo").status_code == 200


def test_seed_never_creates_a_host(client, run_cli, data_dir):
    run_cli("seed")
    assert db_rows(data_dir, "SELECT count(*) AS n FROM accounts WHERE role = 'host'") == [{"n": 0}]


# ---- simulate ----

def run_in_background(*argv):
    result = {}
    thread = threading.Thread(target=lambda: result.update(code=cli_main(list(argv))), daemon=True)
    thread.start()
    return thread, result


def test_simulate_without_a_server(data_dir, run_cli):
    write_config(data_dir / "config.toml")
    code, _, err = run_cli("simulate")
    assert code == 1
    assert "server is not running" in err


def test_simulate_refuses_when_no_session_is_running(live_server, run_cli):
    live_server()
    run_cli("seed")
    code, _, err = run_cli("simulate", "--participants", "2")
    assert code == 1
    assert err.strip()


@pytest.mark.parametrize("n", ["0", "31", "many"])
def test_simulate_with_a_bad_count_exits_2(live_server, run_cli, n):
    live_server()
    assert run_cli("simulate", "--participants", n)[0] == 2


def test_simulate_answers_as_seeded_participants_until_the_session_ends(live_server, run_cli, data_dir):
    server = live_server()
    create_host(run_cli)
    assert run_cli("seed")[0] == 0
    r = httpx.post(f"{server.url}/auth/login", json={"email": HOST_EMAIL, "password": HOST_PASSWORD})
    h = bearer(r.json()["token"])
    poll = httpx.post(f"{server.url}/polls", headers=h, json={"title": "Sim", "questions": [
        {"type": "mcq", "prompt": "Pick", "options": ["A", "B", "C"], "correct": [0]}]}).json()
    session = httpx.post(f"{server.url}/sessions", headers=h,
                         json={"poll_id": poll["poll_id"], "group_id": None}).json()
    qid = poll["questions"][0]["question_id"]

    thread, result = run_in_background("simulate", "--participants", "3")
    deadline = time.monotonic() + 15  # each answer comes within 0.5 to 5 seconds
    while server.redis.hlen(f"pollan:live:responses:{qid}") < 3 and time.monotonic() < deadline:
        time.sleep(0.1)
    assert server.redis.hlen(f"pollan:live:responses:{qid}") == 3
    assert set(server.redis.hkeys(f"pollan:live:responses:{qid}")) == set(SEEDED[:3])

    assert httpx.post(f"{server.url}/sessions/current/end", headers=h).status_code == 200
    thread.join(15)
    assert not thread.is_alive(), "simulate did not exit when the session ended"
    assert result["code"] == 0
    summary = httpx.get(f"{server.url}/sessions/{session['session_id']}/summary", headers=h).json()
    assert summary["questions"][0]["responded"] == 3
    assert sum(summary["questions"][0]["tally"]["counts"]) == 3  # every answer was a valid submission


def test_simulate_answers_a_fib_with_a_word_or_two_per_blank(live_server, run_cli):
    """Simulated texts are valid fib submissions: one string per blank, at least one filled in."""
    server = live_server()
    create_host(run_cli)
    assert run_cli("seed")[0] == 0
    r = httpx.post(f"{server.url}/auth/login", json={"email": HOST_EMAIL, "password": HOST_PASSWORD})
    h = bearer(r.json()["token"])
    r = httpx.post(f"{server.url}/polls", headers=h, json={"title": "Sim blanks", "questions": [
        {"type": "fib", "prompt": "A ___ is LIFO; a ___ is FIFO.", "correct": [["stack"], ["queue"]]}]})
    assert r.status_code == 201, r.text
    poll = r.json()
    session = httpx.post(f"{server.url}/sessions", headers=h,
                         json={"poll_id": poll["poll_id"], "group_id": None}).json()
    qid = poll["questions"][0]["question_id"]

    thread, result = run_in_background("simulate", "--participants", "3")
    deadline = time.monotonic() + 15
    while server.redis.hlen(f"pollan:live:responses:{qid}") < 3 and time.monotonic() < deadline:
        time.sleep(0.1)
    stored = [json.loads(v)["submission"] for v in server.redis.hvals(f"pollan:live:responses:{qid}")]
    assert len(stored) == 3
    for submission in stored:
        assert isinstance(submission, list) and len(submission) == 2
        assert all(isinstance(text, str) and len(text) <= 128 for text in submission)
        assert any(text.strip() for text in submission)
        assert all(1 <= len(text.split()) <= 2 for text in submission)  # a random word or two in each blank

    assert httpx.post(f"{server.url}/sessions/current/end", headers=h).status_code == 200
    thread.join(15)
    assert not thread.is_alive(), "simulate did not exit when the session ended"
    assert result["code"] == 0
    summary = httpx.get(f"{server.url}/sessions/{session['session_id']}/summary", headers=h).json()
    assert summary["questions"][0]["responded"] == 3
