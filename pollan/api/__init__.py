"""The web app (FastAPI): students answer over websockets, the host runs sessions from a dashboard.

Students open `/`, the host opens `/host`. All the real work is in `polls`, `sessions`, `live`, `summary` and
`exports`; this package is only transport:

    app.py       builds the app: pages, static files, the {"error": ...} format, start-up and shutdown
    deps.py      shared dependencies: the context, a SQLite connection, the signed-in user, the session in the path
    schemas.py   request bodies
    routers/     the endpoints, one file per resource:
                   auth.py (/auth/*), info.py (/info), groups.py (/groups), polls.py (/polls),
                   questions.py (/questions/*), sessions.py (/sessions/*), results.py (/sessions/{id}/summary,
                   responses and exports), live.py (the websockets /ws/session/{id} and /ws/session/{id}/host)
    hub.py       turns Redis events into wake-ups for the sockets (this is what makes updates live)
    context.py   what the handlers share (Redis, SQLite, the hub, logins)
"""
from .app import create_app

__all__ = ["create_app"]
