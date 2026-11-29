"""`start` for real: Redis as a child process, the app, and end-server stopping both.

Opt in with `pytest -m redis`; it needs `redis-server` on the PATH (spec: *Tests*, ADR 0002)."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2 as httpx
import pytest

from tests.helpers import free_port, write_config

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.redis


def test_start_serves_and_end_server_stops_redis_too(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    port, redis_port = free_port(), free_port()
    write_config(data_dir / "config.toml", port=port, redis_port=redis_port)
    env = dict(os.environ, POLLAN_DATA_DIR=str(data_dir))
    proc = subprocess.Popen([sys.executable, "-m", "src", "start"], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 20
        printed = ""
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            printed += line
            if f":{port}" in line:
                break
        assert f":{port}" in printed, printed  # it prints the address
        assert httpx.get(f"http://127.0.0.1:{port}/info").status_code == 200
        assert (data_dir / "redis").is_dir()  # Redis keeps its data in data/redis/

        end = subprocess.run([sys.executable, "-m", "src", "end-server"], cwd=ROOT, env=env, timeout=20)
        assert end.returncode == 0
        assert proc.wait(timeout=20) == 0
        with pytest.raises(httpx.ConnectError):
            httpx.get(f"http://127.0.0.1:{port}/info")
        with socket.socket() as s:
            s.bind(("127.0.0.1", redis_port))  # Redis has stopped too, so its port is free again
    finally:
        if proc.poll() is None:
            proc.kill()
