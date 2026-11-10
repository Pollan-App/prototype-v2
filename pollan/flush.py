"""Copying answers from Redis into SQLite."""
import json

from . import keys


def _pop_dirty(r, sid):
    popped = []
    while batch := r.spop(keys.dirty(sid), 1000):
        popped.extend(batch)
    return popped


def flush(db, r, sid, full=False):
    """Upsert changed answers (or, with full=True, every answer in Redis) into SQLite. Returns the row count."""
    popped = _pop_dirty(r, sid)  # popped first: a write after this re-marks the entry dirty
    rows = []
    try:
        if full:
            pairs = [(keys.question_of(key), email)
                     for key in r.scan_iter(keys.all_answers(sid)) for email in r.hkeys(key)]
        else:
            pairs = [keys.parse_dirty_entry(e) for e in popped]
        for qid, email in pairs:
            raw = r.hget(keys.answers(sid, qid), email)
            if raw is not None:
                a = json.loads(raw)
                rows.append((sid, qid, email, a["s"], a["ts"], a["fp"]))
        with db:
            db.executemany(
                "INSERT INTO answers (session_id, question_id, user_email, submission, timestamp, fingerprint) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (session_id, question_id, user_email) DO UPDATE SET "
                "submission = excluded.submission, timestamp = excluded.timestamp, "
                "fingerprint = excluded.fingerprint", rows)
    except Exception:
        if popped:
            r.sadd(keys.dirty(sid), *popped)
        raise
    return len(rows)
