"""The Redis keys of the running session (spec: *Storage*). Their names are fixed, with no session id in them."""

PREFIX = "pollan:live:"

STATE = PREFIX + "state"
QUESTION_PUBLIC = PREFIX + "question:public"
QUESTION_CORRECT = PREFIX + "question:correct"
ROSTER = PREFIX + "roster"
UNFLUSHED = PREFIX + "unflushed"
DEVICES = PREFIX + "devices"
ALERTS = PREFIX + "alerts"
SEEN = PREFIX + "seen"
EVENTS = PREFIX + "events"


def responses(question_id):
    return f"{PREFIX}responses:{question_id}"


RESPONSES_PATTERN = responses("*")


def text(value):
    """A value read from Redis as a string, whether or not the client decodes replies."""
    return value.decode() if isinstance(value, bytes) else value


async def delete_all(redis):
    found = [key async for key in redis.scan_iter(match=PREFIX + "*")]
    if found:
        await redis.delete(*found)
