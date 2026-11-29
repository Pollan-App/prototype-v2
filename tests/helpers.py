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
