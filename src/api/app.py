"""Builds the app: error format, startup and shutdown, the event hub, the pages, static files, /info and
/server/stop."""

import asyncio
import json
import logging
import socket
from contextlib import asynccontextmanager, closing, contextmanager, suppress
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.requests import HTTPConnection

from src.errors import BadRequest, PollanError
from src.logic.accounts import delete_expired_tokens
from src.logic.sessions import resume_on_startup
from src.storage import keys
from src.storage.flush import flush_loop, flush_running
from src.storage.sqlite import connect, init_db

STATIC_DIR = Path(__file__).resolve().parents[2] / "static"

RESUBSCRIBE_SECONDS = 0.5

logger = logging.getLogger(__name__)


class EventHub:
    """The app's one subscription to the live events, fanned out to a queue per websocket.

    Each time the subscription is (re)made, every queue gets `{"type": "resync"}`, since events may
    have been missed.
    """

    def __init__(self, redis):
        self.redis = redis
        self.subscribed = asyncio.Event()
        self._queues = {}  # queue -> the event types it wants, or None for all

    @contextmanager
    def listen(self, types=None):
        """A queue that receives the events of these types from now on."""
        queue = asyncio.Queue()
        self._queues[queue] = types
        try:
            yield queue
        finally:
            del self._queues[queue]

    def _send(self, event):
        for queue, types in self._queues.items():
            if types is None or event["type"] in types:
                queue.put_nowait(event)

    async def run(self):
        """Reads events until cancelled. While Redis is down it keeps trying, and sockets stay open."""
        while True:
            try:
                async with self.redis.pubsub() as pubsub:
                    await pubsub.subscribe(keys.EVENTS)
                    async for message in pubsub.listen():
                        if message["type"] == "subscribe":
                            self.subscribed.set()
                            self._send({"type": "resync"})
                        elif message["type"] == "message":
                            self._send(json.loads(message["data"]))
            except Exception:
                logger.warning("the event subscription failed; subscribing again", exc_info=True)
            await asyncio.sleep(RESUBSCRIBE_SECONDS)


def create_app(config, data_dir, redis):
    """`data_dir` holds pollan.db. `redis` is an asyncio Redis client, owned by the caller.

    Whoever runs the app sets `app.state.request_stop`, which /server/stop calls.
    """
    from src.api import accounts, polls, sessions, sockets  # here, because the routers import from this module

    @asynccontextmanager
    async def lifespan(app):
        init_db(app.state.db_path)
        with closing(connect(app.state.db_path)) as conn:
            delete_expired_tokens(conn)
        app.state.flush_lock = asyncio.Lock()
        await resume_on_startup(app.state.db_path, app.state.redis)
        app.state.connected = 0  # participant sockets open right now
        app.state.hub = EventHub(app.state.redis)
        listener = asyncio.create_task(app.state.hub.run())
        with suppress(TimeoutError):  # so no event is published before anyone listens
            await asyncio.wait_for(app.state.hub.subscribed.wait(), 2)
        flusher = asyncio.create_task(flush_loop(app))
        try:
            yield
        finally:
            async with app.state.flush_lock:  # so a flush in progress finishes first
                flusher.cancel()
            listener.cancel()
            for task in (flusher, listener):
                with suppress(asyncio.CancelledError):
                    await task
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


async def in_db(request: HTTPConnection, function, *args):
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
