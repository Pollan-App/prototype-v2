"""POST /server/stop (spec: *Server*, *Loopback*, the stop seam under *Tests*)."""

import fakeredis
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import load_config
from tests.helpers import (HOST_EMAIL, HOST_PASSWORD, answer, assert_error, bearer, db_rows, join, login, receive,
                           register, start_session, write_config)


def record_stops(c):
    calls = []
    c.app.state.request_stop = lambda: calls.append(1)
    return calls


def test_the_host_can_stop_the_server(client, host_headers):
    calls = record_stops(client)
    r = client.post("/server/stop", headers=host_headers)
    assert r.status_code == 202
    assert r.json() == {"stopping": True}
    assert calls == [1]


def test_stop_needs_a_token(client):
    calls = record_stops(client)
    assert_error(client.post("/server/stop"), 401)
    assert calls == []


def test_a_participant_cannot_stop_the_server(client, make_participant):
    calls = record_stops(client)
    assert_error(client.post("/server/stop", headers=make_participant("pat@example.test")), 403)
    assert calls == []


def test_loopback_can_stop_the_server_without_a_token(make_client):
    local = make_client(client_addr=("127.0.0.1", 50000))
    calls = record_stops(local)
    assert local.post("/server/stop").status_code == 202
    assert calls == [1]


def test_stopping_never_ends_a_running_session(client, host_headers, data_dir):
    record_stops(client)
    session, _ = start_session(client, host_headers, [{"type": "frq", "prompt": "Hi?"}])
    client.post("/server/stop", headers=host_headers)
    row = db_rows(data_dir, "SELECT status FROM sessions WHERE session_id = ?", (session["session_id"],))[0]
    assert row["status"] == "running"


def test_shutdown_runs_the_final_flush(host, data_dir):
    """Stopping leaves the session running, and the shutdown that follows flushes what Redis holds."""
    config = load_config(write_config(data_dir / "config.toml", flush_interval_seconds=10))
    app = create_app(config, data_dir, fakeredis.FakeAsyncRedis())
    app.state.request_stop = lambda: None
    with TestClient(app) as c:
        h = bearer(login(c, HOST_EMAIL, HOST_PASSWORD).json()["token"])
        pat = bearer(register(c, email="pat@example.test").json()["token"])
        session, poll = start_session(c, h, [{"type": "frq", "prompt": "Hi?"}])
        with join(c, pat) as ws:
            receive(ws, "question")
            answer(ws, poll["questions"][0]["question_id"], "hello")
        assert c.post("/server/stop", headers=h).status_code == 202
    # leaving the block shut the app down
    rows = db_rows(data_dir, "SELECT submission FROM responses WHERE session_id = ?", (session["session_id"],))
    assert rows == [{"submission": '"hello"'}]
    assert db_rows(data_dir, "SELECT status FROM sessions WHERE session_id = ?",
                   (session["session_id"],))[0]["status"] == "running"
