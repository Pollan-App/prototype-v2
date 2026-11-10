import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DB_PATH = Path(os.environ.get("POLLAN_DB", ROOT / "pollan.db"))
REDIS_URL = os.environ.get("POLLAN_REDIS", "redis://localhost:6379/0")
EXPORT_DIR = Path(os.environ.get("POLLAN_EXPORTS", ROOT / "exports"))
REDIS_DIR = Path(os.environ.get("POLLAN_REDIS_DIR", ROOT / "redis-data"))  # where `init` keeps the AOF and log

SEED_DIR = ROOT / "seed"  # fake users, groups and the sample poll
USERS_SQL = SEED_DIR / "users.sql"
GROUPS_SQL = SEED_DIR / "groups.sql"

FLUSH_INTERVAL = float(os.environ.get("POLLAN_FLUSH", 2))  # seconds between Redis -> SQLite flushes
FRQ_MAX_CHARS = 512
