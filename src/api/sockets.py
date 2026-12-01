"""The participant and host websockets, and the event hub that wakes them (spec: *Websockets*).

Each socket has one inbox, holding both the events from the hub and what the client does, and one loop
that reads it. So only that loop ever sends.
"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager, contextmanager, suppress

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from src.api.accounts import in_db
from src.errors import Unavailable
from src.logic import accounts, sessions
from src.storage import keys

AUTH_TIMEOUT_SECONDS = 10
RESUBSCRIBE_SECONDS = 0.5

BAD_FIRST_MESSAGE = 4400
UNAUTHORIZED = 4401
FORBIDDEN = 4403
NO_SESSION = 4404
AUTH_TIMEOUT = 4408
SESSION_ENDED = 4410

ERROR_CLOSES = {"unauthorized": UNAUTHORIZED, "device_blocked": FORBIDDEN}
PARTICIPANT_EVENTS = {"question", "session_ended", "resync"}

router = APIRouter()

logger = logging.getLogger(__name__)


class EventHub:
    """The app's one subscription to the live events, fanned out to a queue per websocket.

    Each time the subscription is (re)made, every queue gets `{"type": "resync"}`, since events may
    have been missed.
    """

    def __init__(self, redis):
        self.redis = redis
        self.subscribed = asyncio.Event()
        self._queues = {}  # queue -> the event types it wants, or None for all

    @contextmanager
    def listen(self, types=None):
        """A queue that receives the events of these types from now on."""
        queue = asyncio.Queue()
        self._queues[queue] = types
        try:
            yield queue
        finally:
            del self._queues[queue]

    def _send(self, event):
        for queue, types in self._queues.items():
            if types is None or event["type"] in types:
                queue.put_nowait(event)

    async def run(self):
        """Reads events until cancelled. While Redis is down it keeps trying, and sockets stay open."""
        while True:
            try:
                async with self.redis.pubsub() as pubsub:
                    await pubsub.subscribe(keys.EVENTS)
                    async for message in pubsub.listen():
                        if message["type"] == "subscribe":
                            self.subscribed.set()
                            self._send({"type": "resync"})
                        elif message["type"] == "message":
                            self._send(json.loads(message["data"]))
            except Exception:
                logger.warning("the event subscription failed; subscribing again", exc_info=True)
            await asyncio.sleep(RESUBSCRIBE_SECONDS)


class _Refused(Exception):
    """The socket is to be closed with this code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _json_object(text):
    """The JSON object in `text`, or None if it holds none."""
    try:
        value = json.loads(text)
    except (TypeError, ValueError, RecursionError):  # TypeError: a binary frame has no text
        return None
    return value if isinstance(value, dict) else None


