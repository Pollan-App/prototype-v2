"""Copies buffered responses from Redis to SQLite (spec: *Storage*, ADR 0001).

The one SQL statement outside `logic/`: the flush makes no decisions, it only moves rows.
"""

import asyncio
import json
import logging
from contextlib import closing

from src.storage import keys
from src.storage.sqlite import connect

logger = logging.getLogger(__name__)

_UPSERT = (
    "INSERT INTO responses (session_id, question_id, email, submission, timestamp, fingerprint) "
    "VALUES (?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (session_id, question_id, email) DO UPDATE SET "
    "submission = excluded.submission, timestamp = excluded.timestamp, fingerprint = excluded.fingerprint")


def _write(db_path, rows):
    """All the rows in one transaction."""
    with closing(connect(db_path)) as conn, conn:
        conn.executemany(_UPSERT, rows)


async def flush(redis, db_path, session_id):
    """Saves every unflushed response. The caller holds the flush lock.

    The members leave the set before their responses are read, so a response replaced while this runs
    is marked again and saved next time. If anything fails they are put back, and the error is raised.
    """
    members = await redis.smembers(keys.UNFLUSHED)
    if not members:
        return
    await redis.srem(keys.UNFLUSHED, *members)
    try:
        rows = []
        for member in members:
            question_id, _, email = keys.text(member).partition(":")
            stored = await redis.hget(keys.responses(question_id), email)
            if stored is None:
                continue
            response = json.loads(stored)
            rows.append((session_id, int(question_id), email, json.dumps(response["submission"]),
                         response["timestamp"], response["fingerprint"]))
        await asyncio.to_thread(_write, db_path, rows)
    except BaseException:  # a cancelled flush has not saved them either
        await redis.sadd(keys.UNFLUSHED, *members)
        raise


async def flush_running(redis, db_path, lock):
    """Flushes the session whose live state Redis holds, if it holds one."""
    async with lock:
        session_id = await redis.hget(keys.STATE, "session_id")
        if session_id is not None:
            await flush(redis, db_path, int(session_id))


async def flush_loop(app):
    """Flushes every `flush_interval_seconds`, until cancelled. A failure is logged and tried again."""
    while True:
        await asyncio.sleep(app.state.config.flush_interval_seconds)
        try:
            await flush_running(app.state.redis, app.state.db_path, app.state.flush_lock)
        except Exception:
            logger.warning("the flush failed; it will be tried again", exc_info=True)
