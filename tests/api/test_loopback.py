"""Loopback behind nginx (spec: *Deployment assumptions*, *API: Loopback*).

nginx on the same machine connects from 127.0.0.1 and names the real client in X-Forwarded-For.
Only 127.0.0.1 is trusted to forward, and loopback means the client address after that step."""

import pytest

from tests.helpers import HOST_EMAIL, HOST_PASSWORD, assert_error, bearer, db_rows, login, start_session

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.57", 50000)
ONE = [{"type": "frq", "prompt": "One?"}]


@pytest.fixture
def running(make_client, host, data_dir):
    """start_running(client_addr) -> (client, session_id), with a session running and stops recorded."""

    def start(client_addr):
        c = make_client(client_addr=client_addr)
        headers = bearer(login(c, HOST_EMAIL, HOST_PASSWORD).json()["token"])
        session, _ = start_session(c, headers, ONE)
        c.stops = []
        c.app.state.request_stop = lambda: c.stops.append(1)
        return c, session["session_id"]

    return start


def status_of(data_dir, session_id):
    return db_rows(data_dir, "SELECT status FROM sessions WHERE session_id = ?", (session_id,))[0]["status"]


def test_a_forwarded_lan_client_cannot_end_the_session(running, data_dir):
    c, session_id = running(LOCAL)
    assert_error(c.post("/sessions/current/end", headers={"X-Forwarded-For": "192.168.1.57"}), 401)
    assert status_of(data_dir, session_id) == "running"


def test_a_forwarded_lan_client_cannot_stop_the_server(running):
    c, _ = running(LOCAL)
    assert_error(c.post("/server/stop", headers={"X-Forwarded-For": "192.168.1.57"}), 401)
    assert c.stops == []


def test_a_direct_loopback_request_still_ends_the_session(running, data_dir):
    c, session_id = running(LOCAL)
    r = c.post("/sessions/current/end")
    assert r.status_code == 200
    assert r.json() == {"session_id": session_id}
    assert status_of(data_dir, session_id) == "ended"


def test_a_direct_loopback_request_still_stops_the_server(running):
    c, _ = running(LOCAL)
    assert c.post("/server/stop").status_code == 202
    assert c.stops == [1]


def test_a_forged_loopback_header_from_the_lan_is_ignored_on_end(running, data_dir):
    c, session_id = running(LAN)
    assert_error(c.post("/sessions/current/end", headers={"X-Forwarded-For": "127.0.0.1"}), 401)
    assert status_of(data_dir, session_id) == "running"


def test_a_forged_loopback_header_from_the_lan_is_ignored_on_stop(running):
    c, _ = running(LAN)
    assert_error(c.post("/server/stop", headers={"X-Forwarded-For": "127.0.0.1"}), 401)
    assert c.stops == []
