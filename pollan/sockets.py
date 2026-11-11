"""The two websockets of a session: a student's question-and-answer channel and the host's live results.

    WS /ws/session/{id}        students
    WS /ws/session/{id}/host   the host

The first message on either must be {"type": "auth", "token": ...} (students add "fingerprint"), within
config.WS_AUTH_TIMEOUT seconds. The token is not put in the URL, because URLs end up in logs. The messages
and close codes are listed in docs (IMPLEMENTATION.md).
"""
import asyncio
import json

from starlette.concurrency import run_in_threadpool
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import config, keys, live, sessions
from .hub import wait_for
from .security import hash_token

RECHECK = 2.0  # sockets look for changes at least this often, in case an event was missed

CLOSE_BAD_MESSAGE = 4400  # the first message was not a valid auth message (or had no fingerprint)
CLOSE_UNAUTHORIZED = 4401  # unknown or expired token, or the user logged out
CLOSE_FORBIDDEN = 4403  # wrong role, not in the session's group, or the device is blocked
CLOSE_NOT_FOUND = 4404  # no such session
CLOSE_TIMEOUT = 4408  # no auth message in time
CLOSE_ENDED = 4410  # the session has already ended

ERRORS = {  # live.submit_answer verdict -> error code sent to the student
    live.CLOSED: ("question_closed", "This question is not open."),
    live.INVALID: ("bad_submission", "That answer is not valid for this question."),
    live.NOT_MEMBER: ("not_member", "You are not in this session's group."),
    live.BLOCKED: ("device_blocked", "This device has already answered as another student."),
}


