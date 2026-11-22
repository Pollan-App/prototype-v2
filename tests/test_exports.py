import csv
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import redis

from pollan.core import exports, live, redisctl, sessions, summary as summaries
from pollan.core.errors import PollanError
from tests.test_store import qid

ROOT = Path(__file__).resolve().parent.parent


def run_session(db, r, poll, group="CS101"):
    sid = sessions.start_session(db, r, poll, group)
    live.submit_answer(r, sid, qid(db, 1), "0@gmail.com", [0], 5)
    sessions.next_question(db, r, sid)
    live.submit_answer(r, sid, qid(db, 2), "0@gmail.com", [1], 5)
    live.submit_answer(r, sid, qid(db, 2), "1@gmail.com", [1], 6)
    sessions.end_session(db, r, sid)  # ended during question 2
    return sid


def test_attendance_csv(db, r, poll, tmp_path):
    sid = run_session(db, r, poll)
    [path] = exports.export_session(summaries.session_summary(db, sid), tmp_path, ["attendance"])
    rows = list(csv.DictReader(path.open()))
    assert len(rows) == 5
    by = {x["email"]: x for x in rows}
    assert by["0@gmail.com"]["status"] == "present" and by["0@gmail.com"]["questions_answered"] == "2"
    assert by["1@gmail.com"]["status"] == "present" and by["1@gmail.com"]["questions_answered"] == "1"
    assert by["4@gmail.com"]["status"] == "absent" and by["4@gmail.com"]["questions_answered"] == "0"
    assert {x["questions_asked"] for x in rows} == {"2"}  # only the 2 opened questions count
    assert {x["session_id"] for x in rows} == {str(sid)} and {x["group"] for x in rows} == {"CS101"}
    assert by["0@gmail.com"]["poll"] == "Test question" and by["0@gmail.com"]["session_start"]


def test_list_sessions_and_export_any_session(db, r, poll, tmp_path):
    first = run_session(db, r, poll)
    second = run_session(db, r, poll)  # same group, same poll, later
    rows = sessions.list_sessions(db)
    assert [s["session_id"] for s in rows] == [second, first]  # newest first
    assert rows[0]["present"] == 2 and rows[0]["total"] == 5 and rows[0]["title"] == "Test question"
    paths = exports.export_session(summaries.session_summary(db, first), tmp_path, ["results", "attendance"])  # the older one, after a newer one exists
    assert [p.name for p in paths] == [f"session_{first}.csv", f"session_{first}_attendance.csv"]
    assert all(p.exists() for p in paths)
    only = exports.export_session(summaries.session_summary(db, second), tmp_path, ["attendance"])
    assert [p.name for p in only] == [f"session_{second}_attendance.csv"]


def test_cli_sessions_and_export(db_path, db, r, poll, tmp_path):
    sid = run_session(db, r, poll)
    db.close()

    def cli(*args):
        return subprocess.run([sys.executable, str(ROOT / "pollan.py"), "--db", str(db_path), *args],
                              capture_output=True, text=True, cwd=ROOT)

    listed = cli("sessions")
    assert listed.returncode == 0 and "CS101" in listed.stdout and "Test question" in listed.stdout
    out = cli("export", str(sid), "--out-dir", str(tmp_path), "--attendance")
    assert out.returncode == 0 and (tmp_path / f"session_{sid}_attendance.csv").exists()
    assert not (tmp_path / f"session_{sid}.csv").exists()
    assert cli("export", "99", "--out-dir", str(tmp_path)).returncode == 1


# --- init / close against a real server (skipped if none is installed) -----------------------

needs_server = pytest.mark.skipif(not (shutil.which("redis-server") or shutil.which("valkey-server")),
                                  reason="no redis-server / valkey-server installed")


@needs_server
def test_init_and_close_keep_data_with_aof(tmp_path):
    url = "redis://127.0.0.1:6391/0"
    assert not redisctl.is_up(url), "port 6391 is in use"
    try:
        assert "started" in redisctl.init(url, tmp_path)
        r = redis.Redis.from_url(url, decode_responses=True)
        assert r.config_get("appendonly")["appendonly"] == "yes"
        r.set("k", "v")
        assert "already running" in redisctl.init(url, tmp_path)
        assert "stopped" in redisctl.close(url)
        assert not redisctl.is_up(url)
        assert "no server" in redisctl.close(url)
        redisctl.init(url, tmp_path)  # restart: the append-only file brings the key back
        assert redis.Redis.from_url(url, decode_responses=True).get("k") == "v"
    finally:
        if redisctl.is_up(url):
            redisctl.close(url)


def test_init_close_refuse_remote_hosts():
    with pytest.raises(PollanError, match="not this machine"):
        redisctl.init("redis://10.0.0.5:6379/0")
    with pytest.raises(PollanError, match="not this machine"):
        redisctl.close("redis://10.0.0.5:6379/0")


def test_cli_close_refuses_while_a_session_runs(db_path, db, r, poll):
    sessions.start_session(db, r, poll, "CS101")  # left running
    db.close()
    done = subprocess.run([sys.executable, str(ROOT / "pollan.py"), "--db", str(db_path),
                           "--redis-url", "redis://127.0.0.1:6392/0", "close"],
                          capture_output=True, text=True, cwd=ROOT)
    assert done.returncode == 1 and "still running" in done.stderr


def run_cli(db_path, *args, input=None):
    return subprocess.run([sys.executable, str(ROOT / "pollan.py"), "--db", str(db_path), *args],
                          capture_output=True, text=True, cwd=ROOT, input=input)


