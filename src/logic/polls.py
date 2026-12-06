"""Polls and their questions: create, edit, duplicate, delete; frozen once used (spec: *Polls*, rule 6)."""

import json

from src.errors import Conflict, NotFound
from src.logic.accounts import now_iso
from src.logic.questions import REGISTRY
from src.logic.questions.base import DefinitionError, check_text

MAX_TITLE_LENGTH = 120
MAX_PROMPT_LENGTH = 2000
MAX_QUESTIONS = 100


# ---- definitions ----

def _check_title(value):
    return check_text(value, "title", "the title", MAX_TITLE_LENGTH)


def _check_question(question):
    """(type, prompt, data) of one question. Error fields are relative to the question."""
    kind = question.get("type")
    if type(kind) is not str or kind not in REGISTRY:
        raise DefinitionError("type", f"type must be one of {', '.join(REGISTRY)}")
    prompt = check_text(question.get("prompt"), "prompt", "the prompt", MAX_PROMPT_LENGTH)
    fields = {key: value for key, value in question.items() if key not in ("type", "prompt")}
    return kind, prompt, REGISTRY[kind].validate(fields, prompt)


def validate_poll(body):
    """The checked (title, [(type, prompt, data), ...]). Raises the first error, in request order."""
    title = _check_title(body.get("title"))
    questions = body.get("questions")
    if type(questions) is not list or not 1 <= len(questions) <= MAX_QUESTIONS:
        raise DefinitionError("questions", f"questions must be a list of 1 to {MAX_QUESTIONS} questions")
    checked = []
    for i, question in enumerate(questions):
        if type(question) is not dict:
            raise DefinitionError(f"questions[{i}]", f"question {i + 1} must be an object")
        try:
            checked.append(_check_question(question))
        except DefinitionError as error:
            raise DefinitionError(
                f"questions[{i}].{error.field}", f"question {i + 1}: {error.message}") from None
    return title, checked


# ---- reading ----

def find(conn, poll_id):
    """The poll's row, or NotFound."""
    row = None
    if 0 < poll_id < 2**63:  # a bigger id cannot be bound to a query, and no poll has it
        row = conn.execute(
            "SELECT poll_id, title, created_at FROM polls WHERE poll_id = ?", (poll_id,)).fetchone()
    if row is None:
        raise NotFound("there is no such poll")
    return row


def _is_used(conn, poll_id):
    return bool(conn.execute(
        "SELECT EXISTS (SELECT 1 FROM sessions WHERE poll_id = ?)", (poll_id,)).fetchone()[0])


def questions(conn, poll_id):
    """The poll's questions in the order they are asked, as {question_id, position, type, prompt, data}.

    `data` is the type's own fields, decoded: what its class in `questions/` works on.
    """
    rows = conn.execute(
        "SELECT question_id, position, type, prompt, data FROM questions WHERE poll_id = ? ORDER BY position",
        (poll_id,))
    return [{**dict(row), "data": json.loads(row["data"])} for row in rows]


def definition(question):
    """A question from `questions` as the host writes and reads it, its type's fields beside the shared ones."""
    return {**{key: value for key, value in question.items() if key != "data"},
            **REGISTRY[question["type"]].host_view(question["data"])}


def list_polls(conn):
    rows = conn.execute(
        "SELECT p.poll_id, p.title, p.created_at, "
        "(SELECT count(*) FROM questions q WHERE q.poll_id = p.poll_id) AS question_count, "
        "EXISTS (SELECT 1 FROM sessions s WHERE s.poll_id = p.poll_id) AS used "
        "FROM polls p ORDER BY p.poll_id").fetchall()
    return [{**dict(row), "used": bool(row["used"])} for row in rows]


def get(conn, poll_id):
    """The poll as the host sees it, correct answers included."""
    poll = find(conn, poll_id)
    return {**dict(poll), "used": _is_used(conn, poll_id),
            "questions": [definition(question) for question in questions(conn, poll_id)]}


# ---- writing ----
# Each write takes the write lock before it checks anything, so nothing can change between check and write.

def _title_taken(conn, title, poll_id=None):
    """Compared here because SQLite ignores the case of ASCII letters only."""
    return any(row["poll_id"] != poll_id and row["title"].casefold() == title.casefold()
               for row in conn.execute("SELECT poll_id, title FROM polls"))


def _check_title_free(conn, title, poll_id=None):
    if _title_taken(conn, title, poll_id):
        raise Conflict("a poll with this title already exists", "title")


def _check_unused(conn, poll_id):
    if _is_used(conn, poll_id):
        raise Conflict("a session has used this poll, so it cannot be changed or deleted; duplicate it instead")


def _insert_poll(conn, title, creator):
    return conn.execute("INSERT INTO polls (title, created_at, creator) VALUES (?, ?, ?)",
                        (title, now_iso(), creator)).lastrowid


def _insert_questions(conn, poll_id, checked):
    """`checked` are (type, prompt, data), and take their positions from their order."""
    conn.executemany(
        "INSERT INTO questions (poll_id, position, type, prompt, data) VALUES (?, ?, ?, ?, ?)",
        [(poll_id, position, kind, prompt, json.dumps(data))
         for position, (kind, prompt, data) in enumerate(checked, start=1)])


def create(conn, creator, body):
    title, checked = validate_poll(body)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _check_title_free(conn, title)
        poll_id = _insert_poll(conn, title, creator)
        _insert_questions(conn, poll_id, checked)
    return get(conn, poll_id)


def replace(conn, poll_id, body):
    """Replaces the whole of an unused poll. Its questions get new ids."""
    title, checked = validate_poll(body)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        find(conn, poll_id)
        _check_unused(conn, poll_id)
        _check_title_free(conn, title, poll_id)
        conn.execute("UPDATE polls SET title = ? WHERE poll_id = ?", (title, poll_id))
        conn.execute("DELETE FROM questions WHERE poll_id = ?", (poll_id,))
        _insert_questions(conn, poll_id, checked)
    return get(conn, poll_id)


def rename(conn, poll_id, body):
    """Works on used polls too: the title is only a label."""
    title = _check_title(body.get("title"))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        find(conn, poll_id)
        _check_title_free(conn, title, poll_id)
        conn.execute("UPDATE polls SET title = ? WHERE poll_id = ?", (title, poll_id))
    return get(conn, poll_id)


def delete(conn, poll_id):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        find(conn, poll_id)
        _check_unused(conn, poll_id)
        conn.execute("DELETE FROM polls WHERE poll_id = ?", (poll_id,))  # its questions go with it


def _copy_title(conn, title):
    """The first free one of `<title> (copy)`, `<title> (copy 2)`, ..., cut to fit the title limit."""
    number = 1
    while True:
        suffix = " (copy)" if number == 1 else f" (copy {number})"
        candidate = title[:MAX_TITLE_LENGTH - len(suffix)].rstrip() + suffix
        if not _title_taken(conn, candidate):
            return candidate
        number += 1


def duplicate(conn, creator, poll_id, body):
    """A new, unused poll with the same questions. Without a title it is named after the original."""
    title = body.get("title")
    if title is not None:
        title = _check_title(title)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        original = find(conn, poll_id)
        if title is None:
            title = _copy_title(conn, original["title"])
        else:
            _check_title_free(conn, title)
        copy_id = _insert_poll(conn, title, creator)
        _insert_questions(conn, copy_id, [(q["type"], q["prompt"], q["data"]) for q in questions(conn, poll_id)])
    return get(conn, copy_id)
