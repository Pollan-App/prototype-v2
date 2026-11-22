"""A background thread that keeps SQLite up to date with the answers in Redis."""
import logging
import threading

from . import config
from .db import connect
from .sessions import running_session_ids
from .flush import flush

log = logging.getLogger("pollan")


class Flusher(threading.Thread):
    """Every `interval` seconds, flushes the Redis answers of every running session into SQLite."""

    def __init__(self, db_path, r, interval=None):
        super().__init__(daemon=True)
        self.db_path, self.r = db_path, r
        self.interval = config.FLUSH_INTERVAL if interval is None else interval
        self._halt = threading.Event()

    def run(self):
        db = connect(self.db_path, init=False)
        while not self._halt.wait(self.interval):
            try:
                for sid in running_session_ids(db):
                    flush(db, self.r, sid)
            except Exception:
                log.exception("flush failed")
        db.close()

    def stop(self):
        self._halt.set()
        if self.is_alive():
            self.join()
