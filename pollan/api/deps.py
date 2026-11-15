"""FastAPI dependencies shared by the routers: the app context, a SQLite connection, the signed-in user and
the session named in the path.

Declare `Depends(current_user)` for any signed-in user and `Depends(require_host)` for host-only routes (host-only
routers put it in `dependencies=[...]` once). Router-level dependencies run before the endpoint's own, so a student
asking about a missing session gets 403, not 404.
"""
from fastapi import Depends, HTTPException, Request
from starlette.requests import HTTPConnection

from ..core import sessions
from ..core.flush import flush


def get_ctx(conn: HTTPConnection):
    """The AppContext the app was built with (Redis, SQLite, the hub, logins). Works for HTTP and websockets."""
    return conn.app.state.ctx


def get_db(ctx=Depends(get_ctx)):
    """A SQLite connection for this request, closed when the response is done."""
    with ctx.request_db() as db:
        yield db


def bearer_token(request: Request):
    """The token from `Authorization: Bearer <token>` ("" if there is none)."""
    return request.headers.get("authorization", "").removeprefix("Bearer ").strip()


def current_user(token: str = Depends(bearer_token), ctx=Depends(get_ctx)):
    """{"email", "role", "name"} of the signed-in user, or 401."""
    user = ctx.auth.user(token)
    if not user:
        raise HTTPException(401, "please sign in")
    return user


def require_host(user=Depends(current_user)):
    if user["role"] != "host":
        raise HTTPException(403, "hosts only")
    return user


def session_info(sid: int, db=Depends(get_db)):
    """The session in the path ({sid}), or 404."""
    info = sessions.session_info(db, sid)
    if info is None:
        raise HTTPException(404, f"no session {sid}")
    return info


def flushed_session(info=Depends(session_info), db=Depends(get_db), ctx=Depends(get_ctx)):
    """The session in the path, after bringing SQLite up to date with Redis (for results of a running session)."""
    flush(db, ctx.r, info["session_id"])
    return info
