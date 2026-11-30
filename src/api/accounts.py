"""/auth/*, and the guards every router uses."""

from contextlib import closing
from dataclasses import asdict

from fastapi import APIRouter, Depends, Request, Response

from src.api.app import in_db, read_json
from src.errors import Forbidden, Unauthorized
from src.logic import accounts
from src.logic.accounts import Account
from src.storage.sqlite import connect

LOOPBACK = ("127.0.0.1", "::1")

router = APIRouter()


# ---- guards: use as Depends(...) ----

def bearer_token(request: Request):
    """The token in `Authorization: Bearer <token>`, or None."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return None
    return token.strip() or None


def signed_in(request: Request) -> Account:
    token = bearer_token(request)
    account = None
    if token is not None:
        with closing(connect(request.app.state.db_path)) as conn:
            account = accounts.account_for_token(conn, token)
    if account is None:
        raise Unauthorized("sign in to continue")
    return account


def host_only(account: Account = Depends(signed_in)) -> Account:
    if account.role != "host":
        raise Forbidden("only the host can do this")
    return account


def participant_only(account: Account = Depends(signed_in)) -> Account:
    if account.role != "participant":
        raise Forbidden("only participants can do this")
    return account


def host_or_loopback(request: Request) -> None:
    """The host, or any request from this machine: the command line has no token (ADR 0002)."""
    if request.client is not None and request.client.host in LOOPBACK:
        return
    host_only(signed_in(request))


# ---- /auth ----

@router.post("/auth/register", status_code=201)
async def register(request: Request):
    body = await read_json(request)
    return await in_db(request, accounts.register, request.app.state.config, body)


@router.post("/auth/login")
async def login(request: Request):
    body = await read_json(request)
    return await in_db(request, accounts.login, request.app.state.config, body)


@router.post("/auth/logout", status_code=204)
def logout(request: Request):
    token = bearer_token(request)
    if token is not None:
        with closing(connect(request.app.state.db_path)) as conn:
            accounts.logout(conn, token)
    return Response(status_code=204)


@router.get("/auth/me")
def me(account: Account = Depends(signed_in)):
    return asdict(account)
