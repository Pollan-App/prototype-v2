"""Builds the app: error format, startup, the pages, static files and /info."""

import socket
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from src.errors import BadRequest, NotFound, PollanError
from src.storage.sqlite import init_db

STATIC_DIR = Path(__file__).resolve().parents[2] / "static"


def create_app(config, data_dir, redis):
    """`data_dir` holds pollan.db. `redis` is an asyncio Redis client, owned by the caller."""

    @asynccontextmanager
    async def lifespan(app):
        init_db(app.state.db_path)
        yield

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

    # placeholder until Phase 2 builds sign-in: it only reads the body, so malformed JSON is already a 400
    @app.post("/auth/login")
    async def login(request: Request):
        await read_json(request)
        raise NotFound("sign-in is not built yet")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


async def read_json(request: Request) -> dict:
    """The request body as a JSON object. Its fields are validated in `logic`."""
    try:
        body = await request.json()
    except (ValueError, RecursionError):
        raise BadRequest("the request body is not valid JSON") from None
    if not isinstance(body, dict):
        raise BadRequest("the request body must be a JSON object")
    return body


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
