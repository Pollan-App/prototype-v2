"""The HTTP endpoints: accounts, polls and questions, running sessions, results and exports.

Send `Authorization: Bearer <token>` on everything except register, login and /info. Errors come back as
{"error": message} with 400, 401, 403, 404, 409 (wrong state) or 422 (invalid input).
"""
import json

from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import exports, keys, polls, sessions
from .flush import flush
from .security import hash_token
from .summary import responses, session_summary


def build_routes(ctx):
    r = ctx.r

    def token_of(request):
        return request.headers.get("authorization", "").removeprefix("Bearer ").strip()

    def require(request, role):
        user = ctx.auth.user(token_of(request))
        if not user:
            raise HTTPException(401, "please sign in")
        if role and user["role"] != role:
            raise HTTPException(403, f"{role}s only")
        return user

    def api(role=None, public=False, status=200):
        """An endpoint: fn(user, body, request) runs in a thread and returns JSON (or a Response)."""
        def deco(fn):
            async def endpoint(request):
                body = {}
                if request.method in ("POST", "PUT") and await request.body():
                    try:
                        body = await request.json()
                    except ValueError:
                        raise HTTPException(400, "the body must be JSON")
                    if not isinstance(body, dict):
                        raise HTTPException(400, "the body must be a JSON object")

                def work():
                    return fn(None if public else require(request, role), body, request)
                result = await run_in_threadpool(work)
                if isinstance(result, Response):
                    return result
                return Response(status_code=204) if result is None else JSONResponse(result, status_code=status)
            return endpoint
        return deco

    def sid_of(request):
        return int(request.path_params["sid"])

    def current_question(sid):
        raw = r.hget(keys.state(sid), "question")
        return json.loads(raw) if raw and r.hget(keys.state(sid), "current_question_id") else None

    def flush_running(db):
        for sid in sessions.running_session_ids(db):
            flush(db, r, sid)

    # --- accounts ----------------------------------------------------------------------------

    @api(public=True, status=201)
    def register(_, body, request):
        return ctx.auth.register(body.get("email"), body.get("password"), body.get("first_name"),
                                 body.get("last_name"))

    @api(public=True)
    def login(_, body, request):
        result = ctx.auth.login(body.get("email"), body.get("password"))
        if not result:
            raise HTTPException(401, "wrong email or password")
        return result

    async def logout(request):
        await run_in_threadpool(require, request, None)
        token = token_of(request)
        await run_in_threadpool(ctx.auth.logout, token)
        await ctx.hub.kick(hash_token(token))  # logging out also closes that login's sockets
        return Response(status_code=204)

    @api()
    def me(user, body, request):
        return user

    @api(public=True)
    def info(_, body, request):
        """The address students should open (what `serve` printed), for the pages' header."""
        return {"student_url": ctx.student_url or str(request.base_url).rstrip("/")}

    # --- polls and questions (host) ----------------------------------------------------------

    @api("host")
    def list_polls(user, body, request):
        with ctx.db() as db:
            return polls.list_polls(db)

    @api("host", status=201)
    def create_poll(user, body, request):
        """A poll made in the poll builder: {"title", "questions": [{"prompt", "type", "options", "correct"}]}."""
        with ctx.db() as db:
            poll_id = polls.create_poll(db, body.get("title"), body.get("questions"), user["email"])
            title = db.execute("SELECT title FROM polls WHERE poll_id = ?", (poll_id,)).fetchone()["title"]
            return {"poll_id": poll_id, "title": title, "questions": polls.list_questions(db, poll_id)}

    async def polls_route(request):
        return await (create_poll if request.method == "POST" else list_polls)(request)

    @api("host")
    def list_groups(user, body, request):
        with ctx.db() as db:
            return sessions.group_sizes(db)

    @api("host", status=201)
    def upload(user, body, request):
        markdown = body.get("markdown")
        if not isinstance(markdown, str) or len(markdown) > 200_000:
            raise HTTPException(422, "send the poll as {\"markdown\": \"...\"}")
        with ctx.db() as db:
            poll_id = polls.upload_poll(db, markdown, user["email"])
            title = db.execute("SELECT title FROM polls WHERE poll_id = ?", (poll_id,)).fetchone()["title"]
            return {"poll_id": poll_id, "title": title, "questions": polls.list_questions(db, poll_id)}

    @api("host")
    def list_questions(user, body, request):
        poll_id = request.query_params.get("poll_id")
        with ctx.db() as db:
            return polls.list_questions(db, int(poll_id) if poll_id and poll_id.isdigit() else None)

    @api("host")
    def read_question(user, body, request):
        with ctx.db() as db:
            return polls.get_question(db, int(request.path_params["qid"]))

    @api("host")
    def update_question(user, body, request):
        with ctx.db() as db:
            return polls.update_question(db, int(request.path_params["qid"]), body)

    @api("host")
    def delete_question(user, body, request):
        with ctx.db() as db:
            polls.delete_question(db, int(request.path_params["qid"]))

    async def question_route(request):
        handler = {"GET": read_question, "PUT": update_question, "DELETE": delete_question}[request.method]
        return await handler(request)

    @api("host")
    def question_responses(user, body, request):
        qid = int(request.path_params["qid"])
        with ctx.db() as db:
            polls.get_question(db, qid)
            flush_running(db)
            return responses(db, question_id=qid)

    # --- sessions ----------------------------------------------------------------------------

    @api("host")
    def list_all_sessions(user, body, request):
        with ctx.db() as db:
            return sessions.list_sessions(db)

    @api("host", status=201)
    def start_session(user, body, request):
        with ctx.db() as db:
            sid = sessions.start_session(db, r, body.get("poll_id"), body.get("group_name"))
            info = sessions.session_info(db, sid)
        return {"session_id": sid, "poll_id": info["poll_id"], "group_name": info["group_name"],
                "status": info["status"], "current_question": current_question(sid)}

    async def sessions_route(request):
        return await (start_session if request.method == "POST" else list_all_sessions)(request)

    @api()
    def my_session(user, body, request):
        """The session a student should join now ({"session_id": None} if there is none)."""
        with ctx.db() as db:
            sid = sessions.find_running_session(db, user["email"])
            info = sessions.session_info(db, sid) if sid else None
        return {"session_id": sid, "title": info and info["title"], "group_name": info and info["group_name"]}

    @api()
    def session_status(user, body, request):
        sid = sid_of(request)
        with ctx.db() as db:
            info = sessions.session_info(db, sid)
            if info is None:
                raise HTTPException(404, f"no session {sid}")
            if user["role"] != "host" and not sessions.may_join(db, sid, user["email"]):
                raise HTTPException(403, "you are not in this session's group")
            if info["status"] == "running":
                sessions.ensure_live(db, r, sid)
        return {**info, "current_question": current_question(sid) if info["status"] == "running" else None,
                "connected_students": len(ctx.hub.connected_emails(sid))}

    @api("host")
    def next_question(user, body, request):
        sid = sid_of(request)
        with ctx.db() as db:
            if (sessions.session_info(db, sid) or {}).get("status") == "running":
                sessions.ensure_live(db, r, sid)
            sessions.next_question(db, r, sid)
        return {"session_id": sid, "current_question": current_question(sid)}

    @api("host")
    def stop_session(user, body, request):
        sid = sid_of(request)
        with ctx.db() as db:
            info = sessions.session_info(db, sid)
            if info is None:
                raise HTTPException(404, f"no session {sid}")
            if info["status"] != "running":
                raise HTTPException(409, "this session has already ended")
            sessions.end_session(db, r, sid)
        return {"session_id": sid, "status": "ended"}

    def summary_of(sid):
        with ctx.db() as db:
            if sessions.session_info(db, sid) is None:
                raise HTTPException(404, f"no session {sid}")
            flush(db, r, sid)  # a running session: bring SQLite up to date first
            return session_summary(db, sid)

    @api("host")
    def summary(user, body, request):
        return summary_of(sid_of(request))

    def responses_of(sid):
        with ctx.db() as db:
            if sessions.session_info(db, sid) is None:
                raise HTTPException(404, f"no session {sid}")
            flush(db, r, sid)
            return responses(db, session_id=sid)

    @api("host")
    def session_responses(user, body, request):
        return responses_of(sid_of(request))

    def attachment(content, media_type, name):
        return Response(content, media_type=media_type,
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @api("host")
    def export_answers(user, body, request):
        sid = sid_of(request)
        return attachment(exports.answers_csv(responses_of(sid)), "text/csv", f"session_{sid}_answers.csv")

    @api("host")
    def export(user, body, request):
        sid, kind = sid_of(request), request.path_params["kind"]
        if kind not in exports.KINDS:
            raise HTTPException(404, "unknown export")
        return attachment(exports.render(summary_of(sid), kind), exports.MEDIA_TYPES[kind], exports.filename(sid, kind))

    session = "/sessions/{sid:int}"
    question = "/questions/{qid:int}"
    return [
        Route("/auth/register", register, methods=["POST"]),
        Route("/auth/login", login, methods=["POST"]),
        Route("/auth/logout", logout, methods=["POST"]),
        Route("/auth/me", me),
        Route("/info", info),
        Route("/polls", polls_route, methods=["GET", "POST"]),
        Route("/groups", list_groups),
        Route("/questions", upload, methods=["POST"]),
        Route("/questions", list_questions, methods=["GET"]),
        Route(question, question_route, methods=["GET", "PUT", "DELETE"]),
        Route(question + "/responses", question_responses),
        Route("/sessions", sessions_route, methods=["GET", "POST"]),
        Route("/sessions/current", my_session),
        Route(session, session_status),
        Route(session + "/next", next_question, methods=["POST"]),
        Route(session + "/stop", stop_session, methods=["POST"]),
        Route(session + "/summary", summary),
        Route(session + "/responses", session_responses),
        Route(session + "/export.csv", export_answers),
        Route(session + "/export/{kind}", export),
    ]
