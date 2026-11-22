"""Polls (uploaded question lists). Host only. Uploading a poll is POST /questions, in questions.py."""
from fastapi import APIRouter, Depends

from ...core import polls
from ..deps import get_db, require_host

router = APIRouter(prefix="/polls", tags=["polls"], dependencies=[Depends(require_host)])


@router.get("")
def list_polls(db=Depends(get_db)):
    """Every poll with its question count, by title."""
    return polls.list_polls(db)
