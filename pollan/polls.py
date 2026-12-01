"""Polls: saving an uploaded markdown file as a poll with its questions, and reading or editing its questions."""
import json

from . import qtypes
from .db import now
from .errors import Conflict, Invalid, NotFound, PollanError
from .parser import ParsedQuestion, ParseError, parse_markdown

MAX_TITLE = 200
MAX_QUESTIONS = 200
MAX_PROMPT = 10_000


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
    return _save_poll(db, title, questions, creator_email)


def create_poll(db, title, questions, creator_email):
    """Save a poll made in the poll builder: a title and a list of {"prompt", "type", "options", "correct"}
    (the shape `list_questions` returns). Each question is checked by its type, like an edited one. `correct`
    may be left out where it follows from the rest (not scored, or an order question's own order).
    Returns the poll_id."""
    # The title: required, with runs of spaces squeezed to one so "A  B" and "A B" are the same poll
    if not isinstance(title, str) or not title.strip():
        raise Invalid("a poll needs a title")
    title = " ".join(title.split())
    if len(title) > MAX_TITLE:
        raise Invalid(f"the title is too long (at most {MAX_TITLE} characters)")
    if not isinstance(questions, list) or not questions:
        raise Invalid("a poll needs at least one question")
    if len(questions) > MAX_QUESTIONS:
        raise Invalid(f"a poll can have at most {MAX_QUESTIONS} questions")
    # Check every question first (numbering them from 1), so a mistake in the last one saves nothing at all
    return _save_poll(db, title, [_checked(i, q) for i, q in enumerate(questions, 1)], creator_email)


def _checked(position, raw):
    """One question of `create_poll` as a ParsedQuestion, or Invalid naming its number."""
    def bad(why):
        return Invalid(f"question {position}: {why}")
    if not isinstance(raw, dict):
        raise bad("expected an object with a prompt, type, options and correct")
    prompt, kind_name = raw.get("prompt"), raw.get("type")
    if not isinstance(prompt, str) or not prompt.strip():
        raise bad("the prompt cannot be empty")
    if len(prompt) > MAX_PROMPT:
        raise bad(f"the prompt is too long (at most {MAX_PROMPT} characters)")
    if kind_name not in qtypes.TYPES:
        raise bad(f"type must be one of {', '.join(qtypes.TYPES)}")
    kind = qtypes.get(kind_name)
    options = raw.get("options") or []
    # a client may leave `correct` out when it follows from the rest (free response, order, "not scored")
    correct = raw["correct"] if "correct" in raw else kind.default_correct(options)
    options, correct = kind.tidy(options, correct)  # trim the spaces around texts
    prompt = prompt.strip()
    try:
        kind.check(options, correct, prompt)  # the type's own rules, the same ones an edited question must pass
    except Invalid as e:
        raise bad(str(e)) from None
    return ParsedQuestion(position, prompt, kind_name, options, correct)


def _save_poll(db, title, questions, creator_email):
    """Insert a poll and its ParsedQuestions. Returns the poll_id."""
    # Both ways of making a poll (a markdown upload and the builder) end up here
    if db.execute("SELECT 1 FROM polls WHERE title = ?", (title,)).fetchone():
        raise Conflict(f"a poll titled {title!r} already exists")
    if not db.execute("SELECT 1 FROM users WHERE email = ?", (creator_email,)).fetchone():
        raise PollanError(f"unknown creator {creator_email!r}")
    with db:  # one transaction: the poll and all its questions are saved together or not at all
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
    if merged["type"] in ("frq", "fib") and "options" not in changes:
        merged["options"] = []  # these types keep nothing in `options`
    qtypes.get(merged["type"]).check(merged["options"], merged["correct"], merged["prompt"])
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
