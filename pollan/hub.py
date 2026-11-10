"""Wakes websocket handlers when something happens in a session (via Redis pub/sub).

One listener thread reads every session's events channel and turns each event into an asyncio wake-up
for the sockets that care about it; the sockets then read the current state themselves.
"""
import asyncio
import collections
import json
import threading
from contextlib import contextmanager

from . import keys

PUSH_PAUSE = 0.1  # coalesces bursts of events into one push


class Hub:
    def __init__(self, r):
        self.r = r
        self.hosts = collections.defaultdict(set)  # session id -> asyncio.Events of host sockets
        self.students = set()  # asyncio.Events of every student socket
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
        for ev in self.hosts.get(sid, ()):
            ev.set()
        if event != "answer":  # students only care about question changes and the end
            for ev in self.students:
                ev.set()

    @contextmanager
    def host(self, sid):
        ev = asyncio.Event()
        self.hosts[sid].add(ev)
        try:
            yield ev
        finally:
            self.hosts[sid].discard(ev)

    @contextmanager
    def student(self):
        ev = asyncio.Event()
        self.students.add(ev)
        try:
            yield ev
        finally:
            self.students.discard(ev)


async def wait_for(ev, timeout):
    """Wait for the event (or the timeout), clear it, then pause briefly so bursts coalesce."""
    try:
        await asyncio.wait_for(ev.wait(), timeout)
    except asyncio.TimeoutError:
        pass
    ev.clear()
    await asyncio.sleep(PUSH_PAUSE)
