import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the repository (this file is pollan/core/config.py)

DB_PATH = Path(os.environ.get("POLLAN_DB", ROOT / "pollan.db"))
REDIS_URL = os.environ.get("POLLAN_REDIS", "redis://localhost:6379/0")
EXPORT_DIR = Path(os.environ.get("POLLAN_EXPORTS", ROOT / "exports"))
REDIS_DIR = Path(os.environ.get("POLLAN_REDIS_DIR", ROOT / "redis-data"))  # where `init` keeps the AOF and log

SEED_DIR = ROOT / "seed"  # fake users, groups and the sample poll
USERS_SQL = SEED_DIR / "users.sql"
GROUPS_SQL = SEED_DIR / "groups.sql"

FLUSH_INTERVAL = float(os.environ.get("POLLAN_FLUSH", 2))  # seconds between Redis -> SQLite flushes
FRQ_MAX_CHARS = 512

# logins
TOKEN_TTL_HOURS = 12
EMAIL_DOMAIN = os.environ.get("POLLAN_EMAIL_DOMAIN", "stevens.edu")  # self-registration needs an @this email
PASSWORD_MIN, PASSWORD_MAX = 8, 128

# web app
# /docs and /redoc load their scripts from a CDN, so they only work with internet access (e.g. on a laptop)
API_DOCS = os.environ.get("POLLAN_API_DOCS", "") not in ("", "0")

# websockets
WS_AUTH_TIMEOUT = 10.0  # seconds a socket has to send its auth message
WS_MAX_MESSAGE = 8192  # characters; longer messages are refused
FINGERPRINT_MAX = 128
RESULTS_INTERVAL = 0.25  # the host gets live results at most this often
# "alert" tells the host when one device answers as two students; "block" also refuses the second student
FINGERPRINT_POLICY = os.environ.get("POLLAN_FINGERPRINT_POLICY", "alert")
if FINGERPRINT_POLICY not in ("alert", "block"):
    raise SystemExit("POLLAN_FINGERPRINT_POLICY must be 'alert' or 'block'")
