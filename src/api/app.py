"""Builds the app: error format, startup and shutdown, the pages, static files, /info and /server/stop."""

import asyncio
import logging
import socket
from contextlib import asynccontextmanager, closing, suppress
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from src.errors import BadRequest, PollanError
from src.logic.accounts import delete_expired_tokens
from src.logic.sessions import resume_on_startup
from src.storage.flush import flush_loop, flush_running
from src.storage.sqlite import connect, init_db

STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

logger = logging.getLogger(__name__)


def create_app(config, data_dir, redis):
    """`data_dir` holds pollan.db. `redis` is an asyncio Redis client, owned by the caller.

    Whoever runs the app sets `app.state.request_stop`, which /server/stop calls.
    """
    from src.api import accounts, polls, sessions  # here, because the routers import from this module

    @asynccontextmanager
    async def lifespan(app):
        init_db(app.state.db_path)
        with closing(connect(app.state.db_path)) as conn:
            delete_expired_tokens(conn)
        app.state.flush_lock = asyncio.Lock()
        await resume_on_startup(app.state.db_path, app.state.redis)
        flusher = asyncio.create_task(flush_loop(app))
        try:
            yield
        finally:
            async with app.state.flush_lock:  # so a flush in progress finishes first
                flusher.cancel()
            with suppress(asyncio.CancelledError):
                await flusher
            await _final_flush(app)

    # no generated docs and no slash redirects: every unknown path is a 404 in the error format
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.state.config = config
    app.state.db_path = Path(data_dir) / "pollan.db"
    app.state.redis = redis

    app.add_exception_handler(PollanError, _pollan_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(HTTPException, _http_error)

    @app.get("/")
    def participant_page():
        return FileResponse(STATIC_DIR / "student.html")

    @app.get("/host")
    def host_page():
        return FileResponse(STATIC_DIR / "host.html")

    @app.get("/info")
    def info():
        return {"participant_url": config.public_url or _lan_url(config.port)}

    @app.post("/server/stop", status_code=202, dependencies=[Depends(accounts.host_or_loopback)])
    def stop(background: BackgroundTasks):
        background.add_task(app.state.request_stop)  # runs once the response has been sent
        return {"stopping": True}

    app.include_router(accounts.router)
    app.include_router(polls.router)
    app.include_router(sessions.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


async def _final_flush(app):
    """Saves what Redis still holds of a running session. Shutting down goes on if that fails."""
    try:
        await flush_running(app.state.redis, app.state.db_path, app.state.flush_lock)
    except Exception:
        logger.warning("the final flush failed", exc_info=True)


async def read_json(request: Request) -> dict:
    """The request body as a JSON object. Its fields are validated in `logic`."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        raise BadRequest("the request body is not valid JSON") from None
    if not isinstance(body, dict):
        raise BadRequest("the request body must be a JSON object")
    return body


async def in_db(request: Request, function, *args):
    """`function(conn, *args)` on a new connection, in a worker thread so the event loop is never blocked."""

    def call():
        with closing(connect(request.app.state.db_path)) as conn:
            return function(conn, *args)

    return await run_in_threadpool(call)


def _error(status, message, field=None, headers=None):
    body = {"error": message}
    if field is not None:
        body["field"] = field
    return JSONResponse(body, status_code=status, headers=headers)


async def _pollan_error(request, exc):
    return _error(exc.status, exc.message, exc.field)


async def _validation_error(request, exc):
    """FastAPI's own validation (path and query parameters), which would otherwise answer 422."""
    errors = exc.errors()
    name = errors[0]["loc"][-1] if len(errors) == 1 else None
    if isinstance(name, str):
        return _error(400, f"invalid value for {name}", name)
    return _error(400, "invalid input")


async def _http_error(request, exc):
    """Unknown paths (404), wrong methods (405) and any other error raised by the framework."""
    return _error(exc.status_code, str(exc.detail), headers=exc.headers)


def _lan_url(port):
    """The address of this machine on the LAN, or None if it has none."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # picks the outgoing interface; UDP connect sends nothing
            ip = s.getsockname()[0]
    except OSError:
        return None
    if ip.startswith(("127.", "0.")):
        return None
    return f"http://{ip}:{port}/"
