"""Wakes websocket handlers when something happens in a session (via Redis pub/sub), and tracks open sockets.

One listener thread reads every session's events channel and turns each event into an asyncio wake-up for the
sockets that care about it; the sockets then read the current state themselves. Because the events go through
Redis, answers from another process (`pollan.py simulate`) wake the host's page too.

The hub also knows, for this server process, which students have a socket open in each session (the host's
"connected" count) and which sockets belong to each login (so logging out closes them).
"""
import asyncio
import collections
import json
import logging
import threading
from contextlib import contextmanager

from ..core import keys

log = logging.getLogger("pollan")

PUSH_PAUSE = 0.1  # coalesces bursts of events into one push
STUDENT_EVENTS = {"question_changed", "ended"}  # students are not woken by each other's answers


class Hub:
    def __init__(self, r):
        self.r = r
        self.hosts = collections.defaultdict(set)  # session id -> asyncio.Events of host sockets
        self.students = collections.defaultdict(set)  # session id -> asyncio.Events of student sockets
        self.connected = collections.defaultdict(collections.Counter)  # session id -> email -> open sockets
        self.sockets = collections.defaultdict(set)  # token hash -> websockets opened with that login
        self.loop = None
        self._halt = threading.Event()
        self._thread = None

    def start(self, loop):
        self.loop = loop
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()

    def stop(self):
        self._halt.set()
        if self._thread:
            self._thread.join()

    def _listen(self):
        ps = self.r.pubsub(ignore_subscribe_messages=True)
        ps.psubscribe(keys.events_pattern())
        try:
            while not self._halt.is_set():
                msg = ps.get_message(timeout=0.1)
                if not msg or msg["type"] != "pmessage":
                    continue
                try:
                    sid = int(msg["channel"].split(":")[1])
                    event = json.loads(msg["data"]).get("event")
                except (ValueError, IndexError):
                    continue
                self.loop.call_soon_threadsafe(self._wake, sid, event)
        finally:
            ps.close()

    def _wake(self, sid, event):
        self.wake_hosts(sid)
        if event in STUDENT_EVENTS:
            for ev in self.students.get(sid, ()):
                ev.set()

    def wake_hosts(self, sid):
        for ev in self.hosts.get(sid, ()):
            ev.set()

    def connected_emails(self, sid):
        return set(self.connected.get(sid, ()))

    @contextmanager
    def host(self, sid):
        ev = asyncio.Event()
        self.hosts[sid].add(ev)
        try:
            yield ev
        finally:
            self.hosts[sid].discard(ev)

    @contextmanager
    def student(self, sid, email):
        ev = asyncio.Event()
        self.students[sid].add(ev)
        self.connected[sid][email] += 1
        self.wake_hosts(sid)  # the connected count changed
        try:
            yield ev
        finally:
            self.students[sid].discard(ev)
            self.connected[sid][email] -= 1
            if self.connected[sid][email] <= 0:
                del self.connected[sid][email]
            self.wake_hosts(sid)

    @contextmanager
    def track(self, token_hash, ws):
        self.sockets[token_hash].add(ws)
        try:
            yield
        finally:
            self.sockets[token_hash].discard(ws)
            if not self.sockets[token_hash]:
                del self.sockets[token_hash]

    async def kick(self, token_hash, code=4401):
        """Close every socket opened with this login (after a logout)."""
        for ws in list(self.sockets.pop(token_hash, ())):
            try:
                await ws.close(code)
            except Exception:  # already gone
                pass


async def wait_for(ev, timeout):
    """Wait for the event (or the timeout), clear it, then pause briefly so bursts coalesce."""
    try:
        await asyncio.wait_for(ev.wait(), timeout)
    except asyncio.TimeoutError:
        pass
    ev.clear()
    await asyncio.sleep(PUSH_PAUSE)
