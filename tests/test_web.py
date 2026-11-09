"""The web app, driven through Starlette's test client (HTTP + websockets) on fakeredis."""
import csv
import io
import random
import threading
import time

import pytest
from starlette.testclient import TestClient

from pollan import sim, store, web

HOST = ("host@gmail.com", "67")


@pytest.fixture
def client(db_path, db, r, poll):
    with TestClient(web.create_app(db_path, r, flush_interval=0.1)) as c:
        yield c


def login(client, email, password):
    res = client.post("/api/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": "Bearer " + res.json()["token"]}, res.json()["token"]


def student(client, n):
    return login(client, f"{n}@gmail.com", str(n))


def start(client, headers, group="CS101"):
    poll_id = client.get("/api/host/overview", headers=headers).json()["polls"][0]["poll_id"]
    res = client.post("/api/host/sessions", headers=headers, json={"poll_id": poll_id, "group": group})
    assert res.status_code == 200, res.text
    return res.json()["session_id"]


def first_message(ws):
    return ws.receive_json()


# --- login and access ------------------------------------------------------------------------

def test_pages_and_static(client):
    assert "Sign in" in client.get("/").text or "Pollan" in client.get("/").text
    assert client.get("/host").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/common.js").status_code == 200


def test_pages_are_never_served_from_a_stale_browser_cache(client):
    for path in ("/", "/host", "/static/common.js", "/static/style.css"):
        res = client.get(path)
        assert res.headers["cache-control"] == "no-cache", path
    etag = client.get("/static/common.js").headers["etag"]  # static files revalidate with a cheap 304
    assert client.get("/static/common.js", headers={"If-None-Match": etag}).status_code == 304


def test_login(client):
    assert client.post("/api/login", json={"email": "0@gmail.com", "password": "nope"}).status_code == 401
    assert client.post("/api/login", json={"email": "nobody@gmail.com", "password": "0"}).status_code == 401
    assert client.post("/api/login", json={}).status_code == 401
    headers, _ = student(client, 0)
    me = client.get("/api/me", headers=headers).json()
    assert me["email"] == "0@gmail.com" and me["role"] == "user" and me["name"] == "Jayleen Dean"


def test_host_endpoints_need_a_host(client):
    assert client.get("/api/host/overview").status_code == 401
    assert client.get("/api/host/overview", headers={"Authorization": "Bearer junk"}).status_code == 401
    headers, _ = student(client, 0)
    assert client.get("/api/host/overview", headers=headers).status_code == 403
    assert client.post("/api/host/sessions/1/end", headers=headers).status_code == 403


def test_overview_and_start(client):
    headers, _ = login(client, *HOST)
    ov = client.get("/api/host/overview", headers=headers).json()
    assert [p["title"] for p in ov["polls"]] == ["Test question"] and ov["polls"][0]["questions"] == 8
    assert {g["group_name"]: g["size"] for g in ov["groups"]} == {"CS101": 5, "CS492": 50}
    sid = start(client, headers)
    assert client.get("/api/host/overview", headers=headers).json()["sessions"][0]["status"] == "running"
    dup = client.post("/api/host/sessions", headers=headers, json={"poll_id": ov["polls"][0]["poll_id"], "group": "CS101"})
    assert dup.status_code == 400 and "already has a running session" in dup.json()["error"]
    bad = client.post("/api/host/sessions", headers=headers, json={"poll_id": 99, "group": "CS101"})
    assert bad.status_code == 400
    assert client.get(f"/api/host/sessions/{sid}", headers=headers).json()["live"]["question"]["position"] == 1
    assert client.get("/api/host/sessions/999", headers=headers).status_code == 404


# --- students over websockets ----------------------------------------------------------------

