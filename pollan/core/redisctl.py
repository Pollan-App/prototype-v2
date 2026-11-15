"""Start and stop a local Redis (or Valkey) server with the append-only file on."""
import shutil
import subprocess
import time
from urllib.parse import urlparse

import redis

from . import config
from .errors import PollanError

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _host_port(url):
    u = urlparse(url)
    return u.hostname or "localhost", u.port or 6379


def require_local(url):
    host, port = _host_port(url)
    if host not in LOCAL_HOSTS:
        raise PollanError(f"{host} is not this machine; init/close only manage a local server")
    return host, port


def is_up(url):
    try:
        return redis.Redis.from_url(url, socket_connect_timeout=1).ping()
    except redis.exceptions.RedisError:
        return False


def _wait(url, up, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if is_up(url) == up:
            return True
        time.sleep(0.1)
    return False


def init(url=None, data_dir=None):
    """Start the server in the background. Returns a message describing what happened."""
    url = url or config.REDIS_URL
    data_dir = data_dir or config.REDIS_DIR
    host, port = require_local(url)
    if is_up(url):
        aof = redis.Redis.from_url(url, decode_responses=True).config_get("appendonly").get("appendonly")
        note = "" if aof == "yes" else (" WARNING: it is running without the append-only file, so a crash can "
                                         "lose answers; run `pollan.py close` then `pollan.py init`.")
        return f"a server is already running on port {port}.{note}"
    binary = shutil.which("redis-server") or shutil.which("valkey-server")
    if not binary:
        raise PollanError("no redis-server or valkey-server found on PATH; install one first")
    data_dir.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(
        [binary, "--port", str(port), "--bind", "127.0.0.1", "--dir", str(data_dir),
         "--appendonly", "yes", "--appendfsync", "everysec", "--save", "",
         "--daemonize", "yes", "--logfile", str(data_dir / "redis.log"), "--pidfile", str(data_dir / "redis.pid")],
        capture_output=True, text=True)
    if done.returncode != 0:
        raise PollanError(f"{binary} failed to start: {done.stderr.strip() or done.stdout.strip()}")
    if not _wait(url, True):
        raise PollanError(f"the server did not answer on port {port}; see {data_dir / 'redis.log'}")
    return f"started {binary} on port {port} (append-only file on, data in {data_dir})"


def close(url=None):
    """Shut the server down (the append-only file is flushed first). Returns a message."""
    url = url or config.REDIS_URL
    _, port = require_local(url)
    if not is_up(url):
        return f"no server is running on port {port}"
    try:
        redis.Redis.from_url(url).shutdown()
    except redis.exceptions.ConnectionError:
        pass  # the server drops the connection as it exits
    if not _wait(url, False):
        raise PollanError(f"the server on port {port} did not shut down")
    return f"stopped the server on port {port}"


def nuke(url=None, data_dir=None):
    """Empty the server, stop it and delete its data directory. Returns a message."""
    url = url or config.REDIS_URL
    data_dir = data_dir or config.REDIS_DIR
    require_local(url)
    if is_up(url):
        redis.Redis.from_url(url).flushall()  # also wipes a server started by hand with another data dir
        close(url)
    if data_dir.exists():
        shutil.rmtree(data_dir)
    return f"emptied and stopped Redis, deleted {data_dir}"
