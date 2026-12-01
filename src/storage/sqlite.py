"""SQLite connections and the schema (spec: *Storage*)."""

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

from src.errors import SchemaVersionError

SCHEMA_VERSION = 1
_SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(path):
    """A new connection with the settings every connection uses. The caller closes it."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")  # first, so the pragmas below wait for locks too
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def call(path, function, *args):
    """`function(conn, *args)` on a new connection, which is closed afterwards."""
    with closing(connect(path)) as conn:
        return function(conn, *args)


async def run(path, function, *args):
    """`call` in a worker thread, so the event loop is never blocked."""
    return await asyncio.to_thread(call, path, function, *args)


def init_db(path):
    """Creates the schema in a new or empty database, and refuses one with a different schema version."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0:
            # one transaction, so an interrupted start never leaves half a schema
            schema = _SCHEMA_PATH.read_text(encoding="utf-8")
            conn.executescript(f"BEGIN;\n{schema}\nCOMMIT;")
        elif version != SCHEMA_VERSION:
            raise SchemaVersionError(
                f"{path} has schema version {version}, but this code needs {SCHEMA_VERSION}; "
                "run `python -m src reset`")
    finally:
        conn.close()


def wipe(path):
    """Leaves an empty database with the current schema, in place: a running app may have the file open.

    The rows are deleted, and ids start again at 1. A database with another schema version has its
    tables replaced instead.
    """
    try:
        init_db(path)
        outdated = False
    except SchemaVersionError:
        outdated = True
    conn = connect(path)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")  # everything goes, so the order does not matter
        objects = conn.execute(
            "SELECT type, name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
        if outdated:
            drops = "".join(
                f'DROP {kind} "{name}";\n' for kind, name in objects if not name.startswith("sqlite_"))
            schema = _SCHEMA_PATH.read_text(encoding="utf-8")
            conn.executescript(f"BEGIN;\n{drops}{schema}\nCOMMIT;")
        else:
            with conn:  # one transaction
                for kind, name in objects:
                    if kind == "table":  # this includes sqlite_sequence
                        conn.execute(f'DELETE FROM "{name}"')
    finally:
        conn.close()
