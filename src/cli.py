"""The command line (spec: *Command line*). Exit codes: 0 success, 1 failure, 2 bad arguments."""

import argparse
import asyncio
import getpass
import http.client
import json
import os
import random
import shutil
import signal
import socket
import sqlite3
import sys
import urllib.error
import urllib.request
from contextlib import closing, suppress
from pathlib import Path

import redis.asyncio
import uvicorn
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from src.api.app import create_app, participant_url
from src.config import load_config
from src.errors import ConfigError, Conflict, PollanError, SchemaVersionError
from src.logic import accounts, polls
from src.logic.questions import REGISTRY
from src.storage.redis import redis_answers, start_redis, stop_redis
from src.storage.sqlite import connect, init_db, wipe

SEED_DIR = Path(__file__).resolve().parents[1] / "seed"
DEMO_PASSWORD = "pollan-demo"
DEFAULT_SIMULATED = 20
MAX_SIMULATED = 30  # as many participants as seed/ holds
ANSWER_DELAY_SECONDS = (0.5, 5)
SESSION_ENDED = 4410  # the close code
SERVER_NOT_RUNNING = "server is not running"
END_TIMEOUT_SECONDS = 30  # ending a session waits for the final flush
SHUTDOWN_TIMEOUT_SECONDS = 10
# A burst (every participant answering, or fetching the next question, at once) waits for a free Redis
# connection instead of failing: a plain pool refuses the 101st with "Too many connections".
REDIS_CONNECTIONS = 100
REDIS_WAIT_SECONDS = 10  # then the caller gets `unavailable`, as when Redis is down


def _participant_count(text):
    try:
        count = int(text)
    except ValueError:
        count = 0
    if not 1 <= count <= MAX_SIMULATED:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_SIMULATED}")
    return count