class Rejected(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason


def error(code, detail):
    return {"type": "error", "code": code, "detail": detail}


def valid_fingerprint(value):
    return isinstance(value, str) and 0 < len(value) <= config.FINGERPRINT_MAX


async def receive(ws):
    """The next message as a dict, or None if it is not a JSON object (or too long). Raises on disconnect."""
    msg = await ws.receive()
    if msg["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(msg.get("code", 1000))
    text = msg.get("text")
    if text is None or len(text) > config.WS_MAX_MESSAGE:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


async def close_quietly(ws, code=1000, reason=""):
    try:
        await ws.close(code, reason)
    except Exception:
        pass


class Sender:
    """Serialises sends: the push loop and the answer loop share one socket."""

    def __init__(self, ws):
        self.ws, self.lock = ws, asyncio.Lock()

    async def __call__(self, msg):
        async with self.lock:
            await self.ws.send_json(msg)


def build_socket_routes(ctx):
    r = ctx.r

    async def authenticate(ws, sid, role):
        """(user, token, fingerprint, session info) from the first message, or Rejected."""
        try:
            msg = await asyncio.wait_for(receive(ws), config.WS_AUTH_TIMEOUT)
        except asyncio.TimeoutError:
            raise Rejected(CLOSE_TIMEOUT, "timed out waiting for the auth message")
        if not msg or msg.get("type") != "auth" or not isinstance(msg.get("token"), str):
            raise Rejected(CLOSE_BAD_MESSAGE, "the first message must be an auth message")
        fingerprint = msg.get("fingerprint")
        if role == "user" and not valid_fingerprint(fingerprint):
            raise Rejected(CLOSE_BAD_MESSAGE, "a device fingerprint is required")
        token = msg["token"]

        def check():
            user = ctx.auth.user(token)
            if user is None:
                raise Rejected(CLOSE_UNAUTHORIZED, "invalid or expired token")
            if user["role"] != role:
                raise Rejected(CLOSE_FORBIDDEN, f"this socket is for {role}s")
            with ctx.db() as db:
                info = sessions.session_info(db, sid)
                if info is None:
                    raise Rejected(CLOSE_NOT_FOUND, "no such session")
                if info["status"] != "running":
                    raise Rejected(CLOSE_ENDED, "this session has ended")
                if role == "user" and not sessions.may_join(db, sid, user["email"]):
                    raise Rejected(CLOSE_FORBIDDEN, f"you are not in group {info['group_name']}")
                sessions.ensure_live(db, r, sid)  # Redis may have lost the session since it began
            if role == "user" and not live.check_device(r, sid, user["email"], fingerprint):
                raise Rejected(CLOSE_FORBIDDEN, "this device is already signed in as another student")
            return user, info

        user, info = await run_in_threadpool(check)
        return user, token, fingerprint, info

    # --- students ------------------------------------------------------------------------------

    class Student:
        def __init__(self, sid, user, fingerprint, info):
            self.sid, self.email, self.fingerprint = sid, user["email"], fingerprint
            self.info = info
            self.shown = None  # question id the student is showing

        def view(self):
            """("question", msg), ("ended", None) or (None, None) between questions (sync: Redis + SQLite)."""
            state = r.hgetall(keys.state(self.sid))
            if not state:
                with ctx.db() as db:  # ended, or Redis lost the session (then it is rebuilt)
                    info = sessions.session_info(db, self.sid)
                    if not info or info["status"] != "running":
                        return "ended", None
                    sessions.ensure_live(db, r, self.sid)
                state = r.hgetall(keys.state(self.sid))
                if not state:
                    return None, None
            if state.get("status") != "running":
                return "ended", None
            q = live.get_current_question(r, self.sid, self.email)
            if q is None:
                return None, None
            mine = live.decoded(q["type"], live.my_answer(r, self.sid, q["question_id"], self.email))
            return "question", {"type": "question", "session_id": self.sid, "title": self.info["title"],
                                "group_name": self.info["group_name"], "question": q, "your_answer": mine}

        def answer(self, msg):
            fingerprint = msg.get("fingerprint", self.fingerprint)
            if not valid_fingerprint(fingerprint):
                return error("bad_fingerprint", "Invalid fingerprint.")
            if fingerprint != self.fingerprint:
                if not live.check_device(r, self.sid, self.email, fingerprint):
                    return error(*ERRORS[live.BLOCKED])
                self.fingerprint = fingerprint
            qid = msg.get("question_id")
            if not isinstance(qid, int) or isinstance(qid, bool):
                return error("bad_message", "question_id must be a number.")
            verdict = live.submit_answer(r, self.sid, qid, self.email, msg.get("submission"), fingerprint)
            if verdict != live.OK:
                return error(*ERRORS[verdict])
            qtype = json.loads(r.hget(keys.state(self.sid), "question"))["type"]
            rec = live.answer_record(r, self.sid, qid, self.email)
            return {"type": "answer_ack", "question_id": qid, "submission": live.decoded(qtype, rec["s"]),
                    "timestamp": rec["ts"]}

    async def student_ws(ws: WebSocket):
        await ws.accept()
        sid = int(ws.path_params["sid"])
        try:
            user, token, fingerprint, info = await authenticate(ws, sid, "user")
        except Rejected as e:
            return await close_quietly(ws, e.code, e.reason)
        except WebSocketDisconnect:
            return
        me, send = Student(sid, user, fingerprint, info), Sender(ws)

        async def push(wake):
            while True:
                kind, msg = await run_in_threadpool(me.view)
                if kind == "ended":
                    await send({"type": "session_ended", "session_id": sid})
                    return await close_quietly(ws)
                if kind == "question" and msg["question"]["question_id"] != me.shown:
                    await send(msg)
                    me.shown = msg["question"]["question_id"]
                await wait_for(wake, RECHECK)

        with ctx.hub.student(sid, me.email) as wake, ctx.hub.track(hash_token(token), ws):
            pusher = asyncio.create_task(push(wake))
            try:
                while True:
                    msg = await receive(ws)
                    if msg and msg.get("type") == "answer":
                        await send(await run_in_threadpool(me.answer, msg))
                    else:
                        await send(error("bad_message", "Expected an answer message."))
            except Exception:  # the client left, or the socket was closed (session ended, logout)
                pass
            finally:
                pusher.cancel()

    # --- the host ------------------------------------------------------------------------------

    def results(sid):
        with ctx.db() as db:
            return live.host_results(db, r, sid, ctx.hub.connected_emails(sid))

    async def drain(ws):
        """Returns when the client disconnects (the host only listens; commands go through HTTP)."""
        try:
            while True:
                await receive(ws)
        except Exception:
            return

    async def host_ws(ws: WebSocket):
        await ws.accept()
        sid = int(ws.path_params["sid"])
        try:
            _, token, _, _ = await authenticate(ws, sid, "host")
        except Rejected as e:
            return await close_quietly(ws, e.code, e.reason)
        except WebSocketDisconnect:
            return
        loop = asyncio.get_running_loop()
        gone = asyncio.create_task(drain(ws))
        last, sent_alerts, last_sent = None, len(await run_in_threadpool(live.alerts, r, sid)), 0.0
        try:
            with ctx.hub.host(sid) as wake, ctx.hub.track(hash_token(token), ws):
                while not gone.done():
                    view = await run_in_threadpool(results, sid)
                    if view is None:
                        break
                    if view["session"]["status"] != "running":
                        await ws.send_json({"type": "session_ended", "session_id": sid})
                        break
                    if view != last:
                        await ws.send_json(view)
                        last, last_sent = view, loop.time()
                    for alert in await run_in_threadpool(live.alerts, r, sid, sent_alerts):
                        await ws.send_json(alert)
                        sent_alerts += 1
                    waiter = asyncio.create_task(wait_for(wake, RECHECK))
                    await asyncio.wait({waiter, gone}, return_when=asyncio.FIRST_COMPLETED)
                    waiter.cancel()
                    # at most one results message per RESULTS_INTERVAL, however fast answers arrive
                    await asyncio.sleep(max(0.0, config.RESULTS_INTERVAL - (loop.time() - last_sent)))
        except Exception:  # the socket broke
            pass
        finally:
            gone.cancel()
        await close_quietly(ws)

    return [WebSocketRoute("/ws/session/{sid:int}", student_ws),
            WebSocketRoute("/ws/session/{sid:int}/host", host_ws)]
