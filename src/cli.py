"""The command line (spec: *Command line*). Exit codes: 0 success, 1 failure, 2 bad arguments."""

import argparse
import getpass
import http.client
import os
import shutil
import sqlite3
import sys
import urllib.request
from contextlib import closing
from pathlib import Path

from src.config import load_config
from src.errors import ConfigError, PollanError, SchemaVersionError
from src.logic import accounts
from src.storage.sqlite import connect, init_db, wipe


def _parser():
    parser = argparse.ArgumentParser(prog="python -m src", description="Pollan, a LAN polling server.")
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    commands.add_parser("start", help="start Redis and the server")
    commands.add_parser("seed", help="load the demo data")

    reset = commands.add_parser("reset", help="delete all data")
    reset.add_argument("--yes", action="store_true", help="do not ask for confirmation")

    create_host = commands.add_parser("create-host", help="create the host account")
    create_host.add_argument("email", metavar="EMAIL")
    create_host.add_argument("--first", required=True)
    create_host.add_argument("--last", required=True)

    simulate = commands.add_parser("simulate", help="answer the running session as demo participants")
    simulate.add_argument("--participants", type=int, default=20, metavar="N")

    commands.add_parser("end-session", help="end the running session")
    commands.add_parser("end-server", help="stop the server")
    return parser


def _not_built(args):
    print(f"{args.command} is not built yet", file=sys.stderr)
    return 1


# ---- shared ----

def _data_dir():
    return Path(os.environ.get("POLLAN_DATA_DIR") or "data")


def _load_config():
    return load_config(_data_dir() / "config.toml")


def _fail(message):
    print(message, file=sys.stderr)
    return 1


def server_is_running(config):
    """Whether GET /info answers on this machine."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
    try:
        with opener.open(f"http://127.0.0.1:{config.port}/info", timeout=2):
            return True
    except (OSError, http.client.HTTPException):
        return False


# ---- commands ----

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
    "start": _not_built,
    "seed": _not_built,
    "reset": _reset,
    "create-host": _create_host,
    "simulate": _not_built,
    "end-session": _not_built,
    "end-server": _not_built,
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
