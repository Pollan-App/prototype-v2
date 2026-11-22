"""Accounts: register, sign in, sign out, and who am I."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from ...core.security import hash_token
from ..deps import bearer_token, current_user, get_ctx
from ..schemas import LoginBody, RegisterBody

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", status_code=201)
def register(body: RegisterBody | None = None, ctx=Depends(get_ctx)):
    """Create a user. The email must be in POLLAN_EMAIL_DOMAIN; hosts are seeded, never registered."""
    body = body or RegisterBody()
    return ctx.auth.register(body.email, body.password, body.first_name, body.last_name)


@router.post("/login")
def login(body: LoginBody | None = None, ctx=Depends(get_ctx)):
    """{"token", "email", "role", "name", "expires_at"}; tokens last config.TOKEN_TTL_HOURS."""
    body = body or LoginBody()
    result = ctx.auth.login(body.email, body.password)
    if not result:
        raise HTTPException(401, "wrong email or password")
    return result


@router.post("/logout", status_code=204, dependencies=[Depends(current_user)])
async def logout(token: str = Depends(bearer_token), ctx=Depends(get_ctx)):
    """Delete the token and close every websocket opened with it."""
    await run_in_threadpool(ctx.auth.logout, token)
    await ctx.hub.kick(hash_token(token))


@router.get("/me")
def me(user=Depends(current_user)):
    return user
