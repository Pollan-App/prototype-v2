"""Polls: saving an uploaded markdown file as a poll with its questions."""
import json

from .db import now
from .errors import PollanError
from .parser import parse_markdown


def default_creator(db):
    row = db.execute("SELECT email FROM users WHERE role = 'host' ORDER BY email LIMIT 1").fetchone()
    if not row:
        raise PollanError("no host user in the database; run `pollan.py seed` first")
    return row["email"]


def upload_poll(db, text, creator_email):
    """Parse md text and save it as a poll with its questions. Returns the poll_id."""
    title, questions = parse_markdown(text)
    if db.execute("SELECT 1 FROM polls WHERE title = ?", (title,)).fetchone():
        raise PollanError(f"a poll titled {title!r} already exists")
    if not db.execute("SELECT 1 FROM users WHERE email = ?", (creator_email,)).fetchone():
        raise PollanError(f"unknown creator {creator_email!r}")
    with db:
        poll_id = db.execute(
            "INSERT INTO polls (title, created_at, creator_email) VALUES (?, ?, ?)",
            (title, now(), creator_email),
        ).lastrowid
        db.executemany(
            "INSERT INTO questions (poll_id, position, prompt, type, answers, correct) VALUES (?, ?, ?, ?, ?, ?)",
            [
                (poll_id, q.position, q.prompt, q.type, json.dumps(q.options),
                 None if q.correct is None else json.dumps(q.correct))
                for q in questions
            ],
        )
    return poll_id


def poll_id_by_title(db, title):
    row = db.execute("SELECT poll_id FROM polls WHERE title = ?", (title,)).fetchone()
    if not row:
        raise PollanError(f"no poll titled {title!r}")
    return row["poll_id"]


def list_polls(db):
    """Every poll with its question count, by title."""
    return [dict(x) for x in db.execute(
        "SELECT p.poll_id, p.title, (SELECT COUNT(*) FROM questions q WHERE q.poll_id = p.poll_id) AS questions "
        "FROM polls p ORDER BY p.title")]
