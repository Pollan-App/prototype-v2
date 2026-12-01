import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .security import hash_password

SCHEMA = Path(__file__).with_name("schema.sql")


def now():
    """The current time as stored in SQLite and Redis (UTC, ISO 8601)."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def connect(path=None, init=True):
    """Open the SQLite DB with FKs on and WAL mode, creating the schema unless init=False."""
    conn = sqlite3.connect(str(path or config.DB_PATH), timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    if init:
        conn.executescript(SCHEMA.read_text())
        _migrate(conn)
    return conn


def _migrate(conn):
    """Bring a database made by an older version up to date, keeping its polls, sessions and answers.

    The schema is only created where it is missing, so an old `questions` table keeps its old CHECK on `type`
    and would refuse a fill-in-the-blank question. SQLite cannot change a CHECK in place, so the table is
    rebuilt the way its documentation prescribes: copy into a new table, drop the old one, rename.
    """
    def stale():
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'questions'").fetchone()
        return row is not None and "'fib'" not in row["sql"]

    if not stale():
        return
    # Take the new definition of `questions` straight from schema.sql so it is never written down twice
    ddl = re.search(r"CREATE TABLE IF NOT EXISTS questions \(.*?\n\);", SCHEMA.read_text(), re.S).group(0)
    ddl = ddl.replace("IF NOT EXISTS questions", "questions_rebuilt")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")  # must be off while the parent table is swapped; it is a no-op inside a transaction
    try:
        conn.execute("BEGIN IMMEDIATE")
        if stale():  # another connection may have done it while this one waited for the lock
            # steps: remember the id counter, create the new table, copy the rows, drop the old one, rename
            counter = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'questions'").fetchone()
            conn.execute(ddl)
            cols = "question_id, poll_id, position, prompt, type, answers, correct"
            conn.execute(f"INSERT INTO questions_rebuilt ({cols}) SELECT {cols} FROM questions")
            conn.execute("DROP TABLE questions")
            conn.execute("ALTER TABLE questions_rebuilt RENAME TO questions")
            if counter:  # dropping a table forgets its AUTOINCREMENT counter: keep ids from being reused
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'questions'")
                conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('questions', ?)", (counter[0],))
            if conn.execute("PRAGMA foreign_key_check").fetchall():
                raise sqlite3.IntegrityError("the questions table could not be rebuilt without breaking a link")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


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