async def _authenticate(websocket, role):
    """Reads the first message. Returns (it, the account), which has this role."""
    try:
        received = await asyncio.wait_for(websocket.receive(), AUTH_TIMEOUT_SECONDS)
    except TimeoutError:
        raise _Refused(AUTH_TIMEOUT) from None
    if received["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(received.get("code", 1000))
    first = _json_object(received.get("text"))
    if first is None or first.get("type") != "auth" or type(first.get("token")) is not str or not first["token"]:
        raise _Refused(BAD_FIRST_MESSAGE)
    if role == "participant" and not sessions.is_fingerprint(first.get("fingerprint")):
        raise _Refused(BAD_FIRST_MESSAGE)
    account = await in_db(websocket, accounts.account_for_token, first["token"])
    if account is None:
        raise _Refused(UNAUTHORIZED)
    if account.role != role:
        raise _Refused(FORBIDDEN)
    return first, account


async def _running_session(websocket, account):
    session = (await in_db(websocket, sessions.current_for, account))["session"]
    if session is None:
        raise _Refused(NO_SESSION)
    return session


async def _read(websocket, inbox):
    """Puts what the client sends into the inbox, and then that it has gone."""
    try:
        while (received := await websocket.receive())["type"] != "websocket.disconnect":
            inbox.put_nowait({"type": "client", "text": received.get("text")})
    finally:
        inbox.put_nowait({"type": "gone"})


@asynccontextmanager
async def _reading(websocket, inbox):
    reader = asyncio.create_task(_read(websocket, inbox))
    try:
        yield
    finally:
        reader.cancel()
        with suppress(asyncio.CancelledError, Exception):
            await reader


async def _has_ended(websocket, session_id):
    """Whether the session is over. If it is, the client is told and the socket closed."""
    if await in_db(websocket, sessions.is_running, session_id):
        return False
    await websocket.send_json({"type": "session_ended"})
    await websocket.close(SESSION_ENDED)
    return True


@asynccontextmanager
async def _accepted(websocket):
    """Accepts the socket, closes it if it is refused, and ends quietly if the client goes away."""
    await websocket.accept()
    with suppress(WebSocketDisconnect):
        try:
            yield
        except _Refused as refused:
            await websocket.close(refused.code)


# ---- participant ----

@router.websocket("/ws/session/current")
async def participant_socket(websocket: WebSocket):
    state = websocket.app.state
    async with _accepted(websocket):
        first, account = await _authenticate(websocket, "participant")
        # listening starts before the session is looked up, so nothing that happens after is missed
        with state.hub.listen(PARTICIPANT_EVENTS) as inbox:
            session = await _running_session(websocket, account)
            if not session["allowed"]:
                raise _Refused(FORBIDDEN)
            state.connected += 1
            try:
                async with _reading(websocket, inbox):
                    await sessions.announce_connect(state.redis, account.email)
                    await _serve_participant(websocket, inbox, session, account, first)
            finally:
                state.connected -= 1
                await sessions.publish(state.redis, "disconnect")


async def _send_question(websocket, session, account):
    """Sends the open question. False if the session turned out to be over, and the socket is closed."""
    try:
        message = await sessions.participant_question_msg(websocket.app.state.redis, session, account.email)
    except Unavailable:
        await websocket.send_json(sessions.error_msg("unavailable", "storage is unavailable; try again"))
        return True
    if message is None:
        return not await _has_ended(websocket, session["session_id"])
    await websocket.send_json(message)
    return True


async def _serve_participant(websocket, inbox, session, account, first):
    state = websocket.app.state
    if not await _send_question(websocket, session, account):
        return
    while True:
        event = await inbox.get()
        if event["type"] == "gone":
            return
        if event["type"] == "client":
            message = _json_object(event["text"])
            if message is None or message.get("type") != "answer":
                continue
            reply = await sessions.answer(
                state.db_path, state.redis, state.config, session["session_id"], first["token"],
                first["fingerprint"], message)
            await websocket.send_json(reply)
            if reply.get("code") in ERROR_CLOSES:
                await websocket.close(ERROR_CLOSES[reply["code"]])
                return
        elif event["type"] == "question":
            if not await _send_question(websocket, session, account):
                return
        else:  # session_ended, or resync: events may have been missed
            if await _has_ended(websocket, session["session_id"]):
                return
            if event["type"] == "resync":
                await sessions.announce_connect(state.redis, account.email)
                if not await _send_question(websocket, session, account):
                    return


# ---- host ----

@router.websocket("/ws/session/current/host")
async def host_socket(websocket: WebSocket):
    async with _accepted(websocket):
        _, account = await _authenticate(websocket, "host")
        with websocket.app.state.hub.listen() as inbox:
            session = await _running_session(websocket, account)
            async with _reading(websocket, inbox):
                await _serve_host(websocket, inbox, session["session_id"])


async def _serve_host(websocket, inbox, session_id):
    """Sends `results` at once, then after events, no more often than the configured cap allows.

    Every event already waiting is handled before an update is built, and each update is recomputed
    from what Redis holds then, so a burst of responses costs one update that reflects them all, and
    the view never falls behind. With a cap, an event after a quiet spell is sent at once; those
    arriving within the interval of the last update are combined into one at its end. Alerts are
    forwarded as they come.
    """
    state = websocket.app.state
    cap = state.config.host_view_max_updates_per_second
    interval = 1 / cap if cap else 0
    clock = asyncio.get_running_loop().time
    due, not_before = True, clock()
    while True:
        wait = not_before - clock()
        if not inbox.empty():
            event = inbox.get_nowait()
        elif due and wait <= 0:
            due, not_before = False, clock() + interval
            try:
                message = await sessions.host_results_msg(
                    state.db_path, state.redis, session_id, state.connected)
            except Unavailable:
                continue  # the next event tries again
            if message is None:
                if await _has_ended(websocket, session_id):
                    return
                continue
            await websocket.send_json(message)
            continue
        else:
            try:
                event = await asyncio.wait_for(inbox.get(), wait if due else None)
            except TimeoutError:
                continue
        if event["type"] == "gone":
            return
        if event["type"] == "client":  # the host has nothing to say
            continue
        if event["type"] in ("session_ended", "resync") and await _has_ended(websocket, session_id):
            return
        if event["type"] == "fingerprint_alert":
            await websocket.send_json(event)
        due = True
