"""Questions: upload a poll file, list, read, edit and delete questions, and every answer to one. Host only."""
from fastapi import APIRouter, Depends

from ...core import polls, sessions
from ...core.flush import flush
from ...core.summary import responses
from ..deps import get_ctx, get_db, require_host
from ..schemas import QuestionUpdate, UploadBody

router = APIRouter(prefix="/questions", tags=["questions"], dependencies=[Depends(require_host)])


@router.post("", status_code=201)
def upload(body: UploadBody, user=Depends(require_host), db=Depends(get_db)):
    """Save a poll from its markdown -> {"poll_id", "title", "questions"}. Parse errors name the line (422)."""
    poll_id = polls.upload_poll(db, body.markdown, user["email"])
    title = db.execute("SELECT title FROM polls WHERE poll_id = ?", (poll_id,)).fetchone()["title"]
    return {"poll_id": poll_id, "title": title, "questions": polls.list_questions(db, poll_id)}


@router.get("")
def list_questions(poll_id: str | None = None, db=Depends(get_db)):
    """Questions with their correct answers: one poll's (?poll_id=) or every poll's."""
    return polls.list_questions(db, int(poll_id) if poll_id and poll_id.isdigit() else None)


@router.get("/{qid:int}")
def read_question(qid: int, db=Depends(get_db)):
    return polls.get_question(db, qid)


@router.put("/{qid:int}")
def update_question(qid: int, body: QuestionUpdate | None = None, db=Depends(get_db)):
    """Change the fields sent. 409 once the question has been asked, or while its poll runs."""
    changes = body.model_dump(exclude_unset=True) if body else {}
    return polls.update_question(db, qid, changes)


@router.delete("/{qid:int}", status_code=204)
def delete_question(qid: int, db=Depends(get_db)):
    polls.delete_question(db, qid)


@router.get("/{qid:int}/responses")
def question_responses(qid: int, db=Depends(get_db), ctx=Depends(get_ctx)):
    """Every answer to the question, across sessions (running sessions are flushed first)."""
    polls.get_question(db, qid)  # 404 for an unknown question
    for sid in sessions.running_session_ids(db):
        flush(db, ctx.r, sid)
    return responses(db, question_id=qid)