@needs_server
def test_nuke_deletes_sqlite_and_redis_data(tmp_path, monkeypatch):
    db_path = tmp_path / "nuke.db"
    url = "redis://127.0.0.1:6393/0"
    monkeypatch.setenv("POLLAN_REDIS_DIR", str(tmp_path / "rd"))
    assert not redisctl.is_up(url), "port 6393 is in use"
    try:
        redisctl.init(url, tmp_path / "rd")
        assert run_cli(db_path, "--redis-url", url, "seed").returncode == 0
        redis.Redis.from_url(url).set("k", "v")
        assert db_path.exists()
        # anything but "nuke" cancels and deletes nothing
        assert "cancelled" in run_cli(db_path, "--redis-url", url, "nuke", input="no\n").stdout
        assert db_path.exists() and redisctl.is_up(url)
        done = run_cli(db_path, "--redis-url", url, "nuke", "--yes")
        assert done.returncode == 0, done.stderr
        assert not list(tmp_path.glob("nuke.db*")) and not (tmp_path / "rd").exists()
        assert not redisctl.is_up(url)
    finally:
        if redisctl.is_up(url):
            redisctl.close(url)


def test_nuke_without_a_terminal_cancels_and_refuses_remote_hosts(db_path, db):
    db.close()
    done = run_cli(db_path, "--redis-url", "redis://127.0.0.1:6394/0", "nuke", input="")
    assert done.returncode == 0 and "cancelled" in done.stdout and db_path.exists()
    done = run_cli(db_path, "--redis-url", "redis://10.0.0.5:6379/0", "nuke", "--yes")
    assert done.returncode == 1 and "not this machine" in done.stderr and db_path.exists()


def test_xlsx_workbook(db, r, poll, tmp_path):
    from openpyxl import load_workbook
    sid = run_session(db, r, poll)
    paths = exports.export_session(summaries.session_summary(db, sid), tmp_path, ["xlsx"])
    assert [p.name for p in paths] == [f"session_{sid}.xlsx"]
    wb = load_workbook(paths[0])
    assert wb.sheetnames == ["Summary", "Results", "Attendance", "Q1", "Q2"]
    results = list(wb["Results"].values)
    assert results[0][:3] == ("email", "first_name", "last_name")
    assert len(results) == 1 + 5  # CS101 has five members
    attendance = list(wb["Attendance"].values)
    assert attendance[0] == ("email", "first_name", "last_name", "status", "questions_answered", "questions_asked")
    assert {row[0]: row[3] for row in attendance[1:]}["0@gmail.com"] == "present"
    q2 = [row for row in wb["Q2"].values if row[0] is not None]
    assert any(row[:2] == ("email", "first_name") for row in q2)


def test_xlsx_never_stores_formulas(db, r, poll, tmp_path):
    from openpyxl import load_workbook
    sid = sessions.start_session(db, r, poll, "CS101")
    for _ in range(4):
        sessions.next_question(db, r, sid)  # up to question 5, the free-response one
    live.submit_answer(r, sid, qid(db, 5), "0@gmail.com", "=HYPERLINK(\"http://x\",\"hi\")", 5)
    sessions.end_session(db, r, sid)
    path = tmp_path / "f.xlsx"
    exports.write_xlsx(summaries.session_summary(db, sid), path)
    cells = [c for ws in load_workbook(path) for row in ws.iter_rows() for c in row if c.value]
    assert not any(c.data_type == "f" for c in cells)
    assert any(c.value == '=HYPERLINK("http://x","hi")' for c in cells)


def test_cli_export_xlsx_only(db_path, db, r, poll, tmp_path):
    sid = run_session(db, r, poll)
    db.close()

    def cli(*args):
        return subprocess.run([sys.executable, str(ROOT / "pollan.py"), "--db", str(db_path), *args],
                              capture_output=True, text=True, cwd=ROOT)

    out = cli("export", str(sid), "--out-dir", str(tmp_path), "--xlsx")
    assert out.returncode == 0
    assert (tmp_path / f"session_{sid}.xlsx").exists()
    assert not (tmp_path / f"session_{sid}.csv").exists()


def test_xlsx_session_with_nothing_asked(db, r, poll, tmp_path):
    from openpyxl import load_workbook
    sid = sessions.start_session(db, r, poll, "CS101")
    sessions.end_session(db, r, sid)
    path = tmp_path / "e.xlsx"
    exports.write_xlsx(summaries.session_summary(db, sid), path)
    assert load_workbook(path).sheetnames[:3] == ["Summary", "Results", "Attendance"]


def test_csv_neutralises_formulas(db, r, poll, tmp_path):
    sid = sessions.start_session(db, r, poll, "CS101")
    for _ in range(4):
        sessions.next_question(db, r, sid)
    evil = ['=HYPERLINK("http://x","hi")', "+1", "-5", "@SUM(A1)"]
    for i, text in enumerate(evil):
        live.submit_answer(r, sid, qid(db, 5), f"{i}@gmail.com", text, 5)
    sessions.end_session(db, r, sid)
    summary = summaries.session_summary(db, sid)
    rows = list(csv.DictReader(exports.render(summary, "results").decode().splitlines()))
    by_email = {row["email"]: row["Q5"] for row in rows}
    assert [by_email[f"{i}@gmail.com"] for i in range(4)] == ["'" + t for t in evil]
    assert all(row["score (of 4)"].isdigit() for row in rows)  # numbers are not prefixed
