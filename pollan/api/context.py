"""What the web handlers share: the Redis connection, SQLite access, the event hub and logins."""
from contextlib import closing

from ..core.auth import Auth
from ..core.db import connect
from .hub import Hub


class AppContext:
    def __init__(self, db_path, r, student_url=None):
        self.db_path, self.r = db_path, r
        self.student_url = student_url  # the address students open, shown on the pages (None: the page's own)
        self.hub = Hub(r)
        self.auth = Auth(self.db)

    def db(self):
        """A fresh SQLite connection, closed when the `with` block ends (handlers run in worker threads)."""
        return closing(connect(self.db_path, init=False))

    def request_db(self):
        """A connection for one HTTP request (see deps.get_db), allowed to move between worker threads."""
        return closing(connect(self.db_path, init=False, check_same_thread=False))
