"""The live path's storage: the flush, the Redis keys, the roster copy, Redis failing, and resuming
after a crash (spec: *Storage*, rules 2 to 4, *Starting up*, *When Redis fails*, *Ending a session*)."""

import json
import time

import fakeredis

from tests.helpers import (HOST_EMAIL, HOST_PASSWORD, answer, bearer, close_code, db_rows, join, login, receive,
                           start_session, watch)

QUESTIONS = [
    {"type": "mcq", "prompt": "2+2?", "options": ["3", "4"], "correct": [1]},
    {"type": "frq", "prompt": "Thoughts?"},
    {"type": "frq", "prompt": "More?"},
]


def qid(poll, position):
    return poll["questions"][position - 1]["question_id"]


def host_headers_for(c):
    return bearer(login(c, HOST_EMAIL, HOST_PASSWORD).json()["token"])


def responses(data_dir, session_id):
    return db_rows(data_dir, "SELECT question_id, email, submission, timestamp, fingerprint FROM responses "
                             "WHERE session_id = ? ORDER BY question_id, email", (session_id,))


# ---- the flush ----

def test_responses_reach_sqlite_before_the_question_closes(make_client, host, make_participant, data_dir):
    c = make_client(flush_interval_seconds=10)  # only the flush before "next" can have written them
    h = host_headers_for(c)
    pat = make_participant("pat@example.test")
    session, poll = start_session(c, h, QUESTIONS)
    with join(c, pat, "device-pat") as ws:
        receive(ws, "question")
        ack = answer(ws, qid(poll, 1), 1, "device-pat")
    assert c.post("/sessions/current/next", headers=h).status_code == 200
    assert responses(data_dir, session["session_id"]) == [{
        "question_id": qid(poll, 1), "email": "pat@example.test", "submission": "1",
        "timestamp": ack["timestamp"], "fingerprint": "device-pat"}]


def test_responses_reach_sqlite_before_the_session_ends(make_client, host, make_participant, data_dir):
    c = make_client(flush_interval_seconds=10)
    h = host_headers_for(c)
    pat = make_participant("pat@example.test")
    session, poll = start_session(c, h, QUESTIONS)
    with join(c, pat) as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 1), 0)
    c.post("/sessions/current/end", headers=h)
    assert len(responses(data_dir, session["session_id"])) == 1


def test_the_background_flush_runs_every_interval(make_client, host, make_participant, data_dir):
    c = make_client(flush_interval_seconds=0.2)
    h = host_headers_for(c)
    pat = make_participant("pat@example.test")
    session, poll = start_session(c, h, QUESTIONS)
    with join(c, pat) as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 1), 1)
        
    def flushed():
        return (len(responses(data_dir, session["session_id"])) == 1
                and c.redis.scard("pollan:live:unflushed") == 0)
    
    deadline = time.monotonic() + 5
    while not flushed() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(responses(data_dir, session["session_id"])) == 1
    assert c.redis.scard("pollan:live:unflushed") == 0


# ---- the Redis keys ----

def test_the_live_keys_while_a_session_runs(client, host_headers, make_participant):
    pat = make_participant("pat@example.test")
    session, poll = start_session(client, host_headers, QUESTIONS)
    r = client.redis
    state = r.hgetall("pollan:live:state")
    assert state["session_id"] == str(session["session_id"])
    assert state["question_id"] == str(qid(poll, 1))
    assert state["position"] == "1" and state["total"] == "3"
    public = json.loads(r.get("pollan:live:question:public"))
    assert "correct" not in public
    assert json.loads(r.get("pollan:live:question:correct")) == [1]
    assert not r.exists("pollan:live:roster")  # no group, no roster
    with join(client, pat, "device-pat") as ws:
        receive(ws, "question")
        ack = answer(ws, qid(poll, 1), 1, "device-pat")
    stored = json.loads(r.hget(f"pollan:live:responses:{qid(poll, 1)}", "pat@example.test"))
    assert stored == {"submission": 1, "timestamp": ack["timestamp"], "fingerprint": "device-pat"}
    assert r.hget("pollan:live:devices", "device-pat") == "pat@example.test"
    assert "pat@example.test" in r.smembers("pollan:live:seen")
    assert all(k.startswith("pollan:live:") for k in r.keys("*"))


