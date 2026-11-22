"""The web app, driven through FastAPI's test client (HTTP + websockets) on fakeredis."""
import csv
import io
import random
import threading
import time
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pollan.core import config, live, sim
from pollan.api import create_app
from tests.conftest import TEMPLATE

HOST = ("host@gmail.com", "67")


@pytest.fixture
def client(db_path, db, r, poll):
    with TestClient(create_app(db_path, r, flush_interval=0.1, student_url="http://10.0.0.5:8000")) as c:
        yield c


def login(client, email, password):
    res = client.post("/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": "Bearer " + res.json()["token"]}, res.json()["token"]


def student(client, n):
    return login(client, f"{n}@gmail.com", str(n))


def start(client, headers, group="CS101"):
    poll_id = client.get("/polls", headers=headers).json()[0]["poll_id"]
    res = client.post("/sessions", headers=headers, json={"poll_id": poll_id, "group_name": group})
    assert res.status_code == 201, res.text
    return res.json()["session_id"]


@contextmanager
def student_socket(client, sid, token, fingerprint="dev-0"):
    with client.websocket_connect(f"/ws/session/{sid}") as ws:
        ws.send_json({"type": "auth", "token": token, "fingerprint": fingerprint})
        yield ws


@contextmanager
def host_socket(client, sid, token):
    with client.websocket_connect(f"/ws/session/{sid}/host") as ws:
        ws.send_json({"type": "auth", "token": token})
        yield ws


def closed_with(ws):
    with pytest.raises(WebSocketDisconnect) as e:
        ws.receive_json()
    return e.value.code


def answer(ws, qid, submission, **extra):
    ws.send_json({"type": "answer", "question_id": qid, "submission": submission, **extra})
    return ws.receive_json()


# --- pages ---------------------------------------------------------------------------------

def test_pages_and_static(client):
    assert "Pollan" in client.get("/").text
    assert client.get("/host").status_code == 200
    for path in ("/static/style.css", "/static/common.js", "/static/fonts/instrument-sans-latin-400.woff2"):
        assert client.get(path).status_code == 200, path
    assert client.get("/info").json() == {"student_url": "http://10.0.0.5:8000"}


def test_pages_are_never_served_from_a_stale_browser_cache(client):
    for path in ("/", "/host", "/static/common.js", "/static/style.css"):
        res = client.get(path)
        assert res.headers["cache-control"] == "no-cache", path
    etag = client.get("/static/common.js").headers["etag"]  # static files revalidate with a cheap 304
    assert client.get("/static/common.js", headers={"If-None-Match": etag}).status_code == 304


# --- accounts ------------------------------------------------------------------------------

def test_login(client, db):
    assert client.post("/auth/login", json={"email": "0@gmail.com", "password": "nope"}).status_code == 401
    assert client.post("/auth/login", json={"email": "nobody@gmail.com", "password": "0"}).status_code == 401
    assert client.post("/auth/login", json={}).status_code == 401
    assert client.post("/auth/login", content=b"not json").status_code == 400
    headers, token = student(client, 0)
    me = client.get("/auth/me", headers=headers).json()
    assert me == {"email": "0@gmail.com", "role": "user", "name": "Jayleen Dean"}
    # neither passwords nor tokens are stored as they are
    assert db.execute("SELECT hashed_pass FROM users WHERE email = '0@gmail.com'").fetchone()[0].startswith("$argon2")
    assert db.execute("SELECT COUNT(*) FROM tokens WHERE token_hash = ?", (token,)).fetchone()[0] == 0


def test_register(client, monkeypatch):
    monkeypatch.setattr(config, "EMAIL_DOMAIN", "stevens.edu")
    body = {"email": "New@Stevens.edu", "password": "longenough", "first_name": "Ada", "last_name": "Lovelace"}
    res = client.post("/auth/register", json=body)
    assert res.status_code == 201 and res.json()["email"] == "new@stevens.edu" and res.json()["role"] == "user"
    assert client.post("/auth/register", json=body).status_code == 409
    for bad in ({"email": "x@gmail.com"}, {"password": "short"}, {"first_name": " "}, {"email": "nope"}):
        res = client.post("/auth/register", json={**body, "email": "other@stevens.edu", **bad})
        assert res.status_code == 422, bad
    headers, _ = login(client, "new@stevens.edu", "longenough")
    assert client.get("/auth/me", headers=headers).json()["name"] == "Ada Lovelace"


