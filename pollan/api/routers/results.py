"""A session's results and its downloads. Host only; a running session is flushed to SQLite first."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from ...core import exports
from ...core.summary import responses, session_summary
from ..deps import flushed_session, get_db, require_host

router = APIRouter(prefix="/sessions/{sid:int}", tags=["results"], dependencies=[Depends(require_host)])


def attachment(content, media_type, name):
    return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/summary")
def summary(info=Depends(flushed_session), db=Depends(get_db)):
    """Scores, tallies, word counts, attendance and the device report."""
    return session_summary(db, info["session_id"])


@router.get("/responses")
def session_responses(info=Depends(flushed_session), db=Depends(get_db)):
    """Every answer, as readable text with is_correct."""
    return responses(db, session_id=info["session_id"])


@router.get("/export.csv")
def export_answers(info=Depends(flushed_session), db=Depends(get_db)):
    """The raw answers as a CSV (session_<id>_answers.csv)."""
    sid = info["session_id"]
    return attachment(exports.answers_csv(responses(db, session_id=sid)), "text/csv", f"session_{sid}_answers.csv")


@router.get("/export/{kind}")
def export(kind: str, info=Depends(flushed_session), db=Depends(get_db)):
    """The results CSV, the attendance CSV or the Excel workbook (kind: results | attendance | xlsx)."""
    if kind not in exports.KINDS:
        raise HTTPException(404, "unknown export")
    sid = info["session_id"]
    return attachment(exports.render(session_summary(db, sid), kind), exports.MEDIA_TYPES[kind],
                      exports.filename(sid, kind))
