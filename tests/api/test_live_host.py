"""The host socket: live results, tallies and the device check
(spec: *Host messages*, *Tallies*, rule 10, *Device check*)."""

import pytest

from tests.helpers import (HOST_EMAIL, HOST_PASSWORD, answer, bearer, close_code, join, login, receive,
                           receive_until, start_session, watch)

QUESTIONS = [
    {"type": "mcq", "prompt": "2+2?", "options": ["3", "4", "5"], "correct": [1]},
    {"type": "msq", "prompt": "Even?", "options": ["2", "3", "4"], "correct": [0, 2]},
    {"type": "frq", "prompt": "One word?"},
    {"type": "slider", "prompt": "Hours?", "min": 0, "max": 30, "correct": 21},
    {"type": "order", "prompt": "Fastest first", "options": ["O(1)", "O(log n)", "O(n)"]},
]


@pytest.fixture
def people(make_participant):
    """Three participants, as (email, headers)."""
    return [(e, make_participant(e, f, l)) for e, f, l in [
        ("abe@example.test", "Abe", "Adams"), ("ben@example.test", "Ben", "Brown"),
        ("cy@example.test", "Cy", "Cole")]]


@pytest.fixture
def live(client, host_headers):
    return start_session(client, host_headers, QUESTIONS)


def go_to(client, host_headers, position):
    for _ in range(position - 1):
        assert client.post("/sessions/current/next", headers=host_headers).status_code == 200


def qid(poll, position):
    return poll["questions"][position - 1]["question_id"]


def answer_all(client, poll, position, people, submissions):
    """Each participant joins from their own device and answers."""
    for (email, headers), submission in zip(people, submissions):
        with join(client, headers, fingerprint=f"device-{email}") as ws:
            receive(ws, "question")
            assert answer(ws, qid(poll, position), submission, fingerprint=f"device-{email}")["type"] == "answer_ack"


def latest_results(client, host_headers, predicate=lambda m: True):
    """Connects a fresh host socket; its first `results` reflects everything so far."""
    with watch(client, host_headers) as ws:
        return receive_until(ws, "results", predicate)


# ---- who may watch ----

def test_a_participant_cannot_watch(client, live, people):
    with watch(client, people[0][1]) as ws:
        assert close_code(ws) == 4403


def test_a_bad_token_cannot_watch(client, live):
    with watch(client, {"Authorization": "Bearer nope"}) as ws:
        assert close_code(ws) == 4401


def test_watching_with_no_session_closes_4404(client, host_headers):
    with watch(client, host_headers) as ws:
        assert close_code(ws) == 4404


# ---- the results payload ----

def test_results_on_connect(client, host_headers, live):
    session, poll = live
    msg = latest_results(client, host_headers)
    assert set(msg) == {"type", "session", "question", "connected", "people", "responded", "roster_size",
                        "shared_devices", "tally"}
    assert msg["session"] == {"session_id": session["session_id"], "title": "Live poll", "group_name": None}
    q = msg["question"]
    assert q["question_id"] == qid(poll, 1) and q["position"] == 1 and q["total"] == 5
    assert q["correct"] == [1]  # the host sees correct answers
    assert msg["connected"] == 0 and msg["responded"] == 0
    assert msg["people"] == [] and msg["roster_size"] is None and msg["shared_devices"] == []


def test_results_follow_each_response(client, host_headers, live, people):
    _, poll = live
    with watch(client, host_headers) as host:
        receive(host, "results")
        with join(client, people[0][1]) as ws:
            receive(ws, "question")
            answer(ws, qid(poll, 1), 1)
            msg = receive_until(host, "results", lambda m: m["responded"] == 1)
    assert msg["tally"]["counts"] == [0, 1, 0]


def test_connected_counts_open_participant_sockets(client, host_headers, live, people):
    with watch(client, host_headers) as host:
        receive(host, "results")
        with join(client, people[0][1], "d0") as a:
            receive(a, "question")
            with join(client, people[1][1], "d1") as b:
                receive(b, "question")
                receive_until(host, "results", lambda m: m["connected"] == 2)
            receive_until(host, "results", lambda m: m["connected"] == 1)


def test_with_no_group_people_are_those_who_connected_or_responded(client, host_headers, live, people):
    _, poll = live
    with join(client, people[1][1], "d1") as ws:  # connects, never answers
        receive(ws, "question")
    answer_all(client, poll, 1, people[:1], [1])
    msg = latest_results(client, host_headers, lambda m: len(m["people"]) == 2)
    assert msg["people"] == [
        {"email": "abe@example.test", "first_name": "Abe", "last_name": "Adams", "answered": True},
        {"email": "ben@example.test", "first_name": "Ben", "last_name": "Brown", "answered": False},
    ]
    assert msg["responded"] == 1 and msg["roster_size"] is None


