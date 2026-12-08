"""`start` for real, with a real redis-server: as a child process with `--start-redis`, or already running.

Opt in with `pytest -m redis`; it needs `redis-server` on the PATH (spec: *Tests*, *Command line*, ADR 0002)."""

import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx2 as httpx
import pytest
import redis

from tests.helpers import free_port, write_config

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.redis


def start_pollan(data_dir, port, *flags):
    """Runs `start` until it prints its address; returns the process and the environment it ran with."""
    env = dict(os.environ, POLLAN_DATA_DIR=str(data_dir))
    proc = subprocess.Popen([sys.executable, "-m", "src", "start", *flags], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    # read in a thread, so a `start` that hangs without printing can't block the test past its deadline
    lines = queue.Queue()
    threading.Thread(target=lambda: [*map(lines.put, proc.stdout), lines.put(None)], daemon=True).start()
    deadline = time.monotonic() + 20
    printed = ""
    while (left := deadline - time.monotonic()) > 0:
        try:
            line = lines.get(timeout=left)
        except queue.Empty:
            break
        if line is None:  # start exited
            break
        printed += line
        if f":{port}" in line:
            break
    if f":{port}" not in printed:  # it prints the address
        proc.kill()
        pytest.fail(printed)
    return proc, env


def end_server(proc, env, port):
    end = subprocess.run([sys.executable, "-m", "src", "end-server"], cwd=ROOT, env=env, timeout=20)
    assert end.returncode == 0
    assert proc.wait(timeout=20) == 0
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"http://127.0.0.1:{port}/info")


def test_start_redis_serves_and_end_server_stops_redis_too(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    port, redis_port = free_port(), free_port()
    write_config(data_dir / "config.toml", port=port, redis_port=redis_port)
    proc, env = start_pollan(data_dir, port, "--start-redis")
    try:
        assert httpx.get(f"http://127.0.0.1:{port}/info").status_code == 200
        assert (data_dir / "redis").is_dir()  # Redis keeps its data in data/redis/
        end_server(proc, env, port)
        with socket.socket() as s:
            s.bind(("127.0.0.1", redis_port))  # Redis has stopped too, so its port is free again
    finally:
        if proc.poll() is None:
            proc.kill()


def test_start_uses_a_running_redis_and_leaves_it_running(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    port, redis_port = free_port(), free_port()
    write_config(data_dir / "config.toml", port=port, redis_port=redis_port)
    external = subprocess.Popen(
        ["redis-server", "--port", str(redis_port), "--bind", "127.0.0.1", "--dir", str(tmp_path),
         "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    proc = None
    try:
        with redis.Redis(host="127.0.0.1", port=redis_port, socket_connect_timeout=1) as client:
            deadline = time.monotonic() + 10
            while True:
                try:
                    client.ping()
                    break
                except redis.ConnectionError:
                    if time.monotonic() > deadline:
                        raise
                    time.sleep(0.05)
            client.set("pollan:live:stale", "1")  # left from an earlier run: startup clears it

            proc, env = start_pollan(data_dir, port)
            assert httpx.get(f"http://127.0.0.1:{port}/info").status_code == 200
            assert not (data_dir / "redis").exists()  # the running Redis keeps its own data
            assert client.get("pollan:live:stale") is None
            end_server(proc, env, port)
            assert client.ping()  # Pollan did not start this Redis, so it leaves it running
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
        external.terminate()
        external.wait(10)
