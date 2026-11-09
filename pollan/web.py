"""The web app: students answer over websockets, the host runs sessions from a dashboard.

Students open `/`, the host opens `/host`. Both log in with a seeded account. Everything of substance
goes through the functions in `store`/`stats`; this module is only transport (HTTP, websockets) and
login. Live updates are driven by the per-session Redis events channels: a listener thread turns each
event into an asyncio wake-up for the websocket handlers that care about it.
"""
import asyncio
import collections
import json
import logging
import secrets
import threading
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket

from . import stats, store
from .db import connect

log = logging.getLogger("pollan")

STATIC = Path(__file__).with_name("static")
TOKEN_TTL = 12 * 3600  # seconds a login stays valid
PUSH_PAUSE = 0.1  # coalesces bursts of events into one push
RECHECK = 2.0  # waiting students look for a session at least this often


class Hub:
    """Wakes websocket handlers when something happens in a session (via Redis pub/sub)."""

    def __init__(self, r):
        self.r = r
        self.hosts = collections.defaultdict(set)  # session id -> asyncio.Events of host sockets
        self.students = set()  # asyncio.Events of every student socket
        self.loop = None
        self._halt = threading.Event()
        self._thread = None

    def start(self, loop):
        self.loop = loop
        self._thread = threading.Thread(target=self._listen, daemon=True)
        self._thread.start()

    def stop(self):
        self._halt.set()
        if self._thread:
            self._thread.join()

    def _listen(self):
        ps = self.r.pubsub(ignore_subscribe_messages=True)
        ps.psubscribe("session:*:events")
        try:
            while not self._halt.is_set():
                msg = ps.get_message(timeout=0.1)
                if not msg or msg["type"] != "pmessage":
                    continue
                try:
                    sid = int(msg["channel"].split(":")[1])
                    event = json.loads(msg["data"]).get("event")
                except (ValueError, IndexError):
                    continue
                self.loop.call_soon_threadsafe(self._wake, sid, event)
        finally:
            ps.close()

    def _wake(self, sid, event):
        for ev in self.hosts.get(sid, ()):
            ev.set()
        if event != "answer":  # students only care about question changes and the end
            for ev in self.students:
                ev.set()

    @contextmanager
    def host(self, sid):
        ev = asyncio.Event()
        self.hosts[sid].add(ev)
        try:
            yield ev
        finally:
            self.hosts[sid].discard(ev)

    @contextmanager
    def student(self):
        ev = asyncio.Event()
        self.students.add(ev)
        try:
            yield ev
        finally:
            self.students.discard(ev)


async def wait_for(ev, timeout):
    """Wait for the event (or the timeout), clear it, then pause briefly so bursts coalesce."""
    try:
        await asyncio.wait_for(ev.wait(), timeout)
    except asyncio.TimeoutError:
        pass
    ev.clear()
    await asyncio.sleep(PUSH_PAUSE)


