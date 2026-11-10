"""Logging in: a token per login, kept in Redis for TOKEN_TTL seconds."""
import json
import secrets

TOKEN_TTL = 12 * 3600  # seconds a login stays valid


class Auth:
    def __init__(self, r, db):
        self.r, self.db = r, db  # db() returns a context manager yielding a SQLite connection

    def login(self, email, password):
        """{"token", "email", "role", "name"} for a correct email and password, else None."""
        with self.db() as db:
            row = db.execute("SELECT first_name, last_name, role, hashed_pass FROM users WHERE email = ?",
                             (email,)).fetchone()
        # the demo passwords are fake placeholders compared as plain text; real hashing comes later
        if not row or not secrets.compare_digest(row["hashed_pass"].encode(), password.encode()):
            return None
        user = {"email": email, "role": row["role"], "name": f"{row['first_name']} {row['last_name']}"}
        token = secrets.token_urlsafe(24)
        self.r.set(f"auth:{token}", json.dumps(user), ex=TOKEN_TTL)
        return {"token": token, **user}

    def user(self, token):
        """The user a token belongs to, or None."""
        raw = self.r.get(f"auth:{token}") if token else None
        return json.loads(raw) if raw else None
