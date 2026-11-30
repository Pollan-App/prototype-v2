"""What a session's stored responses add up to: the summary, attendance, scores, the shared devices and
the CSV files (spec: *Rules* 8 to 10, *Results*, *CSV files*).

Everything is read from SQLite and computed on demand, so a running session shows what has been saved so far.
"""

import csv
import io
import json
import re
from collections import Counter
from contextlib import contextmanager

from src.errors import Conflict, NotFound
from src.logic import accounts, polls
from src.logic.questions import REGISTRY

_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", re.ASCII)
_PERSON = ("email", "first_name", "last_name")


# ---- reading ----

@contextmanager
def _snapshot(conn):
    """One read transaction, so a flush that happens meanwhile is seen entirely or not at all."""
    conn.execute("BEGIN")
    try:
        yield
    finally:
        conn.rollback()


def _session(conn, session_id):
    """The session's row, with its group's name, its poll's title and its question total."""
    row = None
    if 0 < session_id < 2**63:  # a bigger id cannot be bound to a query, and no session has it
        row = conn.execute(
            "SELECT s.session_id, s.poll_id, p.title, s.group_id, g.name AS group_name, s.status, "
            "s.start_time, s.end_time, s.participation_mode, s.participation_min_fraction, "
            "(SELECT count(*) FROM questions q WHERE q.poll_id = s.poll_id) AS question_total "
            "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id "
            "LEFT JOIN groups g ON g.group_id = s.group_id WHERE s.session_id = ?", (session_id,)).fetchone()
    if row is None:
        raise NotFound("there is no such session")
    return row


def _responded(conn, session_id):
    """{email: how many questions they have a stored response to}."""
    return Counter(dict(conn.execute(
        "SELECT email, count(*) FROM responses WHERE session_id = ? GROUP BY email", (session_id,)).fetchall()))


def _responses(conn, session_id):
    """The stored responses, oldest first, each with its submission decoded."""
    rows = conn.execute(
        "SELECT question_id, email, submission, timestamp, fingerprint FROM responses "
        "WHERE session_id = ? ORDER BY timestamp, email", (session_id,))
    return [{**dict(row), "submission": json.loads(row["submission"])} for row in rows]


def _roster(conn, session_id):
    """The emails on the session's roster; empty for a session with no group."""
    return {row["email"] for row in conn.execute(
        "SELECT email FROM session_members WHERE session_id = ?", (session_id,))}


def _people(conn, emails):
    """{email: {email, first_name, last_name}} for these accounts, in the order people are listed."""
    rows = conn.execute("SELECT email, first_name, last_name FROM accounts ORDER BY email")
    return {person["email"]: person for person in accounts.sort_people(
        [dict(row) for row in rows if row["email"] in emails])}


def _questions(conn, poll_id):
    """The poll's questions in order, each with its type's data apart from what every question has."""
    shared = ("question_id", "position", "type", "prompt")
    return [{**{key: question[key] for key in shared},
             "data": {key: value for key, value in question.items() if key not in shared}}
            for question in polls.get(conn, poll_id)["questions"]]


# ---- the rules ----

def _present(session, responded):
    """The emails of those present, under the rule the session copied when it started.

    With no group there is no roster, and everyone who responded is present.
    """
    if session["group_id"] is None or session["participation_mode"] == "any":
        return set(responded)
    return {email for email, count in responded.items()
            if count / session["question_total"] >= session["participation_min_fraction"]}


def present_count(conn, session_id):
    """How many participants are present."""
    return len(_present(_session(conn, session_id), _responded(conn, session_id)))


def _attendance(conn, session):
    """Everyone on the roster or with a response, with `status` and how many questions they responded to."""
    responded = _responded(conn, session["session_id"])
    present = _present(session, responded)
    people = _people(conn, _roster(conn, session["session_id"]) | set(responded))
    return [{**person, "status": "present" if email in present else "absent", "responded": responded[email]}
            for email, person in people.items()]


def _grade(question, response):
    """Whether the response is correct, or None if its question is not scored."""
    if not REGISTRY[question["type"]].is_scored(question["data"]):
        return None
    return REGISTRY[question["type"]].grade(question["data"], response["submission"])


def _scores(conn, session, questions, responses):
    """{scored_total, participants}, or None if the poll has no scored questions."""
    scored = {q["question_id"]: q for q in questions if REGISTRY[q["type"]].is_scored(q["data"])}
    if not scored:
        return None
    score = Counter(r["email"] for r in responses
                    if r["question_id"] in scored and _grade(scored[r["question_id"]], r))
    listed = _roster(conn, session["session_id"]) | {r["email"] for r in responses}
    return {"scored_total": len(scored),
            "participants": [{**person, "score": score[email]}
                             for email, person in _people(conn, listed).items()]}