def create_app(db_path, r, flush_interval=None):
    hub = Hub(r)

    def dbc():
        return closing(connect(db_path, init=False))

    # --- login ---------------------------------------------------------------------------

    def login_user(email, password):
        with dbc() as db:
            row = db.execute("SELECT first_name, last_name, role, hashed_pass FROM users WHERE email = ?",
                             (email,)).fetchone()
        # the demo passwords are fake placeholders compared as plain text; real hashing comes later
        if not row or not secrets.compare_digest(row["hashed_pass"].encode(), password.encode()):
            return None
        auth = {"email": email, "role": row["role"], "name": f"{row['first_name']} {row['last_name']}"}
        token = secrets.token_urlsafe(24)
        r.set(f"auth:{token}", json.dumps(auth), ex=TOKEN_TTL)
        return {"token": token, **auth}

    def auth_from(token):
        raw = r.get(f"auth:{token}") if token else None
        return json.loads(raw) if raw else None

    def require(request, role):
        auth = auth_from(request.headers.get("authorization", "").removeprefix("Bearer ").strip())
        if not auth:
            raise HTTPException(401, "please log in")
        if role and auth["role"] != role:
            raise HTTPException(403, f"{role}s only")
        return auth

    def api(role=None, public=False):
        """An HTTP endpoint: fn(auth, body, request) runs in a thread and returns JSON (or a Response)."""
        def deco(fn):
            async def endpoint(request):
                body = {}
                if request.method == "POST" and await request.body():
                    body = await request.json()

                def work():
                    return fn(None if public else require(request, role), body, request)
                result = await run_in_threadpool(work)
                return result if isinstance(result, Response) else JSONResponse(result)
            return endpoint
        return deco

    @api(public=True)
    def login(_, body, request):
        result = login_user(str(body.get("email", "")).strip(), str(body.get("password", "")))
        if not result:
            raise HTTPException(401, "wrong email or password")
        return result

    @api()
    def me(auth, body, request):
        return auth

    # --- host: HTTP ----------------------------------------------------------------------

    @api("host")
    def overview(auth, body, request):
        with dbc() as db:
            return {
                "polls": [dict(x) for x in db.execute(
                    "SELECT p.poll_id, p.title, (SELECT COUNT(*) FROM questions q WHERE q.poll_id = p.poll_id) "
                    "AS questions FROM polls p ORDER BY p.title")],
                "groups": [dict(x) for x in db.execute(
                    "SELECT group_name, COUNT(*) AS size FROM groups GROUP BY group_name ORDER BY group_name")],
                "sessions": stats.list_sessions(db),
            }

    @api("host")
    def start_session(auth, body, request):
        group = str(body.get("group", ""))
        with dbc() as db:
            poll = db.execute("SELECT title FROM polls WHERE poll_id = ?", (body.get("poll_id"),)).fetchone()
            if not poll:
                raise store.PollanError("pick a poll")
            return {"session_id": store.start_session(db, r, poll["title"], group)}

    def host_view(sid):
        """Everything the host's live screen shows, read from Redis."""
        with dbc() as db:
            sess = db.execute(
                "SELECT s.session_id, s.group_name, s.status, p.title, "
                "(SELECT COUNT(*) FROM questions q WHERE q.poll_id = s.poll_id) AS n_questions "
                "FROM sessions s JOIN polls p ON p.poll_id = s.poll_id WHERE s.session_id = ?", (sid,)).fetchone()
            if not sess:
                raise HTTPException(404, f"no session {sid}")
            view = {"session": dict(sess), "live": None}
            if sess["status"] == "running":
                view["live"] = store.live_stats(r, sid)
            return view

    @api("host")
    def session_view(auth, body, request):
        return host_view(int(request.path_params["sid"]))

    @api("host")
    def next_question(auth, body, request):
        with dbc() as db:
            return {"ended": store.next_question(db, r, int(request.path_params["sid"])) is None}

    @api("host")
    def end_session(auth, body, request):
        with dbc() as db:
            store.end_session(db, r, int(request.path_params["sid"]))
        return {"ended": True}

    def summary_of(sid):
        with dbc() as db:
            if db.execute("SELECT 1 FROM sessions WHERE session_id = ?", (sid,)).fetchone() is None:
                raise HTTPException(404, f"no session {sid}")
            store.flush(db, r, sid)  # a running session: bring SQLite up to date first
            return stats.session_summary(db, sid)

    @api("host")
    def summary(auth, body, request):
        return summary_of(int(request.path_params["sid"]))

    @api("host")
    def export(auth, body, request):
        sid, kind = int(request.path_params["sid"]), request.path_params["kind"]
        if kind == "xlsx":
            return Response(stats.xlsx_bytes(summary_of(sid)),
                            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            headers={"Content-Disposition": f'attachment; filename="session_{sid}.xlsx"'})
        if kind not in stats.WRITERS:
            raise HTTPException(404, "unknown export")
        name = f"session_{sid}.csv" if kind == "results" else f"session_{sid}_attendance.csv"
        return Response(stats.csv_text(summary_of(sid), kind), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # --- host: websocket -----------------------------------------------------------------

    async def host_ws(ws: WebSocket):
        await ws.accept()
        auth = await run_in_threadpool(auth_from, ws.query_params.get("token"))
        if not auth or auth["role"] != "host":
            return await ws.close(4401)
        sid = int(ws.path_params["sid"])
        gone = asyncio.create_task(drain(ws))
        last = None
        try:
            with hub.host(sid) as wake:
                while not gone.done():
                    view = await run_in_threadpool(host_view, sid)
                    if view != last:
                        await ws.send_json(view)
                        last = view
                    if view["session"]["status"] == "ended":
                        break
                    waiter = asyncio.create_task(wait_for(wake, RECHECK))
                    await asyncio.wait({waiter, gone}, return_when=asyncio.FIRST_COMPLETED)
                    waiter.cancel()
        except HTTPException:
            pass
        finally:
            gone.cancel()
        await close_quietly(ws)

    # --- students: websocket -------------------------------------------------------------

    class StudentConn:
        """What one student's socket is currently attached to."""

        def __init__(self, email):
            self.email, self.sid, self.last = email, None, None  # last = the message the student is showing

        @staticmethod
        def key(msg):
            """Messages are re-sent only when this changes (not when just the saved answer does)."""
            return msg["type"], msg.get("session_id"), (msg.get("question") or {}).get("question_id")

        def view(self):
            """The message the student should be showing now (sync: touches Redis and SQLite)."""
            if self.sid is None or not r.exists(store.k_state(self.sid)):
                had_session = self.sid is not None
                with dbc() as db:
                    self.sid = store.find_running_session(db, self.email)
                if self.sid is None:
                    ended = had_session or (self.last or {}).get("type") == "ended"
                    return {"type": "ended" if ended else "waiting"}
            q = store.get_current_question(r, self.sid, self.email)
            if q is None:  # not a member, or between two questions
                return {"type": "waiting"}
            mine = store.my_answer(r, self.sid, q["question_id"], self.email)
            if mine is not None and q["type"] != "frq":
                mine = json.loads(mine)
            return {"type": "question", "session_id": self.sid, "question": q, "my_answer": mine}

        def answer(self, msg):
            if self.sid is None:
                return "no_session"
            try:
                qid = int(msg.get("question_id"))
            except (TypeError, ValueError):
                return store.INVALID
            fingerprint = msg.get("fingerprint")
            return store.submit_answer(r, self.sid, qid, self.email, msg.get("submission"),
                                       None if fingerprint is None else str(fingerprint)[:64])

    async def student_ws(ws: WebSocket):
        await ws.accept()
        auth = await run_in_threadpool(auth_from, ws.query_params.get("token"))
        if not auth:
            return await ws.close(4401)
        conn = StudentConn(auth["email"])

        async def push(wake):
            while True:
                msg = await run_in_threadpool(conn.view)
                if msg["type"] == "waiting" and (conn.last or {}).get("type") == "ended":
                    msg = conn.last  # keep showing "ended" until a new session starts
                if conn.last is None or conn.key(msg) != conn.key(conn.last):
                    await ws.send_json(msg)
                    conn.last = msg
                await wait_for(wake, RECHECK)

        with hub.student() as wake:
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

    # --- wiring --------------------------------------------------------------------------

    # Browsers cache files without Cache-Control by guessing, so after an update a page can run against a stale
    # common.js. "no-cache" means: always ask the server (static files answer with a cheap 304 when nothing changed).
    NO_CACHE = {"Cache-Control": "no-cache"}

    class Static(StaticFiles):
        def file_response(self, *args, **kwargs):
            response = super().file_response(*args, **kwargs)
            response.headers.update(NO_CACHE)
            return response

    def page(name):
        async def serve(request):
            return FileResponse(STATIC / name, headers=NO_CACHE)
        return serve

    async def on_error(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=400)

    async def on_http_error(request, exc):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @asynccontextmanager
    async def lifespan(app):
        hub.start(asyncio.get_running_loop())
        flusher = store.Flusher(db_path, r, flush_interval)
        flusher.start()
        try:
            yield
        finally:
            flusher.stop()
            hub.stop()

    host = "/api/host/sessions/{sid:int}"
    return Starlette(
        routes=[
            Route("/", page("student.html")),
            Route("/host", page("host.html")),
            Route("/api/login", login, methods=["POST"]),
            Route("/api/me", me),
            Route("/api/host/overview", overview),
            Route("/api/host/sessions", start_session, methods=["POST"]),
            Route(host, session_view),
            Route(host + "/next", next_question, methods=["POST"]),
            Route(host + "/end", end_session, methods=["POST"]),
            Route(host + "/summary", summary),
            Route(host + "/export/{kind}", export),
            WebSocketRoute("/ws/host/{sid:int}", host_ws),
            WebSocketRoute("/ws/student", student_ws),
            Mount("/static", Static(directory=STATIC)),
        ],
        exception_handlers={store.PollanError: on_error, HTTPException: on_http_error},
        lifespan=lifespan,
    )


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