def test_member_receives_question_and_answers(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    with client.websocket_connect(f"/ws/student?token={token}") as ws:
        assert first_message(ws)["type"] == "waiting"  # no session yet
        sid = start(client, host)
        msg = ws.receive_json()
        assert msg["type"] == "question" and msg["session_id"] == sid and msg["my_answer"] is None
        assert msg["question"]["options"] == ["A", "B", "C", "D"] and "correct" not in msg["question"]
        qid = msg["question"]["question_id"]
        ws.send_json({"type": "answer", "question_id": qid, "submission": [0], "fingerprint": "abc"})
        assert ws.receive_json() == {"type": "ack", "question_id": qid, "result": "ok"}
        ws.send_json({"type": "answer", "question_id": qid, "submission": [2], "fingerprint": "abc"})  # change
        assert ws.receive_json()["result"] == "ok"
        ws.send_json({"type": "answer", "question_id": qid, "submission": [], "fingerprint": "abc"})
        assert ws.receive_json()["result"] == "invalid"
        live = client.get(f"/api/host/sessions/{sid}", headers=host).json()["live"]
        assert live["counts"] == [0, 0, 1, 0] and live["answered"] == 1 and live["total"] == 5
        assert live["correct"] == [0]  # the host sees it, students never do


def test_reconnect_shows_saved_answer(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 1)
    start(client, host)
    with client.websocket_connect(f"/ws/student?token={token}") as ws:
        qid = ws.receive_json()["question"]["question_id"]
        ws.send_json({"type": "answer", "question_id": qid, "submission": [3], "fingerprint": "x"})
        assert ws.receive_json()["result"] == "ok"
    with client.websocket_connect(f"/ws/student?token={token}") as ws:
        assert ws.receive_json()["my_answer"] == [3]


def test_non_member_gets_no_question_and_cannot_answer(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 20)  # in CS492 only
    sid = start(client, host, "CS101")
    with client.websocket_connect(f"/ws/student?token={token}") as ws:
        assert ws.receive_json()["type"] == "waiting"
        ws.send_json({"type": "answer", "question_id": 1, "submission": [0], "fingerprint": "x"})
        ack = ws.receive_json()
        assert ack["type"] == "ack" and ack["result"] == "no_session"
    assert client.get(f"/api/host/sessions/{sid}", headers=host).json()["live"]["answered"] == 0


def test_next_and_end_are_pushed_to_students(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    sid = start(client, host)
    with client.websocket_connect(f"/ws/student?token={token}") as ws:
        assert ws.receive_json()["question"]["position"] == 1
        assert client.post(f"/api/host/sessions/{sid}/next", headers=host).json() == {"ended": False}
        assert ws.receive_json()["question"]["position"] == 2
        assert client.post(f"/api/host/sessions/{sid}/end", headers=host).json() == {"ended": True}
        assert ws.receive_json()["type"] == "ended"


def test_late_answer_after_next_is_refused(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    sid = start(client, host)
    with client.websocket_connect(f"/ws/student?token={token}") as ws:
        first = ws.receive_json()["question"]["question_id"]
        client.post(f"/api/host/sessions/{sid}/next", headers=host)
        assert ws.receive_json()["question"]["position"] == 2
        ws.send_json({"type": "answer", "question_id": first, "submission": [0], "fingerprint": "x"})
        assert ws.receive_json()["result"] == "closed"


def test_free_response_over_the_socket(client):
    host, _ = login(client, *HOST)
    _, token = student(client, 0)
    sid = start(client, host)
    for _ in range(4):
        client.post(f"/api/host/sessions/{sid}/next", headers=host)
    with client.websocket_connect(f"/ws/student?token={token}") as ws:
        q = ws.receive_json()["question"]
        assert q["type"] == "frq"
        ws.send_json({"type": "answer", "question_id": q["question_id"], "submission": "x" * 513, "fingerprint": "x"})
        assert ws.receive_json()["result"] == "invalid"
        ws.send_json({"type": "answer", "question_id": q["question_id"], "submission": "Ada", "fingerprint": "x"})
        assert ws.receive_json()["result"] == "ok"
    live = client.get(f"/api/host/sessions/{sid}", headers=host).json()["live"]
    assert live["responses"] == [["0@gmail.com", "Ada"]]


def test_bad_token_closes_the_socket(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/student?token=nope") as ws:
            ws.receive_json()


# --- the host's live socket, summary and exports ---------------------------------------------

def test_host_socket_streams_live_view_and_ends(client):
    host, token = login(client, *HOST)
    sid = start(client, host)
    _, stoken = student(client, 0)
    with client.websocket_connect(f"/ws/host/{sid}?token={token}") as ws:
        assert ws.receive_json()["live"]["answered"] == 0
        with client.websocket_connect(f"/ws/student?token={stoken}") as sws:
            qid = sws.receive_json()["question"]["question_id"]
            sws.send_json({"type": "answer", "question_id": qid, "submission": [1], "fingerprint": "x"})
            assert sws.receive_json()["result"] == "ok"
            view = ws.receive_json()
            assert view["live"]["answered"] == 1 and view["live"]["counts"] == [0, 1, 0, 0]
        client.post(f"/api/host/sessions/{sid}/end", headers=host)
        assert ws.receive_json()["session"]["status"] == "ended"


def test_host_socket_rejects_students(client):
    headers, token = student(client, 0)
    host, _ = login(client, *HOST)
    sid = start(client, host)
    with pytest.raises(Exception):
        with client.websocket_connect(f"/ws/host/{sid}?token={token}") as ws:
            ws.receive_json()


def play_and_end(client, host):
    sid = start(client, host)
    for n, pick in ((0, [0]), (1, [1])):
        _, token = student(client, n)
        with client.websocket_connect(f"/ws/student?token={token}") as ws:
            qid = ws.receive_json()["question"]["question_id"]
            ws.send_json({"type": "answer", "question_id": qid, "submission": pick, "fingerprint": "same"})
            assert ws.receive_json()["result"] == "ok"
    return sid


def test_summary_and_exports(client):
    host, _ = login(client, *HOST)
    sid = play_and_end(client, host)
    # while running: the summary flushes first, so the answers are already there
    running = client.get(f"/api/host/sessions/{sid}/summary", headers=host).json()
    assert running["present"] == 2 and running["session"]["status"] == "running"
    client.post(f"/api/host/sessions/{sid}/end", headers=host)
    s = client.get(f"/api/host/sessions/{sid}/summary", headers=host).json()
    assert s["present"] == 2 and s["total"] == 5 and len(s["absent"]) == 3
    assert s["collisions"] == {"same": ["0@gmail.com", "1@gmail.com"]}

    res = client.get(f"/api/host/sessions/{sid}/export/attendance", headers=host)
    assert res.headers["content-disposition"] == f'attachment; filename="session_{sid}_attendance.csv"'
    rows = list(csv.DictReader(io.StringIO(res.text)))
    assert {x["email"]: x["status"] for x in rows}["0@gmail.com"] == "present" and len(rows) == 5
    res = client.get(f"/api/host/sessions/{sid}/export/results", headers=host)
    assert res.headers["content-disposition"] == f'attachment; filename="session_{sid}.csv"'
    assert res.text.splitlines()[0].startswith("email,first_name,last_name,Q1")
    res = client.get(f"/api/host/sessions/{sid}/export/xlsx", headers=host)
    assert res.headers["content-disposition"] == f'attachment; filename="session_{sid}.xlsx"'
    assert res.headers["content-type"].endswith("spreadsheetml.sheet") and res.content[:2] == b"PK"
    assert client.get(f"/api/host/sessions/{sid}/export/xlsx").status_code == 401
    assert client.get(f"/api/host/sessions/{sid}/export/nope", headers=host).status_code == 404
    assert client.get(f"/api/host/sessions/{sid}/export/results").status_code == 401


# --- the headless simulator against the same session -----------------------------------------

def test_simulator_follows_the_host(client, db_path, r):
    host, _ = login(client, *HOST)
    sid = start(client, host)
    out = {}

    def run():
        from pollan import db as pdb
        conn = pdb.connect(db_path, init=False)
        out["verdicts"] = sim.run_simulation(conn, r, sid, 5, rng=random.Random(3), window=0.4, log=lambda *_: None,
                                             tick=0.02)
    t = threading.Thread(target=run)
    t.start()
    for _ in range(8):  # the host moves through all eight questions
        time.sleep(0.8)
        client.post(f"/api/host/sessions/{sid}/next", headers=host)
    t.join(10)
    assert not t.is_alive()
    assert out["verdicts"][store.OK] > 5
    s = client.get(f"/api/host/sessions/{sid}/summary", headers=host).json()
    assert s["session"]["status"] == "ended" and s["present"] >= 4
