"""Shared fixtures. The seams used here are listed in the spec, under *Tests*."""

import getpass
import threading
import time
from types import SimpleNamespace

import fakeredis
import pytest
import uvicorn
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.cli import main as cli_main
from src.config import load_config
from tests.helpers import HOST_EMAIL, HOST_PASSWORD, bearer, login, register, write_config


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setenv("POLLAN_DATA_DIR", str(d))
    return d


@pytest.fixture
def make_client(data_dir):
    """make_client(**config) -> a TestClient with the app started (startup has run).

    Each client gets its own fake Redis server unless `redis_server` is passed, so a second
    client on the same server is a restart with Redis intact, and on a new one a restart
    that lost Redis. `c.redis_server.connected = False` makes Redis fail; `c.redis` is a
    synchronous client on the same server, for looking at the pollan:live:* keys."""
    clients = []

    def make(client_addr=("testclient", 50000), redis_server=None, **overrides):
        config = load_config(write_config(data_dir / "config.toml", **overrides))
        server = redis_server or fakeredis.FakeServer()
        app = create_app(config, data_dir, fakeredis.FakeAsyncRedis(server=server))
        c = TestClient(app, client=client_addr)
        c.__enter__()
        c.redis_server = server
        c.redis = fakeredis.FakeRedis(server=server, decode_responses=True)
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.redis_server.connected = True
        c.__exit__(None, None, None)


@pytest.fixture
def client(make_client):
    return make_client()


@pytest.fixture
def run_cli(data_dir, monkeypatch, capsys):
    """run_cli(*argv, passwords=[...], inputs=[...]) -> (exit_code, stdout, stderr)."""

    def run(*argv, passwords=(), inputs=()):
        pw, ans = iter(passwords), iter(inputs)
        monkeypatch.setattr(getpass, "getpass", lambda prompt="": next(pw))
        monkeypatch.setattr("builtins.input", lambda prompt="": (print(prompt, end=""), next(ans))[1])
        capsys.readouterr()
        try:
            code = cli_main(list(argv))
        except SystemExit as e:  # argparse exits on bad arguments
            code = e.code
        out = capsys.readouterr()
        return code, out.out, out.err

    return run


@pytest.fixture
def host(client, run_cli):
    """Creates the host with the CLI. Depends on `client`, so the database exists first."""
    code, _, err = run_cli("create-host", HOST_EMAIL, "--first", "Hana", "--last", "Host",
                           passwords=[HOST_PASSWORD, HOST_PASSWORD])
    assert code == 0, err
    return {"email": HOST_EMAIL, "password": HOST_PASSWORD}


@pytest.fixture
def host_headers(host, client):
    """The Authorization header of the signed-in host."""
    r = login(client, HOST_EMAIL, HOST_PASSWORD)
    assert r.status_code == 200, r.text
    return bearer(r.json()["token"])


@pytest.fixture
def make_participant(client):
    """make_participant(email, first_name, last_name) -> the participant's Authorization header."""

    def make(email, first_name="Pat", last_name="Doe"):
        r = register(client, email=email, first_name=first_name, last_name=last_name)
        assert r.status_code == 201, r.text
        return bearer(r.json()["token"])

    return make


@pytest.fixture
def live_server(data_dir):
    """live_server(**config) -> a real server on 127.0.0.1:<port>, run by uvicorn in a thread, with a fake Redis.

    It writes config.toml, so the CLI (end-session, end-server, simulate, reset) finds this server.
    POST /server/stop calls app.state.request_stop, which here tells uvicorn to exit (spec: *Tests*).
    The handle has: url, port, config, thread, stopped(timeout), and redis (a sync client on its Redis)."""
    handles = []

    def start(**overrides):
        config = load_config(write_config(data_dir / "config.toml", **overrides))
        server = fakeredis.FakeServer()
        app = create_app(config, data_dir, fakeredis.FakeAsyncRedis(server=server))
        uv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=config.port, log_level="warning"))
        app.state.request_stop = lambda: setattr(uv, "should_exit", True)
        thread = threading.Thread(target=uv.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not uv.started and time.monotonic() < deadline:
            time.sleep(0.02)
        assert uv.started, "the test server did not start"

        def stopped(timeout=10):
            thread.join(timeout)
            return not thread.is_alive()

        handle = SimpleNamespace(url=f"http://127.0.0.1:{config.port}", port=config.port, config=config,
                                 thread=thread, uvicorn=uv, stopped=stopped,
                                 redis=fakeredis.FakeRedis(server=server, decode_responses=True))
        handles.append(handle)
        return handle

    yield start
    for h in handles:
        h.uvicorn.should_exit = True
        h.thread.join(10)
