import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DB_PATH = Path(os.environ.get("POLLAN_DB", ROOT / "pollan.db"))
REDIS_URL = os.environ.get("POLLAN_REDIS", "redis://localhost:6379/0")
EXPORT_DIR = Path(os.environ.get("POLLAN_EXPORTS", ROOT / "exports"))
REDIS_DIR = Path(os.environ.get("POLLAN_REDIS_DIR", ROOT / "redis-data"))  # where `init` keeps the AOF and log

USERS_SQL = ROOT / "test-data" / "users.txt"
GROUPS_SQL = ROOT / "test-data" / "groups.sql"

FLUSH_INTERVAL = float(os.environ.get("POLLAN_FLUSH", 2))  # seconds between Redis -> SQLite flushes
FRQ_MAX_CHARS = 512

ANSWER_WINDOW = 10  # simulated students answer within this many seconds of a question opening
ANSWER_RATE = 0.9  # fraction of simulated students that answer a question