def test_with_a_group_people_is_the_roster(client, host_headers, people):
    g = client.post("/groups", json={"name": "G", "members": [e for e, _ in people]}, headers=host_headers).json()
    _, poll = start_session(client, host_headers, QUESTIONS, group_id=g["group_id"])
    answer_all(client, poll, 1, people[2:], [0])
    msg = latest_results(client, host_headers, lambda m: m["responded"] == 1)
    assert msg["session"]["group_name"] == "G"
    assert msg["roster_size"] == 3
    assert [(p["email"], p["answered"]) for p in msg["people"]] == [
        ("abe@example.test", False), ("ben@example.test", False), ("cy@example.test", True)]


def test_answered_refers_to_the_open_question(client, host_headers, live, people):
    _, poll = live
    answer_all(client, poll, 1, people[:1], [1])
    go_to(client, host_headers, 2)
    msg = latest_results(client, host_headers)
    assert msg["question"]["position"] == 2
    assert msg["responded"] == 0
    assert all(p["answered"] is False for p in msg["people"])


def test_next_sends_new_results(client, host_headers, live):
    with watch(client, host_headers) as host:
        receive(host, "results")
        go_to(client, host_headers, 2)
        assert receive_until(host, "results", lambda m: m["question"]["position"] == 2)


def test_ending_sends_session_ended_to_the_host(client, host_headers, live):
    with watch(client, host_headers) as host:
        receive(host, "results")
        client.post("/sessions/current/end", headers=host_headers)
        receive(host, "session_ended")
        assert close_code(host) == 4410


# ---- tallies ----

def test_mcq_tally(client, host_headers, live, people):
    _, poll = live
    answer_all(client, poll, 1, people, [1, 1, 2])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 3)["tally"]
    assert tally == {"labels": ["3", "4", "5"], "counts": [0, 2, 1], "correct": [1],
                     "mean_credit": pytest.approx(2 / 3)}


def test_msq_tally_counts_each_ticked_option(client, host_headers, live, people):
    _, poll = live
    go_to(client, host_headers, 2)
    answer_all(client, poll, 2, people, [[0, 2], [0], [1, 2]])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 3)["tally"]
    # credits 1, 0.5 (one of two correct options) and 0 (one right and one wrong cancel out)
    assert tally == {"labels": ["2", "3", "4"], "counts": [2, 1, 2], "correct": [0, 2],
                     "mean_credit": pytest.approx(0.5)}


def test_mcq_tally_without_correct(client, host_headers, people):
    _, poll = start_session(client, host_headers, [{"type": "mcq", "prompt": "Opinion?", "options": ["Yes", "No"]}])
    answer_all(client, poll, 1, people[:1], [0])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 1)["tally"]
    assert tally == {"labels": ["Yes", "No"], "counts": [1, 0], "correct": []}  # not scored: no mean_credit


def test_frq_tally_groups_alike_answers_and_lists_the_latest(client, host_headers, live, people):
    _, poll = live
    go_to(client, host_headers, 3)
    answer_all(client, poll, 3, people, ["Blue", "  Blue ", "blue"])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 3)["tally"]
    assert tally["groups"] == [{"text": "Blue", "count": 3}]  # "Blue" is the most common spelling
    latest = tally["latest"]
    assert [x["email"] for x in latest] == ["cy@example.test", "ben@example.test", "abe@example.test"]
    assert latest[0] == {"email": "cy@example.test", "first_name": "Cy", "last_name": "Cole",
                         "text": "blue", "timestamp": latest[0]["timestamp"]}
    assert latest[1]["text"] == "Blue"  # stored trimmed


def test_frq_groups_collapse_spaces_and_show_the_most_common_spelling(client, host_headers, make_participant, live):
    _, poll = live
    go_to(client, host_headers, 3)
    who = [(f"p{i}@example.test", make_participant(f"p{i}@example.test")) for i in range(3)]
    answer_all(client, poll, 3, who, ["green tea", "Green  Tea", "green   tea"])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 3)["tally"]
    assert len(tally["groups"]) == 1
    assert tally["groups"][0]["count"] == 3
    assert tally["groups"][0]["text"].lower().split() == ["green", "tea"]


def test_slider_tally_lists_chosen_values_in_order(client, host_headers, live, people):
    _, poll = live
    go_to(client, host_headers, 4)
    answer_all(client, poll, 4, people, [21, 3, 21])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 3)["tally"]
    assert tally == {"values": [[3, 1], [21, 2]], "correct": 21, "mean_credit": pytest.approx(2 / 3)}


def test_slider_tally_without_correct(client, host_headers, people):
    _, poll = start_session(client, host_headers, [{"type": "slider", "prompt": "Rate", "min": 1, "max": 5}])
    answer_all(client, poll, 1, people[:1], [4])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 1)["tally"]
    assert tally == {"values": [[4, 1]], "correct": None}  # not scored: no mean_credit


