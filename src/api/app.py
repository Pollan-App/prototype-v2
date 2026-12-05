"""Builds the app: error format, startup and shutdown, the pages, static files, /info and /server/stop."""

import asyncio
import logging
import socket
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from src.api import accounts, polls, sessions, sockets
from src.errors import PollanError
from src.logic.accounts import delete_expired_tokens
from src.logic.sessions import resume_on_startup
from src.storage import sqlite
from src.storage.flush import flush_loop, flush_running

STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

logger = logging.getLogger(__name__)


def create_app(config, data_dir, redis):
    """`data_dir` holds pollan.db. `redis` is an asyncio Redis client, owned by the caller.

    Whoever runs the app sets `app.state.request_stop`, which /server/stop calls.
    """

    @asynccontextmanager
    async def lifespan(app):
        state = app.state
        sqlite.init_db(state.db_path)
        sqlite.call(state.db_path, delete_expired_tokens)
        state.flush_lock = asyncio.Lock()
        await resume_on_startup(state.db_path, redis)
        state.connected = 0  # participant sockets open right now
        state.hub = sockets.EventHub(redis)
        listener = asyncio.create_task(state.hub.run())
        with suppress(TimeoutError):  # so no event is published before anyone listens
            await asyncio.wait_for(state.hub.subscribed.wait(), 2)
        flusher = asyncio.create_task(
            flush_loop(redis, state.db_path, state.flush_lock, config.flush_interval_seconds))
        try:
            yield
        finally:
            async with state.flush_lock:  # so a flush in progress finishes first
                flusher.cancel()
            listener.cancel()
            for task in (flusher, listener):
                with suppress(asyncio.CancelledError):
                    await task
            try:  # save what Redis still holds of a running session; shutting down goes on if that fails
                await flush_running(redis, state.db_path, state.flush_lock)
            except Exception:
                logger.warning("the final flush failed", exc_info=True)

    # no generated docs and no slash redirects: every unknown path is a 404 in the error format
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    # Behind nginx every connection comes from 127.0.0.1; the client is the one nginx names in X-Forwarded-For,
    # so the loopback check sees the real client. Nobody else may forward (spec: *Deployment assumptions*).
    # It lives here rather than in uvicorn's flag so the tests take the same path as production.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="127.0.0.1")
    app.state.config = config
    app.state.db_path = Path(data_dir) / "pollan.db"
    app.state.redis = redis

    app.add_exception_handler(PollanError, _pollan_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(HTTPException, _http_error)

    @app.get("/")
    def participant_page():
        return FileResponse(STATIC_DIR / "participant.html")

    @app.get("/host")
    def host_page():
        return FileResponse(STATIC_DIR / "host.html")

    @app.get("/info")
    def info():
        return {"participant_url": participant_url(config)}

    @app.post("/server/stop", status_code=202, dependencies=[Depends(accounts.host_or_loopback)])
    def stop(background: BackgroundTasks):
        background.add_task(app.state.request_stop)  # runs once the response has been sent
        return {"stopping": True}

    app.include_router(accounts.router)
    app.include_router(polls.router)
    app.include_router(sessions.router)
    app.include_router(sockets.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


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


def participant_url(config):
    """The address participants open: `public_url`, else one on the LAN, else None."""
    return config.public_url or _lan_url(config.port)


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
