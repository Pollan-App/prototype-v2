"""/sessions."""

from fastapi import APIRouter, Depends, Request

from src.api.accounts import host_only, host_or_loopback, signed_in
from src.api.app import in_db, read_json
from src.logic import results, sessions
from src.logic.accounts import Account

router = APIRouter()


def _with_present(conn, session):
    return {**session, "present": results.present_count(conn, session["session_id"])}


def _list(conn):
    return [_with_present(conn, session) for session in sessions.list_sessions(conn)]


def _one(conn, session_id):
    return _with_present(conn, sessions.get_listing(conn, session_id))


def _live(request):
    """What every change to the running session needs."""
    state = request.app.state
    return state.db_path, state.redis, state.flush_lock


@router.get("/sessions", dependencies=[Depends(host_only)])
async def list_sessions(request: Request):
    return await in_db(request, _list)


@router.post("/sessions", status_code=201, dependencies=[Depends(host_only)])
async def start_session(request: Request):
    body = await read_json(request)
    session_id = await sessions.start(*_live(request), request.app.state.config, body)
    return await in_db(request, _one, session_id)


@router.get("/sessions/current")
async def current_session(request: Request, account: Account = Depends(signed_in)):
    return await in_db(request, sessions.current_for, account)


@router.post("/sessions/current/next", dependencies=[Depends(host_only)])
async def next_question(request: Request):
    return await sessions.next_question(*_live(request))


@router.post("/sessions/current/end", dependencies=[Depends(host_or_loopback)])
async def end_session(request: Request):
    return await sessions.end(*_live(request))
