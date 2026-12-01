"""/auth/*, /groups, /participants, and what every router uses: the guards, `read_json` and `in_db`."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection

from src.errors import BadRequest, Forbidden, Unauthorized
from src.logic import accounts
from src.logic.accounts import Account
from src.storage import sqlite

LOOPBACK = ("127.0.0.1", "::1")

router = APIRouter()


# ---- what every router uses ----

async def read_json(request: Request) -> dict:
    """The request body as a JSON object. Its fields are validated in `logic`."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        raise BadRequest("the request body is not valid JSON") from None
    if not isinstance(body, dict):
        raise BadRequest("the request body must be a JSON object")
    return body


async def in_db(request: HTTPConnection, function, *args):
    """`function(conn, *args)` on a new connection, in FastAPI's worker threads.

    That pool is apart from the one the live path uses (`sqlite.run`), so sign-ins, which spend a
    while hashing passwords, never hold up answers or the flush.
    """
    return await run_in_threadpool(sqlite.call, request.app.state.db_path, function, *args)


# ---- guards: use as Depends(...); FastAPI runs these plain functions in its worker threads ----

def bearer_token(request: Request):
    """The token in `Authorization: Bearer <token>`, or None."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer":
        return None
    return token.strip() or None


def signed_in(request: Request) -> Account:
    token = bearer_token(request)
    account = None if token is None else sqlite.call(request.app.state.db_path, accounts.account_for_token, token)
    if account is None:
        raise Unauthorized("sign in to continue")
    return account


def host_only(account: Account = Depends(signed_in)) -> Account:
    if account.role != "host":
        raise Forbidden("only the host can do this")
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
        sqlite.call(request.app.state.db_path, accounts.logout, token)
    return Response(status_code=204)


@router.get("/auth/me")
def me(account: Account = Depends(signed_in)):
    return asdict(account)


# ---- /groups and /participants ----

@router.get("/groups", dependencies=[Depends(host_only)])
async def list_groups(request: Request):
    return await in_db(request, accounts.list_groups)


@router.post("/groups", status_code=201, dependencies=[Depends(host_only)])
async def create_group(request: Request):
    body = await read_json(request)
    return await in_db(request, accounts.create_group, body)


@router.get("/groups/{group_id}", dependencies=[Depends(host_only)])
async def get_group(request: Request, group_id: int):
    return await in_db(request, accounts.get_group, group_id)


@router.patch("/groups/{group_id}", dependencies=[Depends(host_only)])
async def rename_group(request: Request, group_id: int):
    body = await read_json(request)
    return await in_db(request, accounts.rename_group, group_id, body)


@router.put("/groups/{group_id}/members", dependencies=[Depends(host_only)])
async def set_members(request: Request, group_id: int):
    body = await read_json(request)
    return await in_db(request, accounts.set_members, group_id, body)


@router.delete("/groups/{group_id}", status_code=204, dependencies=[Depends(host_only)])
async def delete_group(request: Request, group_id: int):
    await in_db(request, accounts.delete_group, group_id)
    return Response(status_code=204)


@router.get("/participants", dependencies=[Depends(host_only)])
async def list_participants(request: Request):
    return await in_db(request, accounts.list_participants)