def test_logout_ends_the_token_and_its_sockets(client):
    host, _ = login(client, *HOST)
    headers, token = student(client, 0)
    sid = start(client, host)
    with student_socket(client, sid, token) as ws:
        assert ws.receive_json()["type"] == "question"
        assert client.post("/auth/logout", headers=headers).status_code == 204
        assert closed_with(ws) == 4401
    assert client.get("/auth/me", headers=headers).status_code == 401
    assert client.post("/auth/logout", headers=headers).status_code == 401


def test_host_endpoints_need_a_host(client):
    assert client.get("/polls").status_code == 401
    assert client.get("/polls", headers={"Authorization": "Bearer junk"}).status_code == 401
    headers, _ = student(client, 0)
    for path in ("/polls", "/groups", "/sessions", "/questions", "/sessions/1/summary", "/sessions/1/export.csv"):
        assert client.get(path, headers=headers).status_code == 403, path
    assert client.post("/sessions/1/stop", headers=headers).status_code == 403
    assert client.post("/questions", headers=headers, json={"markdown": "# T\n1. Q\n"}).status_code == 403


# --- polls and questions -------------------------------------------------------------------

def test_upload_list_edit_and_delete_questions(client):
    host, _ = login(client, *HOST)
    res = client.post("/questions", headers=host, json={"markdown": "# Week 9\n1. Why? #frq\n2. Pick\n- [x] a\n- [ ] b\n"})
    assert res.status_code == 201, res.text
    poll = res.json()
    assert poll["title"] == "Week 9" and [q["type"] for q in poll["questions"]] == ["frq", "mcq"]
    bad = client.post("/questions", headers=host, json={"markdown": "# Broken\n1. Q #nope\n"})
    assert bad.status_code == 422 and "line 2" in bad.json()["error"]
    assert client.post("/questions", headers=host, json={"markdown": TEMPLATE.read_text()}).status_code == 409
    assert client.post("/questions", headers=host, json={}).status_code == 422
    assert {p["title"] for p in client.get("/polls", headers=host).json()} == {"Week 9", "Test question"}

    listed = client.get(f"/questions?poll_id={poll['poll_id']}", headers=host).json()
    assert [q["prompt"] for q in listed] == ["Why?", "Pick"] and listed[1]["correct"] == [0]
    qid = listed[1]["question_id"]
    res = client.put(f"/questions/{qid}", headers=host, json={"options": ["a", "b", "c"], "correct": [2]})
    assert res.status_code == 200 and res.json()["options"] == ["a", "b", "c"]
    assert client.put(f"/questions/{qid}", headers=host, json={"correct": [7]}).status_code == 422
    assert client.get(f"/questions/{qid}", headers=host).json()["correct"] == [2]
    assert client.delete(f"/questions/{qid}", headers=host).status_code == 204
    assert client.get(f"/questions/{qid}", headers=host).status_code == 404


def test_used_questions_are_locked(client):
    host, _ = login(client, *HOST)
    start(client, host)
    first = client.get("/questions", headers=host).json()[0]["question_id"]
    assert client.put(f"/questions/{first}", headers=host, json={"prompt": "x"}).status_code == 409
    assert client.delete(f"/questions/{first}", headers=host).status_code == 409


# --- sessions over HTTP --------------------------------------------------------------------

