"""Accounts and logins: registering, signing in and out, and finding the user a token belongs to.

A login is a random token; the database keeps only its SHA-256 (see `security`) and when it expires.
"""
import re
import sqlite3
from datetime import datetime, timedelta, timezone

from . import config
from .errors import Conflict, Invalid
from .security import hash_password, hash_token, new_token, verify_password

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _now():
    return datetime.now(timezone.utc)


class Auth:
    def __init__(self, db):
        self.db = db  # db() returns a context manager yielding a SQLite connection

    def register(self, email, password, first_name, last_name):
        """Create a regular user. Hosts are seeded, never registered."""
        email = str(email or "").strip().lower()
        first, last = str(first_name or "").strip(), str(last_name or "").strip()
        password = str(password or "")
        if not EMAIL.match(email):
            raise Invalid("Enter a valid email address.")
        if not email.endswith("@" + config.EMAIL_DOMAIN):
            raise Invalid(f"Use your @{config.EMAIL_DOMAIN} email.")
        if not (config.PASSWORD_MIN <= len(password) <= config.PASSWORD_MAX):
            raise Invalid(f"The password needs {config.PASSWORD_MIN} to {config.PASSWORD_MAX} characters.")
        if not (0 < len(first) <= 100 and 0 < len(last) <= 100):
            raise Invalid("Enter your first and last name.")
        try:
            with self.db() as db, db:
                db.execute("INSERT INTO users (email, hashed_pass, first_name, last_name, role) "
                           "VALUES (?, ?, ?, ?, 'user')", (email, hash_password(password), first, last))
        except sqlite3.IntegrityError:
            raise Conflict("An account with this email already exists.")
        return {"email": email, "first_name": first, "last_name": last, "role": "user"}

    def login(self, email, password):
        """{"token", "email", "role", "name", "expires_at"} for a correct email and password, else None."""
        email = str(email or "").strip().lower()
        with self.db() as db:
            row = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if not verify_password(row["hashed_pass"] if row else None, str(password or "")):
                return None
            token, expires = new_token(), _now() + timedelta(hours=config.TOKEN_TTL_HOURS)
            with db:
                db.execute("DELETE FROM tokens WHERE expires_at <= ?", (_iso(_now()),))
                db.execute("INSERT INTO tokens (token_hash, email, expires_at) VALUES (?, ?, ?)",
                           (hash_token(token), email, _iso(expires)))
        return {"token": token, **self._user(row), "expires_at": _iso(expires)}

    def logout(self, token):
        with self.db() as db, db:
            db.execute("DELETE FROM tokens WHERE token_hash = ?", (hash_token(token),))

    def user(self, token):
        """The user a token belongs to ({"email", "role", "name"}), or None if it is unknown or expired."""
        if not token or not isinstance(token, str):
            return None
        with self.db() as db:
            row = db.execute(
                "SELECT u.* FROM tokens t JOIN users u ON u.email = t.email "
                "WHERE t.token_hash = ? AND t.expires_at > ?", (hash_token(token), _iso(_now()))).fetchone()
        return self._user(row) if row else None

    @staticmethod
    def _user(row):
        return {"email": row["email"], "role": row["role"], "name": f"{row['first_name']} {row['last_name']}"}
