import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .security import hash_password

SCHEMA = Path(__file__).with_name("schema.sql")


def now():
    """The current time as stored in SQLite and Redis (UTC, ISO 8601)."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def connect(path=None, init=True, check_same_thread=True):
    """Open the SQLite DB with FKs on and WAL mode, creating the schema unless init=False.

    check_same_thread=False lets a connection that only one request uses at a time move between worker threads
    (FastAPI may open, use and close a request's connection on different threads).
    """
    conn = sqlite3.connect(str(path or config.DB_PATH), timeout=5, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    if init:
        conn.executescript(SCHEMA.read_text())
    return conn


def seed(conn, users_sql=None, groups_sql=None):
    """Load the fake users and groups. Returns False (doing nothing) if users already exist."""
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return False
    conn.executescript((users_sql or config.USERS_SQL).read_text())
    # the seed file holds the demo passwords in plain text; only their hashes are kept
    with conn:
        conn.executemany("UPDATE users SET hashed_pass = ? WHERE email = ?",
                         [(hash_password(row["hashed_pass"]), row["email"])
                          for row in conn.execute("SELECT email, hashed_pass FROM users").fetchall()])
    conn.executescript((groups_sql or config.GROUPS_SQL).read_text())
    return True