def test_start_next_and_stop(client):
    host, _ = login(client, *HOST)
    assert {g["group_name"]: g["size"] for g in client.get("/groups", headers=host).json()} == {"CS101": 5, "CS492": 50}
    poll_id = client.get("/polls", headers=host).json()[0]["poll_id"]
    res = client.post("/sessions", headers=host, json={"poll_id": poll_id, "group_name": "CS101"})
    assert res.status_code == 201
    started = res.json()
    sid = started["session_id"]
    assert started["status"] == "running" and started["group_name"] == "CS101"
    assert started["current_question"]["position"] == 1 and started["current_question"]["total"] == 8
    assert "correct" not in started["current_question"]
    assert client.get("/sessions", headers=host).json()[0]["status"] == "running"
    dup = client.post("/sessions", headers=host, json={"poll_id": poll_id, "group_name": "CS101"})
    assert dup.status_code == 409 and "already has a running session" in dup.json()["error"]
    assert client.post("/sessions", headers=host, json={"poll_id": 99, "group_name": "CS101"}).status_code == 404
    assert client.post("/sessions", headers=host, json={"poll_id": poll_id, "group_name": "nope"}).status_code == 404

    for position in range(2, 9):
        res = client.post(f"/sessions/{sid}/next", headers=host)
        assert res.status_code == 200 and res.json()["current_question"]["position"] == position
    last = client.post(f"/sessions/{sid}/next", headers=host)
    assert last.status_code == 409 and "end the session" in last.json()["error"]
    status = client.get(f"/sessions/{sid}", headers=host).json()
    assert status["status"] == "running" and status["current_question"]["position"] == 8
    assert client.post(f"/sessions/{sid}/stop", headers=host).json() == {"session_id": sid, "status": "ended"}
    assert client.post(f"/sessions/{sid}/stop", headers=host).status_code == 409
    assert client.post(f"/sessions/{sid}/next", headers=host).status_code == 409
    assert client.get(f"/sessions/{sid}", headers=host).json()["current_question"] is None
    assert client.get("/sessions/999", headers=host).status_code == 404


def test_students_find_their_session(client):
    host, _ = login(client, *HOST)
    member, _ = student(client, 0)
    outsider, _ = student(client, 20)  # CS492 only
    assert client.get("/sessions/current", headers=member).json()["session_id"] is None
    sid = start(client, host, "CS101")
    mine = client.get("/sessions/current", headers=member).json()
    assert mine == {"session_id": sid, "title": "Test question", "group_name": "CS101"}
    assert client.get("/sessions/current", headers=outsider).json()["session_id"] is None
    assert client.get(f"/sessions/{sid}", headers=member).json()["current_question"]["position"] == 1
    assert client.get(f"/sessions/{sid}", headers=outsider).status_code == 403


# --- the student socket --------------------------------------------------------------------

