"""Public facts the pages show before anyone signs in."""
from fastapi import APIRouter, Depends, Request

from ..deps import get_ctx

router = APIRouter(tags=["info"])


@router.get("/info")
def info(request: Request, ctx=Depends(get_ctx)):
    """The address students should open (what `serve` printed), for the pages' header."""
    return {"student_url": ctx.student_url or str(request.base_url).rstrip("/")}
