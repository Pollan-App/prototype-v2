"""The HTTP endpoints: login, the host's dashboard actions, results and exports."""
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import exports, live, polls, sessions
from .flush import flush
from .summary import session_summary


def build_routes(ctx):
    r = ctx.r

    def api(role=None, public=False):
        """An endpoint: fn(user, body, request) runs in a thread and returns JSON (or a Response)."""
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

    def require(request, role):
        user = ctx.auth.user(request.headers.get("authorization", "").removeprefix("Bearer ").strip())
        if not user:
            raise HTTPException(401, "please log in")
        if role and user["role"] != role:
            raise HTTPException(403, f"{role}s only")
        return user

    def sid_of(request):
        return int(request.path_params["sid"])

    @api(public=True)
    def login(_, body, request):
        result = ctx.auth.login(str(body.get("email", "")).strip(), str(body.get("password", "")))
        if not result:
            raise HTTPException(401, "wrong email or password")
        return result

    @api()
    def me(user, body, request):
        return user

    @api("host")
    def overview(user, body, request):
        with ctx.db() as db:
            return {"polls": polls.list_polls(db), "groups": sessions.group_sizes(db),
                    "sessions": sessions.list_sessions(db)}

    @api("host")
    def start_session(user, body, request):
        with ctx.db() as db:
            sid = sessions.start_session(db, r, body.get("poll_id"), str(body.get("group", "")))
        return {"session_id": sid}

    @api("host")
    def session_view(user, body, request):
        with ctx.db() as db:
            view = live.host_view(db, r, sid_of(request))
        if view is None:
            raise HTTPException(404, f"no session {sid_of(request)}")
        return view

    @api("host")
    def next_question(user, body, request):
        with ctx.db() as db:
            return {"ended": sessions.next_question(db, r, sid_of(request)) is None}

    @api("host")
    def end_session(user, body, request):
        with ctx.db() as db:
            sessions.end_session(db, r, sid_of(request))
        return {"ended": True}

    def summary_of(sid):
        with ctx.db() as db:
            if sessions.session_info(db, sid) is None:
                raise HTTPException(404, f"no session {sid}")
            flush(db, r, sid)  # a running session: bring SQLite up to date first
            return session_summary(db, sid)

    @api("host")
    def summary(user, body, request):
        return summary_of(sid_of(request))

    @api("host")
    def export(user, body, request):
        sid, kind = sid_of(request), request.path_params["kind"]
        if kind not in exports.KINDS:
            raise HTTPException(404, "unknown export")
        return Response(exports.render(summary_of(sid), kind), media_type=exports.MEDIA_TYPES[kind],
                        headers={"Content-Disposition": f'attachment; filename="{exports.filename(sid, kind)}"'})

    host = "/api/host/sessions/{sid:int}"
    return [
        Route("/api/login", login, methods=["POST"]),
        Route("/api/me", me),
        Route("/api/host/overview", overview),
        Route("/api/host/sessions", start_session, methods=["POST"]),
        Route(host, session_view),
        Route(host + "/next", next_question, methods=["POST"]),
        Route(host + "/end", end_session, methods=["POST"]),
        Route(host + "/summary", summary),
        Route(host + "/export/{kind}", export),
    ]
