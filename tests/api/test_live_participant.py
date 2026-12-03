"""The participant socket (spec: *Websockets*, rules 2 to 5 and 7, *Stored submissions*, *Shuffling order*)."""

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from starlette.websockets import WebSocketDisconnect

from tests.helpers import answer, close_code, db_rows, join, receive, start_session, token_of

QUESTIONS = [
    {"type": "mcq", "prompt": "2+2?", "options": ["3", "4"], "correct": [1]},
    {"type": "msq", "prompt": "Even?", "options": ["2", "3", "4"], "correct": [0, 2]},
    {"type": "frq", "prompt": "Thoughts?"},
    {"type": "slider", "prompt": "Hours?", "min": 0, "max": 30, "correct": 21},
    {"type": "order", "prompt": "Fastest first", "options": ["O(1)", "O(log n)", "O(n)", "O(n^2)"]},
]


@pytest.fixture
def pat(make_participant):
    return make_participant("pat@example.test", "Pat", "Doe")


@pytest.fixture
def live(client, host_headers):
    """A running session on QUESTIONS, with no group. Returns (session, poll)."""
    return start_session(client, host_headers, QUESTIONS)


def go_to(client, host_headers, position):
    for _ in range(position - 1):
        assert client.post("/sessions/current/next", headers=host_headers).status_code == 200


def question_id(poll, position):
    return poll["questions"][position - 1]["question_id"]


# ---- connecting ----

def test_connecting_sends_the_open_question(client, live, pat):
    session, poll = live
    with join(client, pat) as ws:
        msg = receive(ws, "question")
    assert msg["session"] == {"session_id": session["session_id"], "title": "Live poll", "group_name": None}
    assert msg["question"] == {"question_id": question_id(poll, 1), "position": 1, "total": 5,
                               "type": "mcq", "prompt": "2+2?", "options": ["3", "4"]}
    assert msg["saved"] is None


def test_correct_answers_are_never_sent_to_participants(client, host_headers, live, pat):
    for position in range(1, 6):
        with join(client, pat) as ws:
            msg = receive(ws, "question")
        assert "correct" not in msg["question"], position
        assert "correct" not in str(msg)
        if position < 5:
            go_to(client, host_headers, 2)


def test_a_late_joiner_gets_the_current_question(client, host_headers, live, pat):
    _, poll = live
    go_to(client, host_headers, 3)
    with join(client, pat) as ws:
        msg = receive(ws, "question")
    assert msg["question"]["question_id"] == question_id(poll, 3)
    assert msg["question"]["position"] == 3


def test_next_pushes_the_new_question(client, host_headers, live, pat):
    _, poll = live
    with join(client, pat) as ws:
        receive(ws, "question")
        go_to(client, host_headers, 2)
        msg = receive(ws, "question")
    assert msg["question"]["question_id"] == question_id(poll, 2)
    assert msg["saved"] is None


def test_without_a_session_the_socket_closes_4404(client, pat):
    with join(client, pat) as ws:
        assert close_code(ws) == 4404


def test_a_bad_token_closes_4401(client, live):
    with join(client, {"Authorization": "Bearer nope"}) as ws:
        assert close_code(ws) == 4401


def test_the_host_cannot_join_as_a_participant(client, host_headers, live):
    with join(client, host_headers) as ws:
        assert close_code(ws) == 4403


def test_a_participant_off_the_roster_closes_4403(client, host_headers, make_participant):
    inside = make_participant("in@example.test")
    outside = make_participant("out@example.test")
    g = client.post("/groups", json={"name": "G", "members": ["in@example.test"]}, headers=host_headers).json()
    start_session(client, host_headers, QUESTIONS, group_id=g["group_id"])
    with join(client, outside) as ws:
        assert close_code(ws) == 4403
    with join(client, inside) as ws:
        assert receive(ws, "question")["session"]["group_name"] == "G"


@pytest.mark.parametrize("first", [
    {"type": "hello"},
    {"type": "auth"},
    {"token": "x"},
    "not json",
])
def test_a_bad_first_message_closes_4400(client, live, first):
    with client.websocket_connect("/ws/session/current") as ws:
        if isinstance(first, str):
            ws.send_text(first)
        else:
            ws.send_json(first)
        assert close_code(ws) == 4400


