"""The web app: students answer over websockets, the host runs sessions from a dashboard.

Students open `/`, the host opens `/host`. Both log in with a seeded account. All the real work is in
`sessions`, `live`, `summary` and `exports`; the web modules are only transport:

    web.py      wires the app together: pages, static files, error handling, start-up and shutdown
    routes.py   the HTTP endpoints
    sockets.py  the host and student websockets
    hub.py      turns Redis events into wake-ups for the sockets (this is what makes updates live)
    auth.py     logins
    context.py  what the handlers share (Redis, SQLite, the hub, auth)
"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .context import AppContext
from .errors import PollanError
from .flusher import Flusher
from .routes import build_routes
from .sockets import build_socket_routes

STATIC = Path(__file__).with_name("static")

# Browsers cache files without Cache-Control by guessing, so after an update a page can run against a stale
# common.js. "no-cache" means: always ask the server (static files answer with a cheap 304 when nothing changed).
NO_CACHE = {"Cache-Control": "no-cache"}


class Static(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(NO_CACHE)
        return response


def page(name):
    async def serve(request):
        return FileResponse(STATIC / name, headers=NO_CACHE)
    return serve


async def on_error(request, exc):
    return JSONResponse({"error": str(exc)}, status_code=exc.status)


async def on_http_error(request, exc):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


def create_app(db_path, r, flush_interval=None, student_url=None):
    """The app. `student_url` is the address students should open, shown on the pages."""
    ctx = AppContext(db_path, r, student_url)

    @asynccontextmanager
    async def lifespan(app):
        ctx.hub.start(asyncio.get_running_loop())
        saver = Flusher(db_path, r, flush_interval)
        saver.start()
        try:
            yield
        finally:
            saver.stop()
            ctx.hub.stop()

    return Starlette(
        routes=[
            Route("/", page("student.html")),
            Route("/host", page("host.html")),
            *build_routes(ctx),
            *build_socket_routes(ctx),
            Mount("/static", Static(directory=STATIC)),
        ],
        exception_handlers={PollanError: on_error, HTTPException: on_http_error},
        lifespan=lifespan,
    )