def _parser():
    parser = argparse.ArgumentParser(prog="python -m src", description="Pollan, a LAN polling server.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    start = commands.add_parser("start", help="start the server, using the Redis already running on redis_port")
    start.add_argument("-r", "--start-redis", action="store_true",
                       help="run redis-server alongside the server, and stop it when the server stops")
    commands.add_parser("seed", help="load the demo data")

    reset = commands.add_parser("reset", help="delete all data")
    reset.add_argument("--yes", action="store_true", help="do not ask for confirmation")

    create_host = commands.add_parser("create-host", help="create the host account")
    create_host.add_argument("email", metavar="EMAIL")
    create_host.add_argument("--first", required=True)
    create_host.add_argument("--last", required=True)

    simulate = commands.add_parser("simulate", help="answer the running session as demo participants")
    simulate.add_argument("--participants", type=_participant_count, default=DEFAULT_SIMULATED, metavar="N")

    commands.add_parser("end-session", help="end the running session")
    commands.add_parser("end-server", help="stop the server")
    return parser


# ---- shared ----

def _data_dir():
    return Path(os.environ.get("POLLAN_DATA_DIR") or "data")


def _load_config():
    return load_config(_data_dir() / "config.toml")


def _fail(message):
    print(message, file=sys.stderr)
    return 1


def _call(config, method, path, body=None, token=None, timeout=10):
    """(status, JSON body) of a request to the server on this machine."""
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"http://127.0.0.1:{config.port}{path}", data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        response = error  # an error status still has a body
    with response:
        try:
            return response.status, json.load(response)
        except ValueError:
            return response.status, {}


def server_is_running(config):
    """Whether GET /info answers on this machine."""
    try:
        return _call(config, "GET", "/info", timeout=2)[0] == 200
    except (OSError, http.client.HTTPException):
        return False


def _refusal(action, status, body):
    return _fail(f"cannot {action}: {body.get('error') or f'the server answered {status}'}")


# ---- commands ----

def _start(args):
    # every check comes before anything is launched
    data_dir = _data_dir()
    config = _load_config()
    init_db(data_dir / "pollan.db")
    # before Redis, so a second start is told plainly; and before the app's startup, which would otherwise
    # rebuild or empty a running instance's Redis
    if server_is_running(config):
        return _fail(f"Pollan is already running on port {config.port}")
    if args.start_redis and not _port_is_free(config.redis_port):
        return _fail(f"redis_port {config.redis_port} is already in use; is Pollan already running? "
                     "To use the Redis running there, start without --start-redis")
    if not args.start_redis and not redis_answers(config.redis_port):
        return _fail(f"no Redis answers on redis_port {config.redis_port}; start one, or pass --start-redis")
    if not _port_is_free(config.port, "0.0.0.0"):
        return _fail(f"port {config.port} is already in use")

    # a Redis that Pollan did not start is left running when Pollan stops
    redis_process = start_redis(data_dir, config.redis_port) if args.start_redis else None
    try:
        served = _serve(config, data_dir)
    finally:
        if redis_process is not None:
            stop_redis(redis_process)
    return 0 if served else _fail("the server could not start")


def _port_is_free(port, address="127.0.0.1"):
    with socket.socket() as probe:
        if os.name == "nt":
            # Windows's SO_REUSEADDR would let the probe share a port in use; this makes the bind fail instead
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as Redis does: only a listener counts
        try:
            probe.bind((address, port))
        except OSError:
            return False
    return True


class _Server(uvicorn.Server):
    """Prints the address once the server accepts connections, and closes the Redis client at the end."""

    def __init__(self, uvicorn_config, config, redis_client):
        super().__init__(uvicorn_config)
        self.pollan_config = config
        self.redis_client = redis_client

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started:
            _print_address(self.pollan_config)

    async def shutdown(self, sockets=None):
        await super().shutdown(sockets=sockets)  # the final flush is part of this
        # closed from this end, so no connection is left waiting on Redis's port after it stops
        await self.redis_client.aclose()


def _print_address(config):
    if not (_data_dir() / "config.toml").exists():
        print("config.toml is missing, so the default configuration is used")
    print(f"Pollan is running on port {config.port}")
    print(f"host page: http://127.0.0.1:{config.port}/host")
    print(f"participants: {participant_url(config) or 'no network address was found'}", flush=True)


def _serve(config, data_dir):
    """Runs the app until it is told to stop. Returns whether it ever started."""
    client = redis.asyncio.Redis.from_pool(redis.asyncio.BlockingConnectionPool(
        host="127.0.0.1", port=config.redis_port, max_connections=REDIS_CONNECTIONS, timeout=REDIS_WAIT_SECONDS))
    app = create_app(config, data_dir, client)
    server = _Server(uvicorn.Config(
        app, host="0.0.0.0", port=config.port, log_level="warning",
        proxy_headers=False,  # there is no proxy, and a forwarded address must never count as loopback
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT_SECONDS), config, client)
    app.state.request_stop = lambda: setattr(server, "should_exit", True)

    def stop(signum, frame):
        server.should_exit = True

    # Uvicorn raises a signal again after shutting down, and Redis still has to be stopped then. A closed
    # terminal (SIGHUP) shuts down the same way, unless it is ignored, as under nohup.
    signals = [signal.SIGTERM]
    if hasattr(signal, "SIGHUP") and signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        signals.append(signal.SIGHUP)
    previous = {signum: signal.signal(signum, stop) for signum in signals}
    try:
        server.run()
    except KeyboardInterrupt:  # Ctrl+C, raised again once the shutdown is done
        pass
    except SystemExit:  # Uvicorn exits this way when it cannot start, for example on a taken port
        pass
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    return server.started


def _read_seed(name):
    return json.loads((SEED_DIR / name).read_text(encoding="utf-8"))


def _seed(args):
    """Loads seed/, skipping whatever already exists."""
    config = _load_config()
    db_path = _data_dir() / "pollan.db"
    init_db(db_path)
    with closing(connect(db_path)) as conn:
        created = sum(
            accounts.add_demo_participant(
                conn, person["email"], person["first_name"], person["last_name"], DEMO_PASSWORD)
            for person in _read_seed("participants.json"))
        print(f"created {created} participants (password {DEMO_PASSWORD})")
        for group in _read_seed("groups.json"):
            with suppress(Conflict):  # the name exists
                accounts.create_group(conn, group)
                print(f"created the group {group['name']}")
        host = accounts.host_email(conn)
        if host is None:
            print("no sample poll was created because there is no host; run create-host, then seed again")
            return 0
        poll = _read_seed("poll.json")
        with suppress(Conflict):  # the title exists
            polls.create(conn, host, poll)
            print(f"created the poll {poll['title']}")
    return 0


def _end_session(args):
    config = _load_config()
    if not server_is_running(config):
        return _fail(SERVER_NOT_RUNNING)
    status, body = _call(config, "POST", "/sessions/current/end", timeout=END_TIMEOUT_SECONDS)
    if status == 404:
        print("no session running")
        return 0
    if status != 200:
        return _refusal("end the session", status, body)
    print(f"ended session {body['session_id']}")
    return 0


def _end_server(args):
    config = _load_config()
    if not server_is_running(config):
        return _fail(SERVER_NOT_RUNNING)
    status, body = _call(config, "POST", "/server/stop")
    if status != 202:
        return _refusal("stop the server", status, body)
    print("the server is stopping")
    return 0


def _simulate(args):
    config = _load_config()
    if not server_is_running(config):
        return _fail(SERVER_NOT_RUNNING)

    joining = []  # (email, token, fingerprint)
    for number, person in enumerate(_read_seed("participants.json")[:args.participants], start=1):
        email = person["email"]
        status, body = _call(config, "POST", "/auth/login", {"email": email, "password": DEMO_PASSWORD})
        if status != 200:
            return _refusal(f"sign in as {email} (has seed been run?)", status, body)
        token = body["token"]
        status, body = _call(config, "GET", "/sessions/current", token=token)
        if status != 200:
            return _refusal("look up the session", status, body)
        if body["session"] is None:
            return _fail("no session is running")
        if body["session"]["allowed"]:
            joining.append((email, token, f"simulate-p{number:02d}"))
    if not joining:
        return _fail("none of these participants is in the session's group")
    if len(joining) < args.participants:
        print(f"{args.participants - len(joining)} participants are not in the session's group and stay out")

    print(f"answering as {len(joining)} participants until the session ends", flush=True)
    failures = asyncio.run(_simulate_all(config, joining))
    if failures:
        return _fail(f"{len(failures)} participants lost the session: {failures[0]}")
    print("the session ended")
    return 0


async def _simulate_all(config, joining):
    """Runs every participant to the end. Returns what went wrong for those that did not get there."""
    results = await asyncio.gather(
        *(_simulate_participant(config, *participant) for participant in joining), return_exceptions=True)
    failures = []
    for (email, _, _), result in zip(joining, results):
        if isinstance(result, (OSError, WebSocketException)):
            failures.append(f"{email}: {result}")
        elif isinstance(result, BaseException):
            raise result
    return failures


async def _simulate_participant(config, email, token, fingerprint):
    """Joins the session and answers each question. Returns when the session ends, and raises if the
    socket closes for any other reason."""
    url = f"ws://127.0.0.1:{config.port}/ws/session/current"
    pending = None
    async with ws_connect(url, proxy=None) as ws:
        try:
            await ws.send(json.dumps({"type": "auth", "token": token, "fingerprint": fingerprint}))
            while True:
                message = json.loads(await ws.recv())
                if message["type"] == "session_ended":
                    return
                if message["type"] == "question":
                    if pending is not None:
                        pending.cancel()  # the question it was for is no longer the newest
                    pending = asyncio.create_task(_answer_later(ws, message["question"], fingerprint))
                elif message["type"] == "error":
                    print(f"{email}: {message['detail']}", file=sys.stderr)
        except ConnectionClosed as closed:
            if closed.rcvd is None or closed.rcvd.code != SESSION_ENDED:
                raise
        finally:
            if pending is not None:
                pending.cancel()


async def _answer_later(ws, question, fingerprint):
    await asyncio.sleep(random.uniform(*ANSWER_DELAY_SECONDS))
    answer = {"type": "answer", "question_id": question["question_id"],
              "submission": REGISTRY[question["type"]].random_submission(question), "fingerprint": fingerprint}
    with suppress(ConnectionClosed):  # the receiving loop deals with that
        await ws.send(json.dumps(answer))


def _create_host(args):
    config = _load_config()
    db_path = _data_dir() / "pollan.db"
    init_db(db_path)
    password = getpass.getpass("Password: ")
    if getpass.getpass("Password again: ") != password:
        return _fail("the passwords do not match")
    with closing(connect(db_path)) as conn:
        account = accounts.create_host(conn, config, args.email, args.first, args.last, password)
    print(f"created the host {account.email}")
    return 0


def _reset(args):
    config = _load_config()
    if not args.yes and input("Delete all data? [y/N] ").strip() not in ("y", "yes"):
        print("nothing was deleted")
        return 0
    if server_is_running(config):
        return _fail("the server is running; stop it before resetting")
    wipe(_data_dir() / "pollan.db")
    _empty_folder(_data_dir() / "redis")
    print("all data was deleted")
    return 0


def _empty_folder(folder):
    if not folder.is_dir():
        return
    for entry in folder.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


# command -> function(args) -> exit code
_COMMANDS = {
    "start": _start,
    "seed": _seed,
    "reset": _reset,
    "create-host": _create_host,
    "simulate": _simulate,
    "end-session": _end_session,
    "end-server": _end_server,
}


def main(argv) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:  # argparse exits on bad arguments (2) and after --help (0)
        return e.code
    try:
        return _COMMANDS[args.command](args)
    except (ConfigError, SchemaVersionError, PollanError) as e:
        return _fail(str(e))
    except (OSError, sqlite3.Error) as e:
        return _fail(f"{args.command} failed: {e}")
    except (EOFError, KeyboardInterrupt):
        return _fail("cancelled")
