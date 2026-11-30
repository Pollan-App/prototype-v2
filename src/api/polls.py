"""/polls."""

from fastapi import APIRouter, Depends, Request, Response

from src.api.accounts import host_only
from src.api.app import in_db, read_json
from src.logic import polls
from src.logic.accounts import Account

router = APIRouter()


@router.get("/polls", dependencies=[Depends(host_only)])
async def list_polls(request: Request):
    return await in_db(request, polls.list_polls)


@router.post("/polls", status_code=201)
async def create_poll(request: Request, host: Account = Depends(host_only)):
    body = await read_json(request)
    return await in_db(request, polls.create, host.email, body)


@router.get("/polls/{poll_id}", dependencies=[Depends(host_only)])
async def get_poll(request: Request, poll_id: int):
    return await in_db(request, polls.get, poll_id)


@router.put("/polls/{poll_id}", dependencies=[Depends(host_only)])
async def replace_poll(request: Request, poll_id: int):
    body = await read_json(request)
    return await in_db(request, polls.replace, poll_id, body)


@router.patch("/polls/{poll_id}", dependencies=[Depends(host_only)])
async def rename_poll(request: Request, poll_id: int):
    body = await read_json(request)
    return await in_db(request, polls.rename, poll_id, body)


@router.delete("/polls/{poll_id}", status_code=204, dependencies=[Depends(host_only)])
async def delete_poll(request: Request, poll_id: int):
    await in_db(request, polls.delete, poll_id)
    return Response(status_code=204)


@router.post("/polls/{poll_id}/duplicate", status_code=201)
async def duplicate_poll(request: Request, poll_id: int, host: Account = Depends(host_only)):
    body = await read_json(request) if await request.body() else {}  # the body is optional
    return await in_db(request, polls.duplicate, host.email, poll_id, body)