def test_the_roster_key_holds_the_groups_members(client, host_headers, make_participant):
    make_participant("a@example.test")
    g = client.post("/groups", json={"name": "G", "members": ["a@example.test"]}, headers=host_headers).json()
    start_session(client, host_headers, QUESTIONS, group_id=g["group_id"])
    assert client.redis.smembers("pollan:live:roster") == {"a@example.test"}


# ---- the roster is a copy (rule 4) ----

def test_editing_the_group_never_changes_the_running_session(client, host_headers, make_participant):
    early = make_participant("early@example.test")
    late = make_participant("late@example.test")
    g = client.post("/groups", json={"name": "G", "members": ["early@example.test"]}, headers=host_headers).json()
    start_session(client, host_headers, QUESTIONS, group_id=g["group_id"])
    client.put(f"/groups/{g['group_id']}/members", json={"members": ["late@example.test"]}, headers=host_headers)
    with join(client, late) as ws:
        assert close_code(ws) == 4403
    with join(client, early) as ws:
        assert receive(ws, "question")


# ---- when Redis fails ----

def test_an_answer_while_redis_is_down_is_unavailable(client, host_headers, make_participant):
    pat = make_participant("pat@example.test")
    _, poll = start_session(client, host_headers, QUESTIONS)
    with join(client, pat) as ws:
        receive(ws, "question")
        client.redis_server.connected = False
        err = answer(ws, qid(poll, 1), 1)
        assert err["type"] == "error" and err["code"] == "unavailable" and err["detail"]
        client.redis_server.connected = True
        assert answer(ws, qid(poll, 1), 1)["type"] == "answer_ack"  # the socket stayed open: a retry works


def test_next_while_redis_is_down_is_503_and_changes_nothing(client, host_headers, data_dir):
    session, poll = start_session(client, host_headers, QUESTIONS)
    client.redis_server.connected = False
    r = client.post("/sessions/current/next", headers=host_headers)
    assert r.status_code == 503 and r.json()["error"]
    client.redis_server.connected = True
    open_now = db_rows(data_dir, "SELECT question_id FROM session_questions WHERE session_id = ? AND closed_at IS NULL",
                       (session["session_id"],))
    assert open_now == [{"question_id": qid(poll, 1)}]
    assert client.redis.hget("pollan:live:state", "closed") in (None, "0", "false")  # reopened
    assert client.post("/sessions/current/next", headers=host_headers).json()["position"] == 2


def test_end_while_redis_is_down_is_503_and_the_session_keeps_running(client, host_headers, data_dir):
    session, _ = start_session(client, host_headers, QUESTIONS)
    client.redis_server.connected = False
    assert client.post("/sessions/current/end", headers=host_headers).status_code == 503
    client.redis_server.connected = True
    row = db_rows(data_dir, "SELECT status, end_time FROM sessions WHERE session_id = ?", (session["session_id"],))[0]
    assert row == {"status": "running", "end_time": None}
    assert client.post("/sessions/current/end", headers=host_headers).status_code == 200


# ---- starting up (spec: *Starting up*) ----

def test_a_restart_with_redis_intact_resumes_as_is(make_client, host, make_participant, data_dir):
    first = make_client(flush_interval_seconds=10)
    h = host_headers_for(first)
    pat = make_participant("pat@example.test")
    session, poll = start_session(first, h, QUESTIONS)
    with join(first, pat) as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 1), 1)  # in Redis, not yet flushed
    second = make_client(redis_server=first.redis_server, flush_interval_seconds=10)
    with join(second, pat) as ws:
        msg = receive(ws, "question")
    assert msg["session"]["session_id"] == session["session_id"]
    assert msg["question"]["question_id"] == qid(poll, 1)
    assert msg["saved"] == 1  # nothing was lost


