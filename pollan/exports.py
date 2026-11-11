"""Files made from a session summary: the results and attendance CSVs and the Excel workbook.

Student answers are untrusted text, so nothing written here may be run as a spreadsheet formula.
"""
import csv
import io
from pathlib import Path

import xlsxwriter

KINDS = ("results", "attendance", "xlsx")
MEDIA_TYPES = {"results": "text/csv", "attendance": "text/csv",
               "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def filename(sid, kind):
    return {"results": f"session_{sid}.csv", "attendance": f"session_{sid}_attendance.csv",
            "xlsx": f"session_{sid}.xlsx"}[kind]


# --- the tables (shared by the CSVs and the workbook) --------------------------------------

def results_table(summary):
    """(header, rows): one row per group member, one column per opened question, plus the score."""
    questions = summary["questions"]
    header = (["email", "first_name", "last_name"] + [f"Q{q['position']}" for q in questions]
              + [f"score (of {summary['graded_total']})"])
    rows = [[s["email"], s["first_name"], s["last_name"]]
            + [s["answers"].get(q["question_id"], "") for q in questions] + [s["score"]]
            for s in summary["students"]]
    return header, rows


def attendance_table(summary, with_session=True):
    """(header, rows): one row per group member, present if they answered at least one question.

    With `with_session` each row repeats the session details, so the files of several sessions can be
    combined (the workbook has them on its Summary sheet instead).
    """
    sess, asked = summary["session"], len(summary["questions"])
    header = ["email", "first_name", "last_name", "status", "questions_answered", "questions_asked"]
    rows = [[s["email"], s["first_name"], s["last_name"], "present" if s["answered"] else "absent",
             s["answered"], asked] for s in summary["students"]]
    if with_session:
        header = ["session_id", "poll", "group", "session_start"] + header
        prefix = [sess["session_id"], sess["title"], group_label(sess), sess["start_time"]]
        rows = [prefix + row for row in rows]
    return header, rows


def group_label(sess):
    return sess["group_name"] or "(open to everyone)"


ANSWER_COLUMNS = ["session_id", "question_id", "position", "prompt", "type", "user_email", "first_name",
                  "last_name", "submission", "is_correct", "timestamp", "fingerprint"]


def answers_csv(rows):
    """Every stored answer, one per row (see summary.responses): the raw export."""
    return _csv_bytes(ANSWER_COLUMNS, [[row[c] for c in ANSWER_COLUMNS] for row in rows])


# --- CSV -----------------------------------------------------------------------------------

_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _safe(value):
    """Stop spreadsheet programs from running text as a formula (CSV injection).

    A cell such as =HYPERLINK(...) would be evaluated when the CSV is opened in Excel. Text starting with
    = + - @ (or a tab/CR) gets a leading apostrophe, which Excel hides on display. Numbers are untouched.
    """
    return "'" + value if isinstance(value, str) and value.startswith(_FORMULA_STARTS) else value


def _csv_bytes(header, rows):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    for row in [header, *rows]:
        writer.writerow([_safe(v) for v in row])
    return buf.getvalue().encode()


# --- Excel workbook ------------------------------------------------------------------------

class _Sheets:
    """The workbook being built, with the cell formats and helpers every sheet uses."""

    def __init__(self, target):
        # strings_to_formulas/urls off, and every text cell through write_string: answers stay plain text
        self.wb = xlsxwriter.Workbook(target, {"strings_to_formulas": False, "strings_to_urls": False,
                                               "in_memory": True})
        self.bold = self.wb.add_format({"bold": True})
        self.head = self.wb.add_format({"bold": True, "bottom": 1})
        self.good = self.wb.add_format({"bg_color": "#C6EFCE"})
        self.wrap = self.wb.add_format({"text_wrap": True, "valign": "top"})

    @staticmethod
    def put(ws, row, col, value, fmt=None):
        if value is None or value == "":
            return
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            ws.write_string(row, col, str(value), fmt)
        else:
            ws.write_number(row, col, value, fmt)

    def table(self, ws, header, rows, top=0, widths=()):
        for c, name in enumerate(header):
            self.put(ws, top, c, name, self.head)
        for r, row in enumerate(rows, top + 1):
            for c, value in enumerate(row):
                self.put(ws, r, c, value)
        for c, w in enumerate(widths):
            ws.set_column(c, c, w)

    def summary_sheet(self, summary):
        sess, questions = summary["session"], summary["questions"]
        ws = self.wb.add_worksheet("Summary")
        info = [("Session", sess["session_id"]), ("Poll", sess["title"]), ("Group", group_label(sess)),
                ("Status", sess["status"]), ("Start", sess["start_time"]), ("End", sess["end_time"]),
                ("Questions asked", len(questions)), ("Graded questions", summary["graded_total"]),
                ("Present", summary["present"]), ("Absent", summary["total"] - summary["present"]),
                ("Group size", "" if summary["open"] else summary["total"])]
        for r, (label, value) in enumerate(info):
            self.put(ws, r, 0, label, self.bold)
            self.put(ws, r, 1, value)
        ws.set_column(0, 0, 18)
        ws.set_column(1, 1, 30)

    def results_sheet(self, summary):
        ws = self.wb.add_worksheet("Results")
        header, rows = results_table(summary)
        self.table(ws, header, rows, widths=[28, 14, 14] + [18] * len(summary["questions"]) + [14])
        ws.freeze_panes(1, 1)

    def attendance_sheet(self, summary):
        ws = self.wb.add_worksheet("Attendance")
        header, rows = attendance_table(summary, with_session=False)
        self.table(ws, header, rows, widths=[28, 14, 14, 10, 19, 15])
        ws.freeze_panes(1, 0)

    def question_sheet(self, q, students):
        ws = self.wb.add_worksheet(f"Q{q['position']}")
        ws.set_column(0, 0, 28)
        ws.set_column(1, 3, 18)
        ws.merge_range(0, 0, 0, 3, "", self.wrap)
        ws.write_string(0, 0, q["prompt"], self.wrap)
        ws.set_row(0, 30)
        self.put(ws, 1, 0, f"{q['n_answered']} answers" + ("" if q["graded"] else "; not scored"))
        row = 3
        if q["labels"] is not None:
            for c, name in enumerate(["option", "count", "correct"]):
                self.put(ws, row, c, name, self.head)
            for i, opt in enumerate(q["labels"]):
                is_good = q["graded"] and i in q["good"]
                fmt = self.good if is_good else None
                self.put(ws, row + 1 + i, 0, opt, fmt)
                self.put(ws, row + 1 + i, 1, q["counts"][i], fmt)
                self.put(ws, row + 1 + i, 2, "yes" if is_good else "", fmt)
            row += len(q["labels"]) + 2
        answered = [[s["email"], s["first_name"], s["last_name"], s["answers"][q["question_id"]]]
                    for s in students if q["question_id"] in s["answers"]]
        self.table(ws, ["email", "first_name", "last_name", "answer"], answered, top=row)
        ws.set_column(3, 3, 40)


def write_xlsx(summary, target):
    """One workbook: Summary, Results, Attendance, then a sheet per opened question (Q1, Q2, ...).

    `target` is a path or a binary file object.
    """
    sheets = _Sheets(target)
    sheets.summary_sheet(summary)
    sheets.results_sheet(summary)
    sheets.attendance_sheet(summary)
    for q in summary["questions"]:
        sheets.question_sheet(q, summary["students"])
    sheets.wb.close()


# --- entry points --------------------------------------------------------------------------

def render(summary, kind):
    """The file for `kind` (one of KINDS) as bytes."""
    if kind == "results":
        return _csv_bytes(*results_table(summary))
    if kind == "attendance":
        return _csv_bytes(*attendance_table(summary))
    if kind == "xlsx":
        buf = io.BytesIO()
        write_xlsx(summary, buf)
        return buf.getvalue()
    raise ValueError(f"unknown export {kind!r}")


def export_session(summary, out_dir, kinds=KINDS):
    """Write the chosen files for a session summary into out_dir. Returns the paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for kind in kinds:
        path = out_dir / filename(summary["session"]["session_id"], kind)
        path.write_bytes(render(summary, kind))
        paths.append(path)
    return paths
