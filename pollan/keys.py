"""Redis key names (all per session) and how entries inside them are encoded.

    session:{id}:state             hash   status, current_question_id, opened_at, question (JSON, no correct
                                          answers), correct (host-only), open ("1" if the session has no group)
    session:{id}:members           set    emails allowed to receive questions and answer (unused when open)
    session:{id}:q:{qid}:answers   hash   email -> JSON {"s": submission, "ts": ..., "fp": ...}
    session:{id}:dirty             set    "qid:email" entries changed since the last flush
    session:{id}:fp:{fingerprint}  set    emails seen on that device in this session
    session:{id}:alerts            list   JSON shared-device alerts, oldest first (see live.check_device)
    session:{id}:events            pubsub question_changed / answer / alert / ended

Logins live in SQLite (the tokens table), not here.
"""


def state(sid):
    return f"session:{sid}:state"


def members(sid):
    return f"session:{sid}:members"


def answers(sid, qid):
    return f"session:{sid}:q:{qid}:answers"


def all_answers(sid):
    """Glob matching the answers hash of every question of the session."""
    return f"session:{sid}:q:*:answers"


def question_of(answers_key):
    """The question id inside a key made by answers()."""
    return int(answers_key.split(":")[3])


def dirty(sid):
    return f"session:{sid}:dirty"


def dirty_entry(qid, email):
    return f"{qid}:{email}"


def parse_dirty_entry(entry):
    qid, email = entry.split(":", 1)
    return int(qid), email


def device(sid, fingerprint):
    return f"session:{sid}:fp:{fingerprint}"


def alerts(sid):
    return f"session:{sid}:alerts"


def events(sid):
    return f"session:{sid}:events"


def events_pattern():
    return "session:*:events"


def session_pattern(sid):
    """Glob matching every key of the session."""
    return f"session:{sid}:*"
