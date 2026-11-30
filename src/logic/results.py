"""What a session's stored responses add up to (spec: *Rules* 9, *Results*)."""


def present_count(conn, session_id):
    """How many participants are present, under the rule the session copied when it started."""
    session = conn.execute(
        "SELECT participation_mode, participation_min_fraction, "
        "(SELECT count(*) FROM questions q WHERE q.poll_id = s.poll_id) AS question_total "
        "FROM sessions s WHERE session_id = ?", (session_id,)).fetchone()
    responded = [row[0] for row in conn.execute(
        "SELECT count(*) FROM responses WHERE session_id = ? GROUP BY email", (session_id,))]
    if session["participation_mode"] == "any":
        return len(responded)
    return sum(count / session["question_total"] >= session["participation_min_fraction"]
               for count in responded)
