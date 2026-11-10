"""Redis key names (all per session) and how entries inside them are encoded.

    session:{id}:state             hash   status, current_question_id, opened_at, question (JSON, no correct
                                          answers), correct (host-only)
    session:{id}:members           set    emails allowed to receive questions and answer
    session:{id}:q:{qid}:answers   hash   email -> JSON {"s": submission, "ts": ..., "fp": ...}
    session:{id}:dirty             set    "qid:email" entries changed since the last flush
    session:{id}:events            pubsub question_changed / answer / ended
    auth:{token}                   string login tokens (see web)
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


def events(sid):
    return f"session:{sid}:events"


def events_pattern():
    return "session:*:events"


def session_pattern(sid):
    """Glob matching every key of the session."""
    return f"session:{sid}:*"
