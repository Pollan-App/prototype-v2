"""The two websockets: the host's live view of a session, and a student's question-and-answer channel."""
import asyncio
import json

from starlette.concurrency import run_in_threadpool
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket

from . import keys, live, sessions
from .hub import wait_for

RECHECK = 2.0  # waiting sockets look for changes at least this often


async def drain(ws):
    """Returns when the client disconnects."""
    try:
        while True:
            await ws.receive_text()
    except Exception:
        return


async def close_quietly(ws):
    try:
        await ws.close()
    except Exception:
        pass


class StudentConn:
    """What one student's socket is currently attached to."""

    def __init__(self, ctx, email):
        self.ctx, self.email = ctx, email
        self.sid, self.last = None, None  # last = the message the student is showing

    @staticmethod
    def key(msg):
        """Messages are re-sent only when this changes (not when just the saved answer does)."""
        return msg["type"], msg.get("session_id"), (msg.get("question") or {}).get("question_id")

    def view(self):
        """The message the student should be showing now (sync: touches Redis and SQLite)."""
        r = self.ctx.r
        if self.sid is None or not r.exists(keys.state(self.sid)):
            had_session = self.sid is not None
            with self.ctx.db() as db:
                self.sid = sessions.find_running_session(db, self.email)
            if self.sid is None:
                ended = had_session or (self.last or {}).get("type") == "ended"
                return {"type": "ended" if ended else "waiting"}
        q = live.get_current_question(r, self.sid, self.email)
        if q is None:  # not a member, or between two questions
            return {"type": "waiting"}
        mine = live.my_answer(r, self.sid, q["question_id"], self.email)
        if mine is not None and q["type"] != "frq":
            mine = json.loads(mine)
        return {"type": "question", "session_id": self.sid, "question": q, "my_answer": mine}

    def answer(self, msg):
        if self.sid is None:
            return "no_session"
        try:
            qid = int(msg.get("question_id"))
        except (TypeError, ValueError):
            return live.INVALID
        fingerprint = msg.get("fingerprint")
        return live.submit_answer(self.ctx.r, self.sid, qid, self.email, msg.get("submission"),
                                  None if fingerprint is None else str(fingerprint)[:64])


def build_socket_routes(ctx):
    def host_view(sid):
        with ctx.db() as db:
            return live.host_view(db, ctx.r, sid)

    async def host_ws(ws: WebSocket):
        await ws.accept()
        user = await run_in_threadpool(ctx.auth.user, ws.query_params.get("token"))
        if not user or user["role"] != "host":
            return await ws.close(4401)
        sid = int(ws.path_params["sid"])
        gone = asyncio.create_task(drain(ws))
        last = None
        try:
            with ctx.hub.host(sid) as wake:
                while not gone.done():
                    view = await run_in_threadpool(host_view, sid)
                    if view is None:  # no such session
                        break
                    if view != last:
                        await ws.send_json(view)
                        last = view
                    if view["session"]["status"] == "ended":
                        break
                    waiter = asyncio.create_task(wait_for(wake, RECHECK))
                    await asyncio.wait({waiter, gone}, return_when=asyncio.FIRST_COMPLETED)
                    waiter.cancel()
        finally:
            gone.cancel()
        await close_quietly(ws)

    async def student_ws(ws: WebSocket):
        await ws.accept()
        user = await run_in_threadpool(ctx.auth.user, ws.query_params.get("token"))
        if not user:
            return await ws.close(4401)
        conn = StudentConn(ctx, user["email"])

        async def push(wake):
            while True:
                msg = await run_in_threadpool(conn.view)
                if msg["type"] == "waiting" and (conn.last or {}).get("type") == "ended":
                    msg = conn.last  # keep showing "ended" until a new session starts
                if conn.last is None or conn.key(msg) != conn.key(conn.last):
                    await ws.send_json(msg)
                    conn.last = msg
                await wait_for(wake, RECHECK)

        with ctx.hub.student() as wake:
            pusher = asyncio.create_task(push(wake))
            try:
                while True:
                    try:
                        msg = json.loads(await ws.receive_text())
                    except json.JSONDecodeError:
                        continue
                    if isinstance(msg, dict) and msg.get("type") == "answer":
                        result = await run_in_threadpool(conn.answer, msg)
                        await ws.send_json({"type": "ack", "question_id": msg.get("question_id"), "result": result})
            except Exception:  # the client left (or the socket broke)
                pass
            finally:
                pusher.cancel()

    return [WebSocketRoute("/ws/host/{sid:int}", host_ws), WebSocketRoute("/ws/student", student_ws)]
