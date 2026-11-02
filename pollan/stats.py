"""End-of-session results, computed from SQLite only."""
import csv
import io
import json
from collections import Counter, defaultdict
from pathlib import Path


def _is_correct(question, submission):
    """True/False for graded questions, None when the question is not graded (frq, or nothing marked correct)."""
    if question["type"] != "mcq" or not question["correct"]:
        return None
    return set(json.loads(submission)) == set(question["correct"])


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
        q["graded"] = q["type"] == "mcq" and bool(q["correct"])
        q["n_answered"] = len(given)
        q["counts"] = None
        q["responses"] = None
        if q["type"] == "mcq":
            counts = [0] * len(q["options"])
            for a in given.values():
                for i in json.loads(a["submission"]):
                    counts[i] += 1
            q["counts"] = counts
        else:
            q["responses"] = [(email, a["submission"]) for email, a in sorted(given.items())]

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
            texts[q["question_id"]] = (
                "; ".join(q["options"][i] for i in json.loads(a["submission"]))
                if q["type"] == "mcq" else a["submission"])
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


def write_results_csv(summary, f):
    """One row per group member, one column per opened question, plus the score."""
    questions = summary["questions"]
    w = csv.writer(f)
    w.writerow(["email", "first_name", "last_name"] + [f"Q{q['position']}" for q in questions]
               + [f"score (of {summary['graded_total']})"])
    for s in summary["students"]:
        w.writerow([s["email"], s["first_name"], s["last_name"]]
                   + [s["answers"].get(q["question_id"], "") for q in questions] + [s["score"]])


def write_attendance_csv(summary, f):
    """One row per group member: present if they answered at least one question.

    Each row repeats the session details so the files of several sessions can be combined.
    """
    sess, asked = summary["session"], len(summary["questions"])
    w = csv.writer(f)
    w.writerow(["session_id", "poll", "group", "session_start", "email", "first_name", "last_name",
                "status", "questions_answered", "questions_asked"])
    for s in summary["students"]:
        w.writerow([sess["session_id"], sess["title"], sess["group_name"], sess["start_time"], s["email"],
                    s["first_name"], s["last_name"], "present" if s["answered"] else "absent",
                    s["answered"], asked])


WRITERS = {"results": write_results_csv, "attendance": write_attendance_csv}


def csv_text(summary, kind):
    buf = io.StringIO(newline="")
    WRITERS[kind](summary, buf)
    return buf.getvalue()


def _export(summary, kind, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        WRITERS[kind](summary, f)
    return path


def export_csv(summary, path):
    return _export(summary, "results", path)


def export_attendance(summary, path):
    return _export(summary, "attendance", path)


def list_sessions(db):
    """Every session, newest first, with how many of the group's members took part."""
    rows = db.execute(
        "SELECT s.session_id, p.title, s.group_name, s.status, s.start_time, s.end_time, "
        "(SELECT COUNT(DISTINCT a.user_email) FROM answers a WHERE a.session_id = s.session_id) AS present, "
        "(SELECT COUNT(*) FROM groups g WHERE g.group_name = s.group_name) AS total "
        "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id ORDER BY s.session_id DESC").fetchall()
    return [dict(r) for r in rows]


def export_session(db, sid, out_dir, results=True, attendance=True):
    """Write the CSVs of any session (live ones are exported as they stand in SQLite). Returns the paths."""
    summary = session_summary(db, sid)
    out_dir = Path(out_dir)
    paths = []
    if results:
        paths.append(export_csv(summary, out_dir / f"session_{sid}.csv"))
    if attendance:
        paths.append(export_attendance(summary, out_dir / f"session_{sid}_attendance.csv"))
    return paths
