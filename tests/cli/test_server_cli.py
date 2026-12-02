"""start, end-session, end-server, and reset next to a running server (spec: *Command line*, ADR 0002)."""

import json
import socket
import sqlite3

import httpx2 as httpx
from websockets.sync.client import connect as ws_connect

from tests.helpers import HOST_EMAIL, HOST_PASSWORD, db_rows, free_port, write_config


def create_host(run_cli):
    code, _, err = run_cli("create-host", HOST_EMAIL, "--first", "Hana", "--last", "Host",
                           passwords=[HOST_PASSWORD, HOST_PASSWORD])
    assert code == 0, err


def host_headers(server):
    r = httpx.post(f"{server.url}/auth/login", json={"email": HOST_EMAIL, "password": HOST_PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def start_session(server, headers, questions=({"type": "frq", "prompt": "Hi?"},)):
    poll = httpx.post(f"{server.url}/polls", json={"title": "CLI poll", "questions": list(questions)}, headers=headers)
    assert poll.status_code == 201, poll.text
    s = httpx.post(f"{server.url}/sessions", json={"poll_id": poll.json()["poll_id"], "group_id": None},
                   headers=headers)
    assert s.status_code == 201, s.text
    return s.json(), poll.json()


# ---- start refuses before launching anything ----

def test_start_refuses_an_invalid_configuration(data_dir, run_cli):
    write_config(data_dir / "config.toml", fingerprint_policy="warn")
    code, _, err = run_cli("start")
    assert code == 1
    assert "fingerprint_policy" in err
    assert len(err.strip().splitlines()) == 1


def test_start_refuses_a_different_schema_version(client, data_dir, run_cli):
    db = sqlite3.connect(data_dir / "pollan.db")
    db.execute("PRAGMA user_version = 99")
    db.commit()
    db.close()
    write_config(data_dir / "config.toml")
    code, _, err = run_cli("start")
    assert code == 1
    assert "reset" in err


def test_start_redis_refuses_when_the_redis_port_is_taken(data_dir, run_cli):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        write_config(data_dir / "config.toml", redis_port=port)
        code, _, err = run_cli("start", "--start-redis")
    assert code == 1
    assert str(port) in err or "redis_port" in err


def test_start_refuses_when_no_redis_answers(data_dir, run_cli):
    port = free_port()
    write_config(data_dir / "config.toml", redis_port=port)
    code, _, err = run_cli("start")
    assert code == 1
    assert str(port) in err or "redis_port" in err
    assert "--start-redis" in err


def test_start_refuses_when_something_else_holds_the_redis_port(data_dir, run_cli):
    with socket.socket() as taken:  # listens, but never answers PING
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        write_config(data_dir / "config.toml", redis_port=port)
        code, _, err = run_cli("start")
    assert code == 1
    assert str(port) in err or "redis_port" in err


# ---- talking to a server that is not there ----

def test_end_session_without_a_server(data_dir, run_cli):
    write_config(data_dir / "config.toml")
    code, _, err = run_cli("end-session")
    assert code == 1
    assert "server is not running" in err


def test_end_server_without_a_server(data_dir, run_cli):
    write_config(data_dir / "config.toml")
    code, _, err = run_cli("end-server")
    assert code == 1
    assert "server is not running" in err


# ---- end-session ----

def test_end_session_ends_the_running_session(live_server, run_cli, data_dir):
    server = live_server()
    create_host(run_cli)
    h = host_headers(server)
    session, _ = start_session(server, h)
    code, _, err = run_cli("end-session")
    assert code == 0, err
    assert httpx.get(f"{server.url}/sessions/current", headers=h).json() == {"session": None}
    assert db_rows(data_dir, "SELECT status FROM sessions WHERE session_id = ?",
                   (session["session_id"],))[0]["status"] == "ended"
    assert httpx.get(f"{server.url}/info").status_code == 200  # the server stays up


def test_end_session_with_no_session_succeeds(live_server, run_cli):
    live_server()
    code, out, _ = run_cli("end-session")
    assert code == 0
    assert "no session running" in out


def test_end_session_twice_is_safe(live_server, run_cli):
    server = live_server()
    create_host(run_cli)
    start_session(server, host_headers(server))
    assert run_cli("end-session")[0] == 0
    assert run_cli("end-session")[0] == 0


# ---- end-server ----

def test_end_server_stops_the_server(live_server, run_cli):
    server = live_server()
    code, _, err = run_cli("end-server")
    assert code == 0, err
    assert server.stopped(timeout=10)


def test_end_server_leaves_a_running_session_running_and_flushed(live_server, run_cli, data_dir):
    server = live_server(flush_interval_seconds=10)
    create_host(run_cli)
    h = host_headers(server)
    r = httpx.post(f"{server.url}/auth/register", json={"email": "pat@example.test", "password": "password1",
                                                         "first_name": "Pat", "last_name": "Doe"})
    pat_token = r.json()["token"]
    session, poll = start_session(server, h)
    with ws_connect(f"ws://127.0.0.1:{server.port}/ws/session/current") as ws:
        ws.send(json.dumps({"type": "auth", "token": pat_token, "fingerprint": "device-1"}))
        assert json.loads(ws.recv(timeout=5))["type"] == "question"
        ws.send(json.dumps({"type": "answer", "question_id": poll["questions"][0]["question_id"],
                            "submission": "hello", "fingerprint": "device-1"}))
        assert json.loads(ws.recv(timeout=5))["type"] == "answer_ack"
    assert run_cli("end-server")[0] == 0
    assert server.stopped(timeout=10)
    assert db_rows(data_dir, "SELECT status FROM sessions WHERE session_id = ?",
                   (session["session_id"],))[0]["status"] == "running"
    assert db_rows(data_dir, "SELECT submission FROM responses WHERE session_id = ?",
                   (session["session_id"],)) == [{"submission": '"hello"'}]


# ---- reset next to a server ----

def test_reset_refuses_while_the_server_is_running(live_server, run_cli, data_dir):
    live_server()
    create_host(run_cli)
    code, _, err = run_cli("reset", "--yes")
    assert code == 1
    assert err.strip()
    assert db_rows(data_dir, "SELECT count(*) AS n FROM accounts") == [{"n": 1}]


def test_reset_empties_the_redis_folder(client, data_dir, run_cli):
    redis_dir = data_dir / "redis"
    redis_dir.mkdir()
    (redis_dir / "appendonly.aof").write_text("*1\r\n$4\r\nPING\r\n", encoding="utf-8")
    write_config(data_dir / "config.toml")  # free ports: no server answers there
    assert run_cli("reset", "--yes")[0] == 0
    assert not redis_dir.exists() or list(redis_dir.iterdir()) == []
