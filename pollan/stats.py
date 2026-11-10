"""End-of-session results, computed from SQLite only."""
import csv
import io
import json
from collections import Counter, defaultdict
from pathlib import Path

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


_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _safe(value):
    """Stop spreadsheet programs from running text as a formula (CSV injection).

    Student answers are untrusted: a cell such as =HYPERLINK(...) would be evaluated when the CSV is opened
    in Excel. Text starting with = + - @ (or a tab/CR) gets a leading apostrophe, which Excel hides on
    display. Numbers are untouched.
    """
    return "'" + value if isinstance(value, str) and value.startswith(_FORMULA_STARTS) else value


class _SafeWriter:
    """A csv.writer that neutralises formula-looking text in every row it writes."""

    def __init__(self, f):
        self._w = csv.writer(f)

    def writerow(self, row):
        self._w.writerow([_safe(v) for v in row])


def write_results_csv(summary, f):
    """One row per group member, one column per opened question, plus the score."""
    questions = summary["questions"]
    w = _SafeWriter(f)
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
    w = _SafeWriter(f)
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


def write_xlsx(summary, target):
    """One workbook: Summary, Results, Attendance, then a sheet per opened question (Q1, Q2, ...).

    `target` is a path or a binary file object. Every text cell goes through write_string, so student
    input that looks like a formula (=, +, -, @) is stored as plain text and never evaluated.
    """
    import xlsxwriter  # imported here so the CSV-only paths never need it
    sess, questions, students = summary["session"], summary["questions"], summary["students"]
    wb = xlsxwriter.Workbook(target, {"strings_to_formulas": False, "strings_to_urls": False,
                                      "in_memory": True})
    bold = wb.add_format({"bold": True})
    head = wb.add_format({"bold": True, "bottom": 1})
    good = wb.add_format({"bg_color": "#C6EFCE"})
    wrap = wb.add_format({"text_wrap": True, "valign": "top"})

    def put(ws, row, col, value, fmt=None):
        if value is None or value == "":
            return
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            ws.write_string(row, col, str(value), fmt)
        else:
            ws.write_number(row, col, value, fmt)

    def table(ws, header, rows, top=0, widths=None):
        for c, name in enumerate(header):
            put(ws, top, c, name, head)
        for r, row in enumerate(rows, top + 1):
            for c, value in enumerate(row):
                put(ws, r, c, value)
        for c, w in enumerate(widths or []):
            ws.set_column(c, c, w)
        return top + 1 + len(rows)

    ws = wb.add_worksheet("Summary")
    info = [("Session", sess["session_id"]), ("Poll", sess["title"]), ("Group", sess["group_name"]),
            ("Status", sess["status"]), ("Start", sess["start_time"]), ("End", sess["end_time"]),
            ("Questions asked", len(questions)), ("Graded questions", summary["graded_total"]),
            ("Present", summary["present"]), ("Absent", summary["total"] - summary["present"]),
            ("Group size", summary["total"])]
    for r, (label, value) in enumerate(info):
        put(ws, r, 0, label, bold)
        put(ws, r, 1, value)
    ws.set_column(0, 0, 18)
    ws.set_column(1, 1, 30)

    ws = wb.add_worksheet("Results")
    table(ws, ["email", "first_name", "last_name"] + [f"Q{q['position']}" for q in questions]
          + [f"score (of {summary['graded_total']})"],
          [[s["email"], s["first_name"], s["last_name"]]
           + [s["answers"].get(q["question_id"], "") for q in questions] + [s["score"]] for s in students],
          widths=[28, 14, 14] + [18] * len(questions) + [14])
    ws.freeze_panes(1, 1)

    ws = wb.add_worksheet("Attendance")
    # the session details live on the Summary sheet, so they are not repeated on every row here
    table(ws, ["email", "first_name", "last_name", "status", "questions_answered", "questions_asked"],
          [[s["email"], s["first_name"], s["last_name"], "present" if s["answered"] else "absent",
            s["answered"], len(questions)] for s in students],
          widths=[28, 14, 14, 10, 19, 15])
    ws.freeze_panes(1, 0)

    for q in questions:
        ws = wb.add_worksheet(f"Q{q['position']}")
        ws.set_column(0, 0, 28)
        ws.set_column(1, 3, 18)
        ws.merge_range(0, 0, 0, 3, "", wrap)
        ws.write_string(0, 0, q["prompt"], wrap)
        ws.set_row(0, 30)
        put(ws, 1, 0, f"{q['n_answered']} answers" + ("" if q["graded"] else "; not scored"))
        row = 3
        if q["labels"] is not None:
            for c, name in enumerate(["option", "count", "correct"]):
                put(ws, row, c, name, head)
            for i, opt in enumerate(q["labels"]):
                is_good = q["graded"] and i in q["good"]
                fmt = good if is_good else None
                put(ws, row + 1 + i, 0, opt, fmt)
                put(ws, row + 1 + i, 1, q["counts"][i], fmt)
                put(ws, row + 1 + i, 2, "yes" if is_good else "", fmt)
            row += len(q["labels"]) + 2
        answered = [[s["email"], s["first_name"], s["last_name"], s["answers"][q["question_id"]]]
                    for s in students if q["question_id"] in s["answers"]]
        table(ws, ["email", "first_name", "last_name", "answer"], answered, top=row)
        ws.set_column(3, 3, 40)
    wb.close()


def xlsx_bytes(summary):
    buf = io.BytesIO()
    write_xlsx(summary, buf)
    return buf.getvalue()


def list_sessions(db):
    """Every session, newest first, with how many of the group's members took part."""
    rows = db.execute(
        "SELECT s.session_id, p.title, s.group_name, s.status, s.start_time, s.end_time, "
        "(SELECT COUNT(DISTINCT a.user_email) FROM answers a WHERE a.session_id = s.session_id) AS present, "
        "(SELECT COUNT(*) FROM groups g WHERE g.group_name = s.group_name) AS total "
        "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id ORDER BY s.session_id DESC").fetchall()
    return [dict(r) for r in rows]


def export_session(db, sid, out_dir, results=True, attendance=True, xlsx=False):
    """Write the CSVs (and optionally the workbook) of any session; live ones are exported as they stand
    in SQLite. Returns the paths."""
    summary = session_summary(db, sid)
    out_dir = Path(out_dir)
    paths = []
    if results:
        paths.append(export_csv(summary, out_dir / f"session_{sid}.csv"))
    if attendance:
        paths.append(export_attendance(summary, out_dir / f"session_{sid}_attendance.csv"))
    if xlsx:
        out_dir.mkdir(parents=True, exist_ok=True)
        write_xlsx(summary, out_dir / f"session_{sid}.xlsx")
        paths.append(out_dir / f"session_{sid}.xlsx")
    return paths
