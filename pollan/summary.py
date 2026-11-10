"""A session's results (scores, tallies, attendance, fingerprints), computed from SQLite only."""
import json
from collections import Counter, defaultdict

from .tally import tally


def _is_correct(question, submission):
    """True/False for graded questions, None when the question is not graded (frq, or nothing marked correct)."""
    kind, correct = question["type"], question["correct"]
    if kind == "frq" or not correct:
        return None
    picks = json.loads(submission)
    if kind == "mcq":
        return picks[0] in correct  # any of the marked options earns full credit
    if kind == "msq":
        return set(picks) == set(correct)
    return picks == correct  # slider: the exact value; order: the exact order


def _answer_text(question, submission):
    """A submission as readable text for the exports."""
    kind = question["type"]
    if kind == "frq":
        return submission
    picks = json.loads(submission)
    if kind == "slider":
        return str(picks[0])
    if kind == "order":
        return " > ".join(question["options"][i] for i in picks)
    return "; ".join(question["options"][i] for i in picks)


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
    members = db.execute(
        "SELECT g.email, u.first_name, u.last_name FROM groups g JOIN users u ON u.email = g.email "
        "WHERE g.group_name = ? ORDER BY u.last_name, u.first_name", (sess["group_name"],)).fetchall()
    answers = db.execute("SELECT * FROM answers WHERE session_id = ?", (sid,)).fetchall()

    by_question = defaultdict(dict)
    for a in answers:
        by_question[a["question_id"]][a["user_email"]] = a

    for q in questions:
        given = by_question[q["question_id"]]
        q["graded"] = q["type"] != "frq" and bool(q["correct"])
        q["n_answered"] = len(given)
        q["labels"] = q["counts"] = q["good"] = q["responses"] = None
        if q["type"] == "frq":
            q["responses"] = [(email, a["submission"]) for email, a in sorted(given.items())]
        else:
            q.update(tally(q, q["correct"], [json.loads(a["submission"]) for a in given.values()]))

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
            if _is_correct(q, a["submission"]):
                score += 1
            texts[q["question_id"]] = _answer_text(q, a["submission"])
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
        # same fingerprint under two or more different users
        "collisions": {fp: sorted(users) for fp, users in sorted(fp_users.items()) if len(users) > 1},
    }