@pytest.mark.parametrize("fingerprint", [None, ""])
def test_a_participant_without_a_fingerprint_closes_4400(client, live, pat, fingerprint):
    with client.websocket_connect("/ws/session/current") as ws:
        msg = {"type": "auth", "token": token_of(pat)}
        if fingerprint is not None:
            msg["fingerprint"] = fingerprint
        ws.send_json(msg)
        assert close_code(ws) == 4400


def test_the_token_stays_out_of_the_url(client, live, pat):
    """A token in the query string is not a way in: only the first message counts."""
    with client.websocket_connect(f"/ws/session/current?token={token_of(pat)}") as ws:
        ws.send_json({"type": "hello"})
        assert close_code(ws) == 4400


# ---- answering ----

def test_an_answer_is_acknowledged(client, live, pat):
    _, poll = live
    before = datetime.now(timezone.utc)
    with join(client, pat) as ws:
        receive(ws, "question")
        ack = answer(ws, question_id(poll, 1), 1)
    assert ack["type"] == "answer_ack"
    assert ack["question_id"] == question_id(poll, 1) and ack["submission"] == 1
    ts = datetime.strptime(ack["timestamp"], "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    assert before - timedelta(seconds=1) <= ts <= datetime.now(timezone.utc) + timedelta(seconds=1)


def test_the_client_timestamp_is_ignored(client, live, pat):
    _, poll = live
    with join(client, pat) as ws:
        receive(ws, "question")
        ws.send_json({"type": "answer", "question_id": question_id(poll, 1), "submission": 0,
                      "fingerprint": "device-1", "timestamp": "1999-01-01T00:00:00.000Z"})
        ack = receive(ws, "answer_ack")
    assert not ack["timestamp"].startswith("1999")


def test_answering_again_replaces_the_response(client, host_headers, live, pat, data_dir):
    session, poll = live
    with join(client, pat) as ws:
        receive(ws, "question")
        first = answer(ws, question_id(poll, 1), 0)
        second = answer(ws, question_id(poll, 1), 1)
    assert second["timestamp"] >= first["timestamp"]
    go_to(client, host_headers, 2)  # the flush completes before a question closes
    rows = db_rows(data_dir, "SELECT submission, timestamp FROM responses WHERE session_id = ? AND question_id = ?",
                   (session["session_id"], question_id(poll, 1)))
    assert rows == [{"submission": "1", "timestamp": second["timestamp"]}]


def test_a_reconnecting_participant_gets_their_saved_submission(client, live, pat):
    _, poll = live
    with join(client, pat) as ws:
        receive(ws, "question")
        answer(ws, question_id(poll, 1), 1)
    with join(client, pat) as ws:
        assert receive(ws, "question")["saved"] == 1


def test_an_answer_to_a_question_that_is_not_open_is_question_closed(client, host_headers, live, pat):
    _, poll = live
    with join(client, pat) as ws:
        receive(ws, "question")
        go_to(client, host_headers, 2)
        receive(ws, "question")
        err = answer(ws, question_id(poll, 1), 1)
        assert err["type"] == "error" and err["code"] == "question_closed" and err["detail"]
        assert answer(ws, question_id(poll, 2), [0])["type"] == "answer_ack"  # the socket stays open


def test_an_answer_to_an_unknown_question_is_question_closed(client, live, pat):
    with join(client, pat) as ws:
        receive(ws, "question")
        assert answer(ws, 99999, 0)["code"] == "question_closed"


# ---- submissions, per type (spec: *Stored submissions*) ----

VALID = [
    (1, 0, 0), (1, 1, 1),
    (2, [2, 0], [0, 2]), (2, [1], [1]),
    (3, "  Fine, thanks  ", "Fine, thanks"), (3, "x" * 512, "x" * 512),
    (4, 0, 0), (4, 30, 30), (4, 21, 21),
    (5, [3, 1, 0, 2], [3, 1, 0, 2]),
]


@pytest.mark.parametrize("position, submission, stored", VALID)
def test_valid_submissions_are_stored_normalized(client, host_headers, live, pat, data_dir, position, submission,
                                                 stored):
    session, poll = live
    go_to(client, host_headers, position)
    with join(client, pat) as ws:
        receive(ws, "question")
        ack = answer(ws, question_id(poll, position), submission)
    assert ack["type"] == "answer_ack", ack
    assert ack["submission"] == stored
    client.post("/sessions/current/end", headers=host_headers)
    rows = db_rows(data_dir, "SELECT submission FROM responses WHERE session_id = ?", (session["session_id"],))
    assert [json.loads(r["submission"]) for r in rows] == [stored]


INVALID = [
    (1, 2), (1, -1), (1, 1.0), (1, "1"), (1, True), (1, [1]), (1, None),
    (2, []), (2, [0, 0]), (2, [3]), (2, 0), (2, ["0"]), (2, [True]),
    (3, ""), (3, "   "), (3, "x" * 513), (3, 5), (3, None),
    (4, -1), (4, 31), (4, 1.5), (4, "21"), (4, True),
    (5, [0, 1, 2]), (5, [0, 1, 2, 2]), (5, [0, 1, 2, 4]), (5, [0, 1, 2, 3, 0]), (5, 0), (5, "0123"),
]


@pytest.mark.parametrize("position, submission", INVALID)
def test_invalid_submissions_are_refused(client, host_headers, live, pat, position, submission):
    _, poll = live
    go_to(client, host_headers, position)
    with join(client, pat) as ws:
        receive(ws, "question")
        err = answer(ws, question_id(poll, position), submission)
        assert err["type"] == "error" and err["code"] == "invalid_submission" and err["detail"]
    with join(client, pat) as ws:
        assert receive(ws, "question")["saved"] is None


def test_a_missing_submission_is_invalid(client, live, pat):
    _, poll = live
    with join(client, pat) as ws:
        receive(ws, "question")
        ws.send_json({"type": "answer", "question_id": question_id(poll, 1), "fingerprint": "device-1"})
        assert receive(ws, "error")["code"] == "invalid_submission"


# ---- order questions (spec: *Shuffling order*) ----

def test_order_options_are_shuffled_once_and_keep_their_original_index(client, host_headers, make_participant, live):
    _, poll = live
    go_to(client, host_headers, 5)
    seen = []
    for i in range(3):
        with join(client, make_participant(f"p{i}@example.test"), fingerprint=f"device-{i}") as ws:
            seen.append(receive(ws, "question")["question"]["options"])
    assert seen[0] == seen[1] == seen[2]  # the same order for everyone
    original = QUESTIONS[4]["options"]
    assert sorted(o["index"] for o in seen[0]) == [0, 1, 2, 3]
    assert all(original[o["index"]] == o["text"] for o in seen[0])
    assert [o["index"] for o in seen[0]] != [0, 1, 2, 3]  # never the correct order


# ---- leaving the session ----

def test_ending_sends_session_ended_then_closes_4410(client, host_headers, live, pat):
    with join(client, pat) as ws:
        receive(ws, "question")
        client.post("/sessions/current/end", headers=host_headers)
        receive(ws, "session_ended")
        assert close_code(ws) == 4410


def test_an_expired_token_is_refused_on_the_next_answer(client, live, pat, data_dir):
    _, poll = live
    with join(client, pat) as ws:
        receive(ws, "question")
        db = sqlite3.connect(data_dir / "pollan.db")
        db.execute("UPDATE tokens SET expires_at = '2000-01-01T00:00:00.000Z' WHERE token_hash = ?",
                   (hashlib.sha256(token_of(pat).encode()).hexdigest(),))
        db.commit()
        db.close()
        err = answer(ws, question_id(poll, 1), 1)
        assert err["type"] == "error" and err["code"] == "unauthorized"
        assert close_code(ws) == 4401


def test_a_closed_socket_raises_on_receive(client, pat):
    """Guards the helpers: close_code really sees a close."""
    with join(client, pat) as ws:
        with pytest.raises(WebSocketDisconnect):
            for _ in range(5):
                ws.receive_json()


# ---- fill in the blank (spec: *Fill in the blank*, *Stored submissions*) ----

FIB_QUESTIONS = [
    {"type": "fib", "prompt": "A ___ is LIFO; a ___ is FIFO.", "correct": [["Stack"], ["queue", "line"]]},
    {"type": "fib", "prompt": "The capital of France is ___."},  # not scored
    {"type": "frq", "prompt": "Thoughts?"},
]


@pytest.fixture
def fib_live(client, host_headers):
    return start_session(client, host_headers, FIB_QUESTIONS, title="Blanks")


def test_a_fib_question_carries_its_blanks_and_no_spellings(client, fib_live, pat):
    _, poll = fib_live
    with join(client, pat) as ws:
        msg = receive(ws, "question")
    assert msg["question"] == {"question_id": question_id(poll, 1), "position": 1, "total": 3,
                               "type": "fib", "prompt": "A ___ is LIFO; a ___ is FIFO.", "blanks": 2}
    assert "stack" not in str(msg).lower() and "queue" not in str(msg).lower()


def test_a_reconnecting_participant_gets_no_spellings_either(client, fib_live, pat):
    _, poll = fib_live
    with join(client, pat) as ws:
        receive(ws, "question")
        assert answer(ws, question_id(poll, 1), ["x", ""])["type"] == "answer_ack"
    with join(client, pat) as ws:
        msg = receive(ws, "question")
    assert msg["saved"] == ["x", ""]
    assert "correct" not in msg["question"]
    assert "stack" not in str(msg).lower() and "queue" not in str(msg).lower()


def test_an_unscored_fib_counts_its_one_blank(client, host_headers, fib_live, pat):
    go_to(client, host_headers, 2)
    with join(client, pat) as ws:
        assert receive(ws, "question")["question"]["blanks"] == 1


FIB_VALID = [
    (1, ["  stack ", "LINE"], ["stack", "LINE"]),
    (1, ["a", ""], ["a", ""]),                          # a blank may be left empty
    (1, ["", "  b "], ["", "b"]),
    (1, ["A    B", "x"], ["A    B", "x"]),              # trimmed, inner spaces kept
    (1, [" " + "x" * 128 + " ", "y"], ["x" * 128, "y"]),  # 128 after trimming
    (2, [" Paris "], ["Paris"]),
]


@pytest.mark.parametrize("position, submission, stored", FIB_VALID)
def test_valid_fib_submissions_are_stored_trimmed(client, host_headers, fib_live, pat, data_dir, position,
                                                  submission, stored):
    session, poll = fib_live
    go_to(client, host_headers, position)
    with join(client, pat) as ws:
        receive(ws, "question")
        ack = answer(ws, question_id(poll, position), submission)
    assert ack["type"] == "answer_ack", ack
    assert ack["submission"] == stored
    client.post("/sessions/current/end", headers=host_headers)
    rows = db_rows(data_dir, "SELECT submission FROM responses WHERE session_id = ?", (session["session_id"],))
    assert [json.loads(r["submission"]) for r in rows] == [stored]


FIB_INVALID = [
    (1, "stack"), (1, None), (1, {"0": "stack", "1": "queue"}), (1, 3),
    (1, []), (1, ["stack"]), (1, ["stack", "queue", "line"]),      # the wrong number of blanks
    (1, ["stack", 5]), (1, ["stack", None]), (1, ["stack", ["queue"]]),
    (1, ["", ""]), (1, ["  ", " "]),                                # every blank empty
    (1, ["x" * 129, "queue"]),
    (2, "Paris"),                                                   # a plain string, even with one blank
    (2, []), (2, ["Paris", "Lyon"]), (2, [""]),
]


@pytest.mark.parametrize("position, submission", FIB_INVALID)
def test_invalid_fib_submissions_are_refused(client, host_headers, fib_live, pat, position, submission):
    _, poll = fib_live
    go_to(client, host_headers, position)
    with join(client, pat) as ws:
        receive(ws, "question")
        err = answer(ws, question_id(poll, position), submission)
        assert err["type"] == "error" and err["code"] == "invalid_submission" and err["detail"]
    with join(client, pat) as ws:
        assert receive(ws, "question")["saved"] is None


def test_the_last_fib_submission_wins(client, host_headers, fib_live, pat, data_dir):
    session, poll = fib_live
    with join(client, pat) as ws:
        receive(ws, "question")
        answer(ws, question_id(poll, 1), ["queue", "stack"])
        answer(ws, question_id(poll, 1), ["stack", "queue"])
    with join(client, pat) as ws:
        assert receive(ws, "question")["saved"] == ["stack", "queue"]
    go_to(client, host_headers, 2)
    rows = db_rows(data_dir, "SELECT submission FROM responses WHERE session_id = ?", (session["session_id"],))
    assert [json.loads(r["submission"]) for r in rows] == [["stack", "queue"]]


def test_a_fib_that_is_no_longer_open_is_question_closed(client, host_headers, fib_live, pat):
    _, poll = fib_live
    with join(client, pat) as ws:
        receive(ws, "question")
        go_to(client, host_headers, 2)
        receive(ws, "question")
        err = answer(ws, question_id(poll, 1), ["stack", "queue"])
        assert err["type"] == "error" and err["code"] == "question_closed"
