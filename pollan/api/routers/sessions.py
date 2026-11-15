"""Running a session: start it, find it, follow it, move to the next question, end it.

Results and exports of a session are in results.py; the live channels are in live.py.
"""
import json

from fastapi import APIRouter, Depends, HTTPException

from ...core import keys, sessions
from ..deps import current_user, get_ctx, get_db, require_host, session_info
from ..schemas import StartSessionBody

router = APIRouter(prefix="/sessions", tags=["sessions"])


def current_question(r, sid):
    """The open question as students see it (no correct answers), or None between questions."""
    raw = r.hget(keys.state(sid), "question")
    return json.loads(raw) if raw and r.hget(keys.state(sid), "current_question_id") else None


@router.get("", dependencies=[Depends(require_host)])
def list_sessions(db=Depends(get_db)):
    """Every session, newest first."""
    return sessions.list_sessions(db)


@router.post("", status_code=201, dependencies=[Depends(require_host)])
def start_session(body: StartSessionBody, db=Depends(get_db), ctx=Depends(get_ctx)):
    """Start a session of the poll for the group (null: open to everyone) and open question 1."""
    sid = sessions.start_session(db, ctx.r, body.poll_id, body.group_name)
    info = sessions.session_info(db, sid)
    return {"session_id": sid, "poll_id": info["poll_id"], "group_name": info["group_name"],
            "status": info["status"], "current_question": current_question(ctx.r, sid)}


# declared before /{sid} so "current" is never read as a session id (the :int converter also guarantees it)
@router.get("/current")
def my_session(user=Depends(current_user), db=Depends(get_db)):
    """The session this user should join now ({"session_id": null} if there is none)."""
    sid = sessions.find_running_session(db, user["email"])
    info = sessions.session_info(db, sid) if sid else None
    return {"session_id": sid, "title": info and info["title"], "group_name": info and info["group_name"]}


@router.get("/{sid:int}")
def session_status(user=Depends(current_user), info=Depends(session_info), db=Depends(get_db),
                   ctx=Depends(get_ctx)):
    """Status, the open question and how many students are connected. Hosts, or members of the session."""
    sid = info["session_id"]
    if user["role"] != "host" and not sessions.may_join(db, sid, user["email"]):
        raise HTTPException(403, "you are not in this session's group")
    running = info["status"] == "running"
    if running:
        sessions.ensure_live(db, ctx.r, sid)  # Redis may have lost the session
    return {**info, "current_question": current_question(ctx.r, sid) if running else None,
            "connected_students": len(ctx.hub.connected_emails(sid))}


@router.post("/{sid:int}/next", dependencies=[Depends(require_host)])
def next_question(sid: int, db=Depends(get_db), ctx=Depends(get_ctx)):
    """Close the open question and open the next. 409 on the last question: end the session instead."""
    if (sessions.session_info(db, sid) or {}).get("status") == "running":
        sessions.ensure_live(db, ctx.r, sid)
    sessions.next_question(db, ctx.r, sid)
    return {"session_id": sid, "current_question": current_question(ctx.r, sid)}


@router.post("/{sid:int}/stop", dependencies=[Depends(require_host)])
def stop_session(info=Depends(session_info), db=Depends(get_db), ctx=Depends(get_ctx)):
    """End the session: flush every answer to SQLite and drop its Redis keys. 409 if it already ended."""
    if info["status"] != "running":
        raise HTTPException(409, "this session has already ended")
    sessions.end_session(db, ctx.r, info["session_id"])
    return {"session_id": info["session_id"], "status": "ended"}
