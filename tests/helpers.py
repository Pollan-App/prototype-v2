"""Helpers the tests share."""

import socket

HOST_EMAIL = "host@example.test"
HOST_PASSWORD = "host-password"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return repr(v)


def write_config(path, **overrides):
    """Write a config.toml. Keys like participation__mode go in [participation].
    The ports default to free ones, so a Pollan running on this machine is never touched."""
    top = {"port": free_port(), "redis_port": free_port()}
    section = {}
    for key, value in overrides.items():
        if key.startswith("participation__"):
            section[key.split("__", 1)[1]] = value
        else:
            top[key] = value
    lines = [f"{k} = {toml_value(v)}" for k, v in top.items()]
    if section:
        lines.append("[participation]")
        lines += [f"{k} = {toml_value(v)}" for k, v in section.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def register(client, email="ann@example.test", password="password1", first_name="Ann", last_name="Lee"):
    return client.post("/auth/register", json={
        "email": email, "password": password, "first_name": first_name, "last_name": last_name})


def login(client, email, password):
    return client.post("/auth/login", json={"email": email, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def assert_error(response, status, field=None):
    """Every error has the shape {"error": message, "field": name}, `field` only when one input is at fault."""
    assert response.status_code == status, response.text
    body = response.json()
    assert isinstance(body.get("error"), str) and body["error"]
    assert set(body) <= {"error", "field"}
    if field is not None:
        assert body.get("field") == field, body
    return body


def contains_key(obj, needle):
    if isinstance(obj, dict):
        return any(needle in k or contains_key(v, needle) for k, v in obj.items())
    if isinstance(obj, list):
        return any(contains_key(v, needle) for v in obj)
    return False


# ---- sessions and websockets ----

def token_of(headers):
    return headers["Authorization"].removeprefix("Bearer ")


def start_session(client, host_headers, questions, group_id=None, title="Live poll"):
    """Creates a poll and starts a session on it. Returns (session, poll)."""
    poll = client.post("/polls", json={"title": title, "questions": questions}, headers=host_headers)
    assert poll.status_code == 201, poll.text
    s = client.post("/sessions", json={"poll_id": poll.json()["poll_id"], "group_id": group_id}, headers=host_headers)
    assert s.status_code == 201, s.text
    return s.json(), poll.json()


def join(client, headers, fingerprint="device-1"):
    """Opens the participant socket and authenticates. Use as a context manager."""
    ws = client.websocket_connect("/ws/session/current")
    session = ws.__enter__()
    session.send_json({"type": "auth", "token": token_of(headers), "fingerprint": fingerprint})
    return _Joined(ws, session)


def watch(client, host_headers):
    """Opens the host socket and authenticates. Use as a context manager."""
    ws = client.websocket_connect("/ws/session/current/host")
    session = ws.__enter__()
    session.send_json({"type": "auth", "token": token_of(host_headers)})
    return _Joined(ws, session)


class _Joined:
    def __init__(self, cm, session):
        self.cm, self.session = cm, session

    def __enter__(self):
        return self.session

    def __exit__(self, *exc):
        return self.cm.__exit__(*exc)


def receive(ws, type_, limit=50):
    """Reads messages until one of this type arrives, and returns it."""
    for _ in range(limit):
        msg = ws.receive_json()
        if msg["type"] == type_:
            return msg
    raise AssertionError(f"no {type_!r} message in {limit} messages")


def receive_until(ws, type_, predicate, limit=50):
    """Reads messages until one of this type satisfies the predicate, and returns it."""
    for _ in range(limit):
        msg = ws.receive_json()
        if msg["type"] == type_ and predicate(msg):
            return msg
    raise AssertionError(f"no matching {type_!r} message in {limit} messages")


def answer(ws, question_id, submission, fingerprint="device-1"):
    ws.send_json({"type": "answer", "question_id": question_id, "submission": submission,
                  "fingerprint": fingerprint})
    msg = ws.receive_json()
    assert msg["type"] in ("answer_ack", "error"), msg
    return msg


def close_code(ws):
    """Reads until the server closes the socket, and returns the close code."""
    from starlette.websockets import WebSocketDisconnect
    try:
        for _ in range(50):
            ws.receive_json()
    except WebSocketDisconnect as e:
        return e.code
    raise AssertionError("the socket stayed open")


def db_rows(data_dir, sql, params=()):
    import sqlite3
    db = sqlite3.connect(data_dir / "pollan.db")
    db.row_factory = sqlite3.Row
    rows = [dict(r) for r in db.execute(sql, params).fetchall()]
    db.close()
    return rows
