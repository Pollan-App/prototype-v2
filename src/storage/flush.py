"""Copies buffered responses from Redis to SQLite (spec: *Storage*, ADR 0001).

The one SQL statement outside `logic/`: the flush makes no decisions, it only moves rows.
"""

import asyncio
import json
import logging

from src.storage import keys, sqlite

logger = logging.getLogger(__name__)

_UPSERT = (
    "INSERT INTO responses (session_id, question_id, email, submission, timestamp, fingerprint) "
    "VALUES (?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (session_id, question_id, email) DO UPDATE SET "
    "submission = excluded.submission, timestamp = excluded.timestamp, fingerprint = excluded.fingerprint")


def _write(conn, rows):
    """All the rows in one transaction."""
    with conn:
        conn.executemany(_UPSERT, rows)


async def flush(redis, db_path, session_id):
    """Saves every unflushed response. The caller holds the flush lock.

    The members leave the set before their responses are read, so a response replaced while this runs
    is marked again and saved next time. If anything fails they are put back, and the error is raised.
    """
    members = [keys.text(member) for member in await redis.smembers(keys.UNFLUSHED)]
    if not members:
        return
    await redis.srem(keys.UNFLUSHED, *members)
    try:
        marked = [member.partition(":")[::2] for member in members]  # (question_id, email)
        async with redis.pipeline(transaction=False) as pipe:  # one round trip for them all
            for question_id, email in marked:
                pipe.hget(keys.responses(question_id), email)
            stored = await pipe.execute()
        rows = []
        for (question_id, email), value in zip(marked, stored):
            if value is not None:
                response = json.loads(value)
                rows.append((session_id, int(question_id), email, json.dumps(response["submission"]),
                             response["timestamp"], response["fingerprint"]))
        await sqlite.run(db_path, _write, rows)
    except BaseException:  # a cancelled flush has not saved them either
        await redis.sadd(keys.UNFLUSHED, *members)
        raise


async def flush_running(redis, db_path, lock):
    """Flushes the session whose live state Redis holds, if it holds one."""
    async with lock:
        session_id = await redis.hget(keys.STATE, "session_id")
        if session_id is not None:
            await flush(redis, db_path, int(session_id))


async def flush_loop(redis, db_path, lock, interval):
    """Flushes every `interval` seconds, until cancelled. A failure is logged and tried again."""
    while True:
        await asyncio.sleep(interval)
        try:
            await flush_running(redis, db_path, lock)
        except Exception:
            logger.warning("the flush failed; it will be tried again", exc_info=True)
