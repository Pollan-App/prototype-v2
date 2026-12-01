"""A session's results (scores, tallies, attendance, fingerprints), computed from SQLite only."""
import json
from collections import Counter, defaultdict

from . import qtypes
from .live import answer_counts


def session_summary(db, sid):
    sess = db.execute(
        "SELECT s.*, p.title FROM sessions s JOIN polls p ON p.poll_id = s.poll_id WHERE s.session_id = ?",
        (sid,)).fetchone()
    if not sess:
        raise ValueError(f"no session {sid}")
    # only questions that were actually opened count (the host may end early)
    questions = []
    for row in db.execute(
            "SELECT q.* FROM questions q JOIN session_questions sq ON sq.question_id = q.question_id "
            "WHERE sq.session_id = ? ORDER BY q.position", (sid,)):
        questions.append({"question_id": row["question_id"], "position": row["position"],
                          "prompt": row["prompt"], "type": row["type"],
                          "options": json.loads(row["answers"]),
                          "correct": None if row["correct"] is None else json.loads(row["correct"])})
    if sess["group_name"] is None:  # an open session: whoever answered is the roster, nobody is absent
        members = db.execute(
            "SELECT DISTINCT u.email, u.first_name, u.last_name FROM answers a JOIN users u ON u.email = a.user_email "
            "WHERE a.session_id = ? ORDER BY u.last_name, u.first_name", (sid,)).fetchall()
    else:
        members = db.execute(
            "SELECT g.email, u.first_name, u.last_name FROM groups g JOIN users u ON u.email = g.email "
            "WHERE g.group_name = ? ORDER BY u.last_name, u.first_name", (sess["group_name"],)).fetchall()
    answers = db.execute("SELECT * FROM answers WHERE session_id = ?", (sid,)).fetchall()

    by_question = defaultdict(dict)
    for a in answers:
        by_question[a["question_id"]][a["user_email"]] = a

    for q in questions:
        given = by_question[q["question_id"]]
        kind = qtypes.get(q["type"])
        q["graded"] = kind.graded(q)
        q["n_answered"] = len(given)
        q["labels"] = q["counts"] = q["good"] = q["responses"] = q["answer_counts"] = q["marks"] = None
        bars = kind.tally(q, q["correct"], [a["submission"] for a in given.values()])
        if bars is not None:
            q.update(bars)
        # Written answers (free response, fill in the blank) are also listed as text, sorted by email, with a
        # right/wrong mark for each when the question is scored (`marks`); the host page draws all of it.
        if kind.lists_answers:  # written answers: shown as a list of answers, and a word cloud
            shown = {email: kind.text(q, a["submission"]) for email, a in sorted(given.items())}
            q["responses"] = list(shown.items())
            q["answer_counts"] = answer_counts(shown.values())
            if q["graded"]:
                q["marks"] = {email: kind.is_correct(q, a["submission"]) for email, a in given.items()}

    students = []
    fp_users = defaultdict(set)
    for m in members:
        score, answered, fps, texts = 0, 0, Counter(), {}
        for q in questions:
            a = by_question[q["question_id"]].get(m["email"])
            if a is None:
                continue
            answered += 1
            if a["fingerprint"] is not None:
                fps[a["fingerprint"]] += 1
                fp_users[a["fingerprint"]].add(m["email"])
            kind = qtypes.get(q["type"])
            if q["graded"] and kind.is_correct(q, a["submission"]):
                score += 1
            texts[q["question_id"]] = kind.text(q, a["submission"])
        students.append({"email": m["email"], "first_name": m["first_name"], "last_name": m["last_name"],
                         "name": f"{m['first_name']} {m['last_name']}",
                         "answered": answered, "score": score, "fingerprints": dict(fps), "answers": texts})

    present = [s for s in students if s["answered"]]
    return {
        "session": dict(sess),
        "questions": questions,
        "students": students,
        "graded_total": sum(q["graded"] for q in questions),
        "present": len(present),
        "total": len(students),
        "absent": [s for s in students if not s["answered"]],
        "open": sess["group_name"] is None,
        # same fingerprint under two or more different users
        "collisions": {fp: sorted(users) for fp, users in sorted(fp_users.items()) if len(users) > 1},
        # one user answering from two or more devices
        "multiple_devices": {s["email"]: sorted(s["fingerprints"]) for s in students if len(s["fingerprints"]) > 1},
    }


def responses(db, session_id=None, question_id=None):
    """Stored answers, one dict per answer, for a session and/or a question (each row names its session).

    `submission` is readable text (option names, not indexes) and `is_correct` is None when not graded.
    """
    where, args = [], []
    if session_id is not None:
        where.append("a.session_id = ?"); args.append(session_id)
    if question_id is not None:
        where.append("a.question_id = ?"); args.append(question_id)
    rows = db.execute(
        "SELECT a.*, q.position, q.prompt, q.type, q.answers, q.correct, u.first_name, u.last_name "
        "FROM answers a JOIN questions q ON q.question_id = a.question_id JOIN users u ON u.email = a.user_email "
        f"WHERE {' AND '.join(where) or '1'} ORDER BY a.session_id, q.position, a.timestamp", args).fetchall()
    out = []
    for row in rows:
        q = {"type": row["type"], "options": json.loads(row["answers"]),
             "correct": None if row["correct"] is None else json.loads(row["correct"])}
        kind = qtypes.get(row["type"])
        out.append({"session_id": row["session_id"], "question_id": row["question_id"], "position": row["position"],
                    "prompt": row["prompt"], "type": row["type"], "user_email": row["user_email"],
                    "first_name": row["first_name"], "last_name": row["last_name"],
                    "submission": kind.text(q, row["submission"]),
                    "is_correct": kind.is_correct(q, row["submission"]) if kind.graded(q) else None,
                    "timestamp": row["timestamp"], "fingerprint": row["fingerprint"]})
    return out