def test_a_restart_that_lost_redis_rebuilds_from_sqlite(make_client, host, make_participant, data_dir):
    first = make_client(flush_interval_seconds=10)
    h = host_headers_for(first)
    pat = make_participant("pat@example.test")
    session, poll = start_session(first, h, QUESTIONS)
    with join(first, pat, "device-pat") as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 1), 1, "device-pat")
    first.post("/sessions/current/next", headers=h)  # flushes question 1
    with join(first, pat, "device-pat") as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 2), "never flushed", "device-pat")
    first.redis_server.connected = False  # the crash: Redis and its unflushed responses are gone

    second = make_client(flush_interval_seconds=10)  # a new, empty Redis
    h2 = host_headers_for(second)
    assert second.get("/sessions/current", headers=h2).json()["session"]["session_id"] == session["session_id"]
    with join(second, pat, "device-pat") as ws:
        msg = receive(ws, "question")
    assert msg["question"]["question_id"] == qid(poll, 2)  # the open question is rebuilt
    assert msg["saved"] is None  # the unflushed response is lost
    assert [r["question_id"] for r in responses(data_dir, session["session_id"])] == [qid(poll, 1)]
    assert second.redis.hget("pollan:live:devices", "device-pat") == "pat@example.test"  # device map rebuilt


def test_a_rebuilt_session_still_alerts_on_a_shared_device(make_client, host, make_participant):
    first = make_client(flush_interval_seconds=10)
    h = host_headers_for(first)
    a = make_participant("a@example.test")
    b = make_participant("b@example.test")
    _, poll = start_session(first, h, QUESTIONS)
    with join(first, a, "shared") as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 1), 1, "shared")
    first.post("/sessions/current/next", headers=h)
    first.redis_server.connected = False

    second = make_client(flush_interval_seconds=10)
    h2 = host_headers_for(second)
    with watch(second, h2) as host_ws:
        receive(host_ws, "results")
        with join(second, b, "shared") as ws:
            receive(ws, "question")
            answer(ws, qid(poll, 2), "hello", "shared")
        alert = receive(host_ws, "fingerprint_alert")
    assert alert["email"] == "b@example.test" and alert["also_seen_as"] == ["a@example.test"]


def test_a_rebuilt_session_keeps_its_roster(make_client, host, make_participant):
    first = make_client()
    h = host_headers_for(first)
    inside = make_participant("in@example.test")
    outside = make_participant("out@example.test")
    g = first.post("/groups", json={"name": "G", "members": ["in@example.test"]}, headers=h).json()
    start_session(first, h, QUESTIONS, group_id=g["group_id"])
    first.redis_server.connected = False

    second = make_client()
    with join(second, outside) as ws:
        assert close_code(ws) == 4403
    with join(second, inside) as ws:
        assert receive(ws, "question")


def test_startup_discards_live_keys_when_no_session_is_running(make_client, data_dir):
    server = fakeredis.FakeServer()
    leftover = fakeredis.FakeRedis(server=server, decode_responses=True)
    leftover.hset("pollan:live:state", mapping={"session_id": "999", "question_id": "1"})
    leftover.sadd("pollan:live:roster", "ghost@example.test")
    c = make_client(redis_server=server)
    assert c.redis.keys("pollan:live:*") == []


def test_startup_discards_live_keys_of_another_session_and_rebuilds(make_client, host, make_participant):
    first = make_client()
    h = host_headers_for(first)
    pat = make_participant("pat@example.test")
    session, poll = start_session(first, h, QUESTIONS)
    first.redis.hset("pollan:live:state", "session_id", "999")  # keys that belong to some other session
    first.redis.set("pollan:live:question:public", json.dumps({"prompt": "stale"}))
    second = make_client(redis_server=first.redis_server)
    assert second.redis.hget("pollan:live:state", "session_id") == str(session["session_id"])
    with join(second, pat) as ws:
        msg = receive(ws, "question")
    assert msg["question"]["prompt"] == "2+2?"


def test_alerts_already_raised_are_not_raised_again_after_a_rebuild(make_client, host, make_participant):
    first = make_client(flush_interval_seconds=10)
    h = host_headers_for(first)
    a = make_participant("a@example.test")
    b = make_participant("b@example.test")
    _, poll = start_session(first, h, QUESTIONS)
    for who in (a, b):
        with join(first, who, "shared") as ws:
            receive(ws, "question")
            answer(ws, qid(poll, 1), 1, "shared")
    first.post("/sessions/current/next", headers=h)
    first.redis_server.connected = False

    second = make_client(flush_interval_seconds=10)
    h2 = host_headers_for(second)
    with watch(second, h2) as host_ws:
        receive(host_ws, "results")
        second.post("/sessions/current/next", headers=h2)  # an event, so the host gets more messages
        for _ in range(5):
            msg = host_ws.receive_json()
            assert msg["type"] != "fingerprint_alert"
            if msg["type"] == "results" and msg["question"]["position"] == 3:
                break