def test_order_tally_is_the_mean_position_of_each_option(client, host_headers, live, people):
    _, poll = live
    go_to(client, host_headers, 5)
    answer_all(client, poll, 5, people[:2], [[0, 1, 2], [0, 2, 1]])
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 2)["tally"]
    # credits 1 and 1/3 (only O(1) in its place)
    assert tally == {"labels": ["O(1)", "O(log n)", "O(n)"], "mean_position": [1, 2.5, 2.5],
                     "mean_credit": pytest.approx(2 / 3)}


def test_a_replaced_response_counts_once(client, host_headers, live, people):
    _, poll = live
    with join(client, people[0][1]) as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 1), 0)
        answer(ws, qid(poll, 1), 2)
    tally = latest_results(client, host_headers, lambda m: m["responded"] == 1)["tally"]
    assert tally["counts"] == [0, 0, 1]


# ---- the device check (rule 10) ----

def test_a_second_participant_on_a_device_alerts_the_host(client, host_headers, live, people):
    _, poll = live
    (a, a_headers), (b, b_headers) = people[:2]
    with watch(client, host_headers) as host:
        receive(host, "results")
        with join(client, a_headers, "shared") as ws:
            receive(ws, "question")
            assert answer(ws, qid(poll, 1), 1, "shared")["type"] == "answer_ack"
        with join(client, b_headers, "shared") as ws:
            receive(ws, "question")
            assert answer(ws, qid(poll, 1), 1, "shared")["type"] == "answer_ack"  # alert: still accepted
        alert = receive(host, "fingerprint_alert")
    assert alert == {"type": "fingerprint_alert", "email": b, "also_seen_as": [a], "blocked": False}
    msg = latest_results(client, host_headers, lambda m: m["shared_devices"])
    assert msg["shared_devices"] == [{"emails": sorted([a, b])}]


def test_block_refuses_the_second_participant_and_closes_4403(make_client, host, people):
    c = make_client(fingerprint_policy="block")
    host_headers = bearer(login(c, HOST_EMAIL, HOST_PASSWORD).json()["token"])
    _, poll = start_session(c, host_headers, QUESTIONS)
    (a, a_headers), (b, b_headers) = people[:2]
    with watch(c, host_headers) as host:
        receive(host, "results")
        with join(c, a_headers, "shared") as ws:
            receive(ws, "question")
            assert answer(ws, qid(poll, 1), 1, "shared")["type"] == "answer_ack"
        with join(c, b_headers, "shared") as ws:
            receive(ws, "question")
            err = answer(ws, qid(poll, 1), 1, "shared")
            assert err["type"] == "error" and err["code"] == "device_blocked"
            assert close_code(ws) == 4403
        alert = receive(host, "fingerprint_alert")
    assert alert == {"type": "fingerprint_alert", "email": b, "also_seen_as": [a], "blocked": True}
    msg = latest_results(c, host_headers)
    assert msg["responded"] == 1  # the refused answer was never stored


def test_the_first_participant_keeps_their_device(client, host_headers, live, people):
    _, poll = live
    (a, a_headers), (b, b_headers) = people[:2]
    for headers in (a_headers, b_headers, a_headers):
        with join(client, headers, "shared") as ws:
            receive(ws, "question")
            answer(ws, qid(poll, 1), 1, "shared")
    msg = latest_results(client, host_headers, lambda m: m["shared_devices"])
    assert msg["shared_devices"] == [{"emails": sorted([a, b])}]


def test_one_participant_on_several_devices_raises_no_alert(client, host_headers, live, people):
    _, poll = live
    a_headers = people[0][1]
    for device in ("laptop", "phone"):
        with join(client, a_headers, device) as ws:
            receive(ws, "question")
            answer(ws, qid(poll, 1), 1, device)
    assert latest_results(client, host_headers, lambda m: m["responded"] == 1)["shared_devices"] == []


def test_the_device_check_is_per_session(client, host_headers, people):
    (a, a_headers), (b, b_headers) = people[:2]
    _, poll = start_session(client, host_headers, QUESTIONS, title="First")
    with join(client, a_headers, "shared") as ws:
        receive(ws, "question")
        answer(ws, qid(poll, 1), 1, "shared")
    client.post("/sessions/current/end", headers=host_headers)
    _, poll = start_session(client, host_headers, QUESTIONS, title="Second")
    with join(client, b_headers, "shared") as ws:
        receive(ws, "question")
        assert answer(ws, qid(poll, 1), 1, "shared")["type"] == "answer_ack"
    assert latest_results(client, host_headers, lambda m: m["responded"] == 1)["shared_devices"] == []