def test_member_receives_question_and_answers(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    sid = start(client, host)
    with student_socket(client, sid, token) as ws:
        msg = ws.receive_json()
        assert msg["type"] == "question" and msg["session_id"] == sid and msg["your_answer"] is None
        assert msg["title"] == "Test question" and msg["group_name"] == "CS101"
        q = msg["question"]
        assert q["options"] == ["A", "B", "C", "D"] and q["total"] == 8 and "correct" not in q
        ack = answer(ws, q["question_id"], [0])
        assert ack["type"] == "answer_ack" and ack["question_id"] == q["question_id"] and ack["submission"] == [0]
        assert ack["timestamp"]
        assert answer(ws, q["question_id"], [2])["submission"] == [2]  # changed
        assert answer(ws, q["question_id"], [])["code"] == "bad_submission"
        assert answer(ws, "one", [0])["code"] == "bad_message"
        ws.send_json({"type": "hello"})
        assert ws.receive_json()["code"] == "bad_message"
        ws.send_text("x" * (config.WS_MAX_MESSAGE + 1))
        assert ws.receive_json()["code"] == "bad_message"


def test_reconnect_restores_the_saved_answer(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 1)
    sid = start(client, host)
    with student_socket(client, sid, token) as ws:
        qid = ws.receive_json()["question"]["question_id"]
        assert answer(ws, qid, [3])["type"] == "answer_ack"
    with student_socket(client, sid, token) as ws:
        assert ws.receive_json()["your_answer"] == [3]


@pytest.mark.parametrize("who, sid_offset, message, code", [
    ("junk-token", 0, None, 4401),
    ("student20", 0, None, 4403),  # not in CS101
    ("host", 0, None, 4403),  # hosts use the host socket
    ("student0", 999, None, 4404),
    ("student0", 0, {"type": "auth"}, 4400),
    ("student0", 0, "no-fingerprint", 4400),
    ("student0", 0, "not json", 4400),
])
def test_student_socket_refusals(client, who, sid_offset, message, code):
    host, host_token = login(client, *HOST)
    sid = start(client, host) + sid_offset
    token = {"junk-token": "junk", "host": host_token}.get(who) or student(client, int(who[7:]))[1]
    with client.websocket_connect(f"/ws/session/{sid}") as ws:
        if message == "no-fingerprint":
            ws.send_json({"type": "auth", "token": token})
        elif message == "not json":
            ws.send_text("{")
        else:
            ws.send_json(message or {"type": "auth", "token": token, "fingerprint": "dev"})
        assert closed_with(ws) == code


def test_ended_session_and_auth_timeout(client, monkeypatch):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    sid = start(client, host)
    client.post(f"/sessions/{sid}/stop", headers=host)
    with student_socket(client, sid, token) as ws:
        assert closed_with(ws) == 4410
    monkeypatch.setattr(config, "WS_AUTH_TIMEOUT", 0.2)
    with client.websocket_connect(f"/ws/session/{sid}") as ws:
        assert closed_with(ws) == 4408


def test_next_and_stop_are_pushed_to_students(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    sid = start(client, host)
    with student_socket(client, sid, token) as ws:
        first = ws.receive_json()["question"]
        assert first["position"] == 1
        client.post(f"/sessions/{sid}/next", headers=host)
        assert ws.receive_json()["question"]["position"] == 2
        assert answer(ws, first["question_id"], [0])["code"] == "question_closed"  # too late
        client.post(f"/sessions/{sid}/stop", headers=host)
        assert ws.receive_json() == {"type": "session_ended", "session_id": sid}
        assert closed_with(ws) == 1000


def test_free_response_over_the_socket(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    sid = start(client, host)
    for _ in range(4):
        client.post(f"/sessions/{sid}/next", headers=host)
    with student_socket(client, sid, token) as ws:
        q = ws.receive_json()["question"]
        assert q["type"] == "frq"
        assert answer(ws, q["question_id"], "x" * 513)["code"] == "bad_submission"
        assert answer(ws, q["question_id"], "  Ada  ")["submission"] == "Ada"


def test_open_session_takes_anyone(client):
    host, host_token = login(client, *HOST)
    _, token = student(client, 20)
    sid = start(client, host, None)
    with student_socket(client, sid, token) as ws:
        q = ws.receive_json()
        assert q["group_name"] is None
        assert answer(ws, q["question"]["question_id"], [1])["type"] == "answer_ack"
    with host_socket(client, sid, host_token) as hws:
        view = hws.receive_json()
        assert view["roster"] == [{"email": "20@gmail.com", "name": view["roster"][0]["name"], "answered": True}]


# --- the host socket -----------------------------------------------------------------------

def test_host_socket_streams_results_alerts_and_the_end(client):
    host, token = login(client, *HOST)
    sid = start(client, host)
    with host_socket(client, sid, token) as hws:
        view = hws.receive_json()
        assert view["type"] == "results" and view["session_id"] == sid and view["question"]["position"] == 1
        assert view["total_responses"] == 0 and view["roster_size"] == 5 and view["correct"] == [0]
        assert view["connected_students"] == 0 and view["shared_devices"] == []
        _, t0 = student(client, 0)
        _, t1 = student(client, 1)
        with student_socket(client, sid, t0, "same-device") as s0:
            qid = s0.receive_json()["question"]["question_id"]
            assert answer(s0, qid, [1])["type"] == "answer_ack"
            view = hws.receive_json()
            while view["total_responses"] == 0:  # the connect and the answer may arrive as two messages
                view = hws.receive_json()
            assert view["counts"] == [0, 1, 0, 0] and view["connected_students"] == 1
            assert {p["email"]: p["answered"] for p in view["roster"]}["0@gmail.com"] is True
            with student_socket(client, sid, t1, "same-device") as s1:
                s1.receive_json()
                msgs = [hws.receive_json() for _ in range(2)]
                alert = next(m for m in msgs if m["type"] == "fingerprint_alert")
                assert alert == {"type": "fingerprint_alert", "fingerprint": "same-device", "email": "1@gmail.com",
                                 "also_seen_as": ["0@gmail.com"], "blocked": False}
        client.post(f"/sessions/{sid}/stop", headers=host)
        msg = hws.receive_json()
        while msg["type"] != "session_ended":
            msg = hws.receive_json()
        assert closed_with(hws) == 1000


def test_block_policy_refuses_a_shared_device(client, monkeypatch):
    monkeypatch.setattr(config, "FINGERPRINT_POLICY", "block")
    host, _ = login(client, *HOST)
    sid = start(client, host)
    with student_socket(client, sid, student(client, 0)[1], "dev") as s0:
        s0.receive_json()
        with student_socket(client, sid, student(client, 1)[1], "dev") as s1:
            assert closed_with(s1) == 4403
        with student_socket(client, sid, student(client, 2)[1], "other") as s2:
            qid = s2.receive_json()["question"]["question_id"]
            assert answer(s2, qid, [0], fingerprint="dev")["code"] == "device_blocked"


def test_host_socket_rejects_students(client):
    _, token = student(client, 0)
    host, _ = login(client, *HOST)
    sid = start(client, host)
    with host_socket(client, sid, token) as ws:
        assert closed_with(ws) == 4403


# --- summary and exports -------------------------------------------------------------------

def play(client, host):
    sid = start(client, host)
    for n, pick in ((0, [0]), (1, [1])):
        with student_socket(client, sid, student(client, n)[1], "same") as ws:
            qid = ws.receive_json()["question"]["question_id"]
            assert answer(ws, qid, pick)["type"] == "answer_ack"
    return sid


def test_summary_and_exports(client):
    host, _ = login(client, *HOST)
    sid = play(client, host)
    # while running: the summary flushes first, so the answers are already there
    running = client.get(f"/sessions/{sid}/summary", headers=host).json()
    assert running["present"] == 2 and running["session"]["status"] == "running"
    client.post(f"/sessions/{sid}/stop", headers=host)
    s = client.get(f"/sessions/{sid}/summary", headers=host).json()
    assert s["present"] == 2 and s["total"] == 5 and len(s["absent"]) == 3
    assert s["collisions"] == {"same": ["0@gmail.com", "1@gmail.com"]} and s["multiple_devices"] == {}

    res = client.get(f"/sessions/{sid}/export/attendance", headers=host)
    assert res.headers["content-disposition"] == f'attachment; filename="session_{sid}_attendance.csv"'
    rows = list(csv.DictReader(io.StringIO(res.text)))
    assert {x["email"]: x["status"] for x in rows}["0@gmail.com"] == "present" and len(rows) == 5
    res = client.get(f"/sessions/{sid}/export/results", headers=host)
    assert res.headers["content-disposition"] == f'attachment; filename="session_{sid}.csv"'
    assert res.text.splitlines()[0].startswith("email,first_name,last_name,Q1")
    res = client.get(f"/sessions/{sid}/export/xlsx", headers=host)
    assert res.headers["content-type"].endswith("spreadsheetml.sheet") and res.content[:2] == b"PK"
    res = client.get(f"/sessions/{sid}/export.csv", headers=host)
    assert res.headers["content-disposition"] == f'attachment; filename="session_{sid}_answers.csv"'
    raw = list(csv.DictReader(io.StringIO(res.text)))
    assert [(x["user_email"], x["submission"], x["is_correct"]) for x in raw] == [
        ("0@gmail.com", "A", "True"), ("1@gmail.com", "B", "False")]
    assert client.get(f"/sessions/{sid}/export/xlsx").status_code == 401
    assert client.get(f"/sessions/{sid}/export/nope", headers=host).status_code == 404


def test_response_lists(client):
    host, _ = login(client, *HOST)
    sid = play(client, host)
    rows = client.get(f"/sessions/{sid}/responses", headers=host).json()
    assert [r["user_email"] for r in rows] == ["0@gmail.com", "1@gmail.com"] and rows[0]["session_id"] == sid
    qid = rows[0]["question_id"]
    assert len(client.get(f"/questions/{qid}/responses", headers=host).json()) == 2
    assert client.get("/questions/99999/responses", headers=host).status_code == 404
    assert client.get("/sessions/999/responses", headers=host).status_code == 404


# --- the headless simulator against the same session -----------------------------------------

def test_simulator_follows_the_host(client, db_path, r):
    host, token = login(client, *HOST)
    sid = start(client, host)
    out = {}

    def run():
        from pollan.core import db as pdb
        conn = pdb.connect(db_path, init=False)
        out["verdicts"] = sim.run_simulation(conn, r, sid, 5, rng=random.Random(3), window=0.4, log=lambda *_: None,
                                             tick=0.02)
    t = threading.Thread(target=run)
    t.start()
    for _ in range(7):  # the host moves through all eight questions, then ends the session
        time.sleep(0.8)
        assert client.post(f"/sessions/{sid}/next", headers=host).status_code == 200
    time.sleep(0.8)
    client.post(f"/sessions/{sid}/stop", headers=host)
    t.join(10)
    assert not t.is_alive()
    assert out["verdicts"][live.OK] > 5
    s = client.get(f"/sessions/{sid}/summary", headers=host).json()
    assert s["session"]["status"] == "ended" and s["present"] >= 4


# --- the app's shape: every route, one error format ----------------------------------------------

ROUTES = {
    ("/", "GET"), ("/host", "GET"), ("/info", "GET"),
    ("/auth/register", "POST"), ("/auth/login", "POST"), ("/auth/logout", "POST"), ("/auth/me", "GET"),
    ("/polls", "GET"), ("/groups", "GET"),
    ("/questions", "POST"), ("/questions", "GET"),
    ("/questions/{qid:int}", "GET"), ("/questions/{qid:int}", "PUT"), ("/questions/{qid:int}", "DELETE"),
    ("/questions/{qid:int}/responses", "GET"),
    ("/sessions", "GET"), ("/sessions", "POST"), ("/sessions/current", "GET"), ("/sessions/{sid:int}", "GET"),
    ("/sessions/{sid:int}/next", "POST"), ("/sessions/{sid:int}/stop", "POST"),
    ("/sessions/{sid:int}/summary", "GET"), ("/sessions/{sid:int}/responses", "GET"),
    ("/sessions/{sid:int}/export.csv", "GET"), ("/sessions/{sid:int}/export/{kind}", "GET"),
    ("/ws/session/{sid:int}", "WS"), ("/ws/session/{sid:int}/host", "WS"),
}


def test_every_route_is_registered(db_path, r):
    # the routers' own route lists (public API) rather than app.routes, whose nesting varies between FastAPI versions
    from pollan.api.app import ROUTERS
    app_routes = [route for route in create_app(db_path, r).routes if getattr(route, "path", "").startswith("/")]
    found = set()
    for route in [*app_routes, *(route for router in ROUTERS for route in router.routes)]:
        methods = getattr(route, "methods", None)
        if methods:
            found |= {(route.path, m) for m in methods - {"HEAD"}}
        elif route.path.startswith("/ws/"):
            found.add((route.path, "WS"))
    assert found == ROUTES


def test_errors_always_have_the_same_shape(client):
    host, _ = login(client, *HOST)
    assert client.post("/auth/login", json=[1]).json() == {"error": "the body must be a JSON object"}
    res = client.post("/auth/login", content=b"{bad", headers={"content-type": "application/json"})
    assert res.status_code == 400 and res.json() == {"error": "the body must be JSON"}
    res = client.post("/sessions", headers=host, json={"group_name": "CS101"})  # no poll_id
    assert res.status_code == 422 and res.json()["error"].startswith("poll_id:")
    res = client.put("/questions/1", headers=host, json={"colour": "red"})
    assert res.status_code == 422 and "colour" in res.json()["error"]
    assert client.get("/nope").json() == {"error": "Not Found"}
    assert client.get("/sessions/abc", headers=host).status_code == 404


def test_api_docs_are_off_unless_asked_for(db_path, r, monkeypatch):
    with TestClient(create_app(db_path, r)) as c:
        assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
    monkeypatch.setattr(config, "API_DOCS", True)
    with TestClient(create_app(db_path, r)) as c:
        assert c.get("/docs").status_code == 200
        tags = {tag for op in c.get("/openapi.json").json()["paths"].values() for v in op.values() for tag in v["tags"]}
        assert tags == {"auth", "info", "groups", "polls", "questions", "sessions", "results"}
