"""Polls: saving an uploaded markdown file as a poll with its questions, and reading or editing its questions."""
import json

from . import qtypes
from .db import now
from .errors import Conflict, Invalid, NotFound, PollanError
from .parser import ParseError, parse_markdown


def default_creator(db):
    row = db.execute("SELECT email FROM users WHERE role = 'host' ORDER BY email LIMIT 1").fetchone()
    if not row:
        raise PollanError("no host user in the database; run `pollan.py seed` first")
    return row["email"]


def upload_poll(db, text, creator_email):
    """Parse md text and save it as a poll with its questions. Returns the poll_id."""
    try:
        title, questions = parse_markdown(text)
    except ParseError as e:
        raise Invalid(str(e)) from None
    if db.execute("SELECT 1 FROM polls WHERE title = ?", (title,)).fetchone():
        raise Conflict(f"a poll titled {title!r} already exists")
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
        raise NotFound(f"no poll titled {title!r}")
    return row["poll_id"]


def list_polls(db):
    """Every poll with its question count, by title."""
    return [dict(x) for x in db.execute(
        "SELECT p.poll_id, p.title, (SELECT COUNT(*) FROM questions q WHERE q.poll_id = p.poll_id) AS questions "
        "FROM polls p ORDER BY p.title")]


# --- questions -----------------------------------------------------------------------------

def _question(row):
    return {"question_id": row["question_id"], "poll_id": row["poll_id"], "position": row["position"],
            "prompt": row["prompt"], "type": row["type"], "options": json.loads(row["answers"]),
            "correct": None if row["correct"] is None else json.loads(row["correct"])}


def list_questions(db, poll_id=None):
    """Every question (host view, with the correct answers), by poll and position."""
    if poll_id is None:
        rows = db.execute("SELECT * FROM questions ORDER BY poll_id, position")
    else:
        rows = db.execute("SELECT * FROM questions WHERE poll_id = ? ORDER BY position", (poll_id,))
    return [_question(r) for r in rows]


def get_question(db, qid):
    row = db.execute("SELECT * FROM questions WHERE question_id = ?", (qid,)).fetchone()
    if not row:
        raise NotFound(f"no question {qid}")
    return _question(row)


def _ensure_editable(db, q):
    """A question that has been asked is part of the record, so changing it would corrupt results."""
    asked = db.execute("SELECT 1 FROM session_questions WHERE question_id = ?", (q["question_id"],)).fetchone()
    running = db.execute("SELECT 1 FROM sessions WHERE poll_id = ? AND status = 'running'", (q["poll_id"],)).fetchone()
    if asked or running:
        raise Conflict("this question has been used in a session and cannot change")


def update_question(db, qid, changes):
    """Change a question's prompt, type, options and/or correct answer (all checked again). Returns it."""
    q = get_question(db, qid)
    _ensure_editable(db, q)
    unknown = set(changes) - {"prompt", "type", "options", "correct"}
    if unknown:
        raise Invalid(f"cannot change {', '.join(sorted(unknown))}")
    merged = {**q, **changes}
    if not isinstance(merged["prompt"], str) or not merged["prompt"].strip():
        raise Invalid("a question prompt cannot be empty")
    if merged["type"] not in qtypes.TYPES:
        raise Invalid(f"type must be one of {', '.join(qtypes.TYPES)}")
    if merged["type"] == "frq" and "options" not in changes:
        merged["options"] = []
    qtypes.get(merged["type"]).check(merged["options"], merged["correct"])
    with db:
        db.execute("UPDATE questions SET prompt = ?, type = ?, answers = ?, correct = ? WHERE question_id = ?",
                   (merged["prompt"].strip(), merged["type"], json.dumps(merged["options"] or []),
                    None if merged["correct"] is None else json.dumps(merged["correct"]), qid))
    return get_question(db, qid)


def delete_question(db, qid):
    q = get_question(db, qid)
    _ensure_editable(db, q)
    with db:
        db.execute("DELETE FROM questions WHERE question_id = ?", (qid,))