def _shared_devices(responses):
    """Each device two or more participants' responses came from. The fingerprint itself is left out."""
    devices = {}
    for response in responses:
        if response["fingerprint"]:
            devices.setdefault(response["fingerprint"], []).append(response["email"])
    shared = [{"emails": sorted(set(emails)), "responses": len(emails)} for emails in devices.values()]
    return sorted((device for device in shared if len(device["emails"]) > 1), key=lambda d: d["emails"])


# ---- the summary ----

def summary(conn, session_id):
    """Everything about a session, as `GET /sessions/{id}/summary` returns it."""
    with _snapshot(conn):
        session = _session(conn, session_id)
        questions = _questions(conn, session["poll_id"])
        responses = _responses(conn, session_id)
        opened = {row["question_id"] for row in conn.execute(
            "SELECT question_id FROM session_questions WHERE session_id = ?", (session_id,))}
        attendance = _attendance(conn, session)
        scores = _scores(conn, session, questions, responses)
        people = _people(conn, {r["email"] for r in responses})

    asked = []
    for question in questions:
        answers = [{**people[r["email"]], "submission": r["submission"], "timestamp": r["timestamp"]}
                   for r in responses if r["question_id"] == question["question_id"]]
        asked.append({
            "question_id": question["question_id"], "position": question["position"], "type": question["type"],
            "prompt": question["prompt"], "opened": question["question_id"] in opened,
            "responded": len(answers), "tally": REGISTRY[question["type"]].tally(question["data"], answers)})

    info = {key: session[key] for key in (
        "session_id", "title", "group_id", "group_name", "status", "start_time", "end_time")}
    info["rule"] = {"mode": session["participation_mode"], "min_fraction": session["participation_min_fraction"]}
    return {
        "session": info,
        "questions": asked,
        "attendance": {
            "question_total": session["question_total"],
            "present": [{key: p[key] for key in (*_PERSON, "responded")}
                        for p in attendance if p["status"] == "present"],
            "absent": [{key: p[key] for key in _PERSON} for p in attendance if p["status"] == "absent"]},
        "scores": scores,
        "shared_devices": _shared_devices(responses),
    }


# ---- the CSV files ----
# Each returns (file name, content).

def slug(title):
    """The title as it appears in a file name."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "poll"


def _cell(value):
    """The value as text that a spreadsheet will not run as a formula. A number stays a number."""
    text = str(value)
    if text.startswith(("=", "+", "-", "@")) and not _NUMBER.fullmatch(text):
        return f"'{text}"
    return text


def _file(session, kind, header, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([_cell(value) for value in row] for row in rows)
    name = f"pollan-{session['session_id']}-{slug(session['title'])}-{kind}.csv"
    return name, out.getvalue().encode("utf-8-sig")


def results_csv(conn, session_id):
    """One row per response, by question and then by person."""
    with _snapshot(conn):
        session = _session(conn, session_id)
        questions = _questions(conn, session["poll_id"])
        responses = _responses(conn, session_id)
        people = _people(conn, {r["email"] for r in responses})

    rows = []
    for question in questions:  # already by position
        answers = {r["email"]: r for r in responses if r["question_id"] == question["question_id"]}
        for email, person in people.items():  # already sorted
            if email not in answers:
                continue
            response = answers[email]
            correct = _grade(question, response)
            rows.append([
                session_id, question["position"], question["type"], question["prompt"],
                *(person[key] for key in _PERSON),
                REGISTRY[question["type"]].readable(question["data"], response["submission"]),
                "" if correct is None else "yes" if correct else "no",
                response["timestamp"]])
    return _file(session, "results", [
        "session_id", "position", "type", "prompt", *_PERSON, "response", "correct", "timestamp"], rows)


def attendance_csv(conn, session_id):
    """One row per participant on the roster or with a response."""
    with _snapshot(conn):
        session = _session(conn, session_id)
        attendance = _attendance(conn, session)
    header = [*_PERSON, "status", "responded"]
    rows = [[*(p[key] for key in header), session["question_total"]] for p in attendance]
    return _file(session, "attendance", [*header, "question_total"], rows)


def scores_csv(conn, session_id):
    """One row per participant in the summary's scores."""
    with _snapshot(conn):
        session = _session(conn, session_id)
        scores = _scores(conn, session, _questions(conn, session["poll_id"]), _responses(conn, session_id))
    if scores is None:
        raise Conflict("this poll has no scored questions")
    header = [*_PERSON, "score"]
    rows = [[*(p[key] for key in header), scores["scored_total"]] for p in scores["participants"]]
    return _file(session, "scores", [*header, "scored_total"], rows)
