"""The FastAPI app: pages, static files, error format, start-up and shutdown, and the routers.

Errors always come back as {"error": message}, whatever raised them: a PollanError from the domain code (with its
own status), an HTTPException from a router, or a request FastAPI could not validate (400 if the body is not a JSON
object at all, 422 if a field is wrong).
"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..core import config
from ..core.errors import PollanError
from ..core.flusher import Flusher
from .context import AppContext
from .routers import auth, groups, info, live, polls, questions, results, sessions

STATIC = Path(__file__).resolve().parent.parent / "static"

# Browsers cache files without Cache-Control by guessing, so after an update a page can run against a stale
# common.js. "no-cache" means: always ask the server (static files answer with a cheap 304 when nothing changed).
NO_CACHE = {"Cache-Control": "no-cache"}

ROUTERS = (auth.router, info.router, groups.router, polls.router, questions.router, sessions.router,
           results.router, live.router)


class Static(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers.update(NO_CACHE)
        return response


# --- the {"error": message} format -------------------------------------------------------------

async def on_pollan_error(request, exc):
    return JSONResponse({"error": str(exc)}, status_code=exc.status)


async def on_http_error(request, exc):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


async def on_validation_error(request, exc):
    errors = exc.errors()
    whole_body = [e for e in errors if e["type"] == "json_invalid" or tuple(e["loc"]) == ("body",)]
    if whole_body:
        message = ("the body must be JSON" if whole_body[0]["type"] == "json_invalid"
                   else "the body must be a JSON object")
        return JSONResponse({"error": message}, status_code=400)
    message = "; ".join(f"{'.'.join(str(part) for part in e['loc'][1:]) or e['loc'][0]}: {e['msg']}"
                        for e in errors)
    return JSONResponse({"error": message}, status_code=422)


# --- the app -----------------------------------------------------------------------------------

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

    # The interactive docs load their scripts from a CDN, which the offline Pi can't reach: off unless asked for.
    docs = config.API_DOCS
    app = FastAPI(title="Pollan", lifespan=lifespan, docs_url="/docs" if docs else None,
                  redoc_url="/redoc" if docs else None, openapi_url="/openapi.json" if docs else None)
    app.state.ctx = ctx

    app.add_exception_handler(PollanError, on_pollan_error)
    app.add_exception_handler(StarletteHTTPException, on_http_error)
    app.add_exception_handler(RequestValidationError, on_validation_error)

    @app.get("/", include_in_schema=False)
    def student_page():
        return FileResponse(STATIC / "student.html", headers=NO_CACHE)

    @app.get("/host", include_in_schema=False)
    def host_page():
        return FileResponse(STATIC / "host.html", headers=NO_CACHE)

    for router in ROUTERS:
        app.include_router(router)
    app.mount("/static", Static(directory=STATIC), name="static")
    return app
