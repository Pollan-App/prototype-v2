"""Groups (classes) a session can be started for. Host only."""
from fastapi import APIRouter, Depends

from ...core import sessions
from ..deps import get_db, require_host

router = APIRouter(prefix="/groups", tags=["groups"], dependencies=[Depends(require_host)])


@router.get("")
def list_groups(db=Depends(get_db)):
    """Every group with its member count."""
    return sessions.group_sizes(db)
