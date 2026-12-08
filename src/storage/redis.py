"""The redis-server child process that `start --start-redis` runs, and the check for one already
running (spec: *Storage*, *Command line*, ADR 0002)."""

import subprocess
import time
from pathlib import Path

import redis

from src.errors import Unavailable

START_TIMEOUT_SECONDS = 30  # a Pi may take a while to load a large append-only file
STOP_TIMEOUT_SECONDS = 10


def start_redis(data_dir, port):
    """Starts redis-server on this machine only, with its data in `<data_dir>/redis/`, and waits until
    it answers PING. Returns the process, which the caller stops with `stop_redis`.

    It gets its own session, so Ctrl+C in the terminal does not stop it before the final flush.
    """
    folder = (Path(data_dir) / "redis").resolve()
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "redis.log"
    command = [
        "redis-server", "--port", str(port), "--bind", "127.0.0.1", "--dir", str(folder),
        "--appendonly", "yes", "--appendfsync", "everysec", "--save", "", "--logfile", str(log)]
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
    except FileNotFoundError:
        raise Unavailable("redis-server was not found; install it and make sure it is on the PATH") from None
    try:
        _wait_for_ping(process, port, log)
    except BaseException:  # Ctrl+C while waiting must not leave it running
        stop_redis(process)
        raise
    return process


def redis_answers(port):
    """Whether a Redis on this machine answers PING on `port`. One that is listening but still loading its data is
    waited for, up to START_TIMEOUT_SECONDS, as `start_redis` waits for its own; one that isn't listening is not."""
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    with redis.Redis(host="127.0.0.1", port=port, socket_timeout=1, socket_connect_timeout=1, retry=None) as client:
        while True:
            try:
                return bool(client.ping())
            except redis.BusyLoadingError:
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.05)
            except redis.RedisError:
                return False


def _wait_for_ping(process, port, log):
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    with redis.Redis(host="127.0.0.1", port=port, socket_timeout=1, socket_connect_timeout=1, retry=None) as client:
        while process.poll() is None and time.monotonic() < deadline:
            try:
                client.ping()
                return
            except redis.RedisError:  # not listening yet, or still loading its data
                time.sleep(0.05)
    raise Unavailable(f"redis-server did not start; see {log}")


def stop_redis(process):
    """Asks Redis to shut down, which saves its append-only file, and kills it if it does not."""
    process.terminate()
    try:
        process.wait(STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
