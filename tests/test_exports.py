import csv
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import redis

from pollan import redisctl, stats, store
from pollan.store import PollanError
from tests.test_store import qid

ROOT = Path(__file__).resolve().parent.parent


def run_session(db, r, poll, group="CS101"):
    sid = store.start_session(db, r, poll, group)
    store.submit_answer(r, sid, qid(db, 1), "0@gmail.com", [0], 5)
    store.next_question(db, r, sid)
    store.submit_answer(r, sid, qid(db, 2), "0@gmail.com", [1], 5)
    store.submit_answer(r, sid, qid(db, 2), "1@gmail.com", [1], 6)
    store.end_session(db, r, sid)  # ended during question 2
    return sid


def test_attendance_csv(db, r, poll, tmp_path):
    sid = run_session(db, r, poll)
    path = stats.export_attendance(stats.session_summary(db, sid), tmp_path / "a.csv")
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
    rows = stats.list_sessions(db)
    assert [s["session_id"] for s in rows] == [second, first]  # newest first
    assert rows[0]["present"] == 2 and rows[0]["total"] == 5 and rows[0]["title"] == "Test question"
    paths = stats.export_session(db, first, tmp_path)  # the older one, after a newer one exists
    assert [p.name for p in paths] == [f"session_{first}.csv", f"session_{first}_attendance.csv"]
    assert all(p.exists() for p in paths)
    only = stats.export_session(db, second, tmp_path, results=False)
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
    store.start_session(db, r, poll, "CS101")  # left running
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
