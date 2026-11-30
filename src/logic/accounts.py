"""Accounts, passwords and tokens (spec: *Accounts and login*).

First in the `logic` chain, so `now_iso` and `sort_people` live here for every later module.
"""

import hashlib
import secrets
import sqlite3
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from src.errors import BadRequest, Conflict, Unauthorized

MAX_PASSWORD_LENGTH = 128
MAX_NAME_LENGTH = 64

_hasher = PasswordHasher()


@dataclass(frozen=True)
class Account:
    email: str
    first_name: str
    last_name: str
    role: str


# ---- time and ordering ----

_clock_lock = threading.Lock()
_last_time = datetime.min.replace(tzinfo=timezone.utc)


def _iso(moment):
    """A UTC datetime as ISO 8601 with milliseconds and Z. These strings sort in time order."""
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def now_iso():
    """The server's time. Every value is later than the one before it, by at least a millisecond."""
    global _last_time
    with _clock_lock:
        now = datetime.now(timezone.utc)
        now = now.replace(microsecond=now.microsecond // 1000 * 1000)
        _last_time = max(now, _last_time + timedelta(milliseconds=1))
        return _iso(_last_time)


def sort_people(rows):
    """People (anything with "first_name" and "last_name" keys) by last name, then first name, ignoring case."""
    return sorted(rows, key=lambda p: (p["last_name"].casefold(), p["first_name"].casefold()))


# ---- the rules for each input ----

def _text(value, field):
    """`value`, if it is a string that can be stored. None means the input is missing."""
    if value is None:
        raise BadRequest(f"{field} is required", field)
    if type(value) is not str:
        raise BadRequest(f"{field} must be text", field)
    try:
        value.encode()  # JSON can carry half of a surrogate pair, which cannot be stored or hashed
    except UnicodeEncodeError:
        raise BadRequest(f"{field} has characters that are not text", field) from None
    return value


def normalize_email(email):
    return email.strip().lower()


def check_email(email, domain):
    """Checks a normalized email. An empty `domain` allows any."""
    local, at, host = email.partition("@")
    if not (local and at and host) or "@" in host:
        raise BadRequest("enter a valid email address", "email")
    if domain and host != domain.lower():
        raise BadRequest(f"the email address must end in @{domain}", "email")


def check_password(password, min_length):
    if not min_length <= len(password) <= MAX_PASSWORD_LENGTH:
        raise BadRequest(
            f"the password must be {min_length} to {MAX_PASSWORD_LENGTH} characters long", "password")


def check_name(value, field):
    """The trimmed name."""
    name = value.strip()
    if not 1 <= len(name) <= MAX_NAME_LENGTH:
        words = field.replace("_", " ")
        raise BadRequest(f"the {words} must be 1 to {MAX_NAME_LENGTH} characters long", field)
    return name


def _new_account(config, email, password, first_name, last_name, role):
    """The checked account and its password. Inputs are checked in this order."""
    email = normalize_email(_text(email, "email"))
    check_email(email, config.registration_email_domain)
    password = _text(password, "password")
    check_password(password, config.min_password_length)
    first_name = check_name(_text(first_name, "first_name"), "first_name")
    last_name = check_name(_text(last_name, "last_name"), "last_name")
    return Account(email, first_name, last_name, role), password


def _email_taken():
    return Conflict("this email is already registered", "email")


# ---- accounts ----

def register(conn, config, body):
    """Creates a participant and signs them in."""
    account, password = _new_account(
        config, body.get("email"), body.get("password"), body.get("first_name"), body.get("last_name"),
        "participant")
    password_hash = _hasher.hash(password)
    try:
        with conn:
            conn.execute(
                "INSERT INTO accounts (email, password_hash, first_name, last_name, role) VALUES (?, ?, ?, ?, ?)",
                (account.email, password_hash, account.first_name, account.last_name, account.role))
    except sqlite3.IntegrityError:
        raise _email_taken() from None
    return _signed_in_body(conn, account, config.token_ttl_hours)


def create_host(conn, config, email, first_name, last_name, password):
    """Creates the deployment's one host."""
    account, password = _new_account(config, email, password, first_name, last_name, "host")
    password_hash = _hasher.hash(password)
    try:
        with conn:
            # one statement, so two runs at once cannot make two hosts
            created = conn.execute(
                "INSERT INTO accounts (email, password_hash, first_name, last_name, role) "
                "SELECT ?, ?, ?, ?, 'host' WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE role = 'host')",
                (account.email, password_hash, account.first_name, account.last_name)).rowcount
    except sqlite3.IntegrityError:
        raise _email_taken() from None
    if not created:
        raise Conflict("a host already exists")
    return account


def login(conn, config, body):
    email = normalize_email(_text(body.get("email"), "email"))
    password = _text(body.get("password"), "password")
    row = conn.execute(
        "SELECT email, password_hash, first_name, last_name, role FROM accounts WHERE email = ?",
        (email,)).fetchone()
    # no stored password is longer than the cap, so a longer one is never given to argon2
    if row is None or len(password) > MAX_PASSWORD_LENGTH or not _password_matches(row["password_hash"], password):
        raise Unauthorized("wrong email or password")
    account = Account(row["email"], row["first_name"], row["last_name"], row["role"])
    return _signed_in_body(conn, account, config.token_ttl_hours)


def _password_matches(password_hash, password):
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


# ---- tokens ----

def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _signed_in_body(conn, account, ttl_hours):
    token, expires_at = issue_token(conn, account.email, ttl_hours)
    return {"token": token, "expires_at": expires_at, "account": asdict(account)}


def issue_token(conn, email, ttl_hours):
    """A new token and when it expires. Only the token's hash is stored."""
    token = secrets.token_urlsafe(32)
    expires_at = _iso(datetime.now(timezone.utc) + timedelta(hours=ttl_hours))
    with conn:
        conn.execute("INSERT INTO tokens (token_hash, email, expires_at) VALUES (?, ?, ?)",
                     (_token_hash(token), email, expires_at))
    return token, expires_at


def account_for_token(conn, token):
    """The account signed in with `token`, or None. An expired token is deleted."""
    try:
        token_hash = _token_hash(token)
    except UnicodeEncodeError:
        return None
    row = conn.execute(
        "SELECT a.email, a.first_name, a.last_name, a.role, t.expires_at "
        "FROM tokens t JOIN accounts a ON a.email = t.email WHERE t.token_hash = ?",
        (token_hash,)).fetchone()
    if row is None:
        return None
    if row["expires_at"] <= _iso(datetime.now(timezone.utc)):
        logout(conn, token)
        return None
    return Account(row["email"], row["first_name"], row["last_name"], row["role"])


def logout(conn, token):
    """Deletes this token, if there is one."""
    try:
        token_hash = _token_hash(token)
    except UnicodeEncodeError:
        return
    with conn:
        conn.execute("DELETE FROM tokens WHERE token_hash = ?", (token_hash,))


def delete_expired_tokens(conn):
    with conn:
        conn.execute("DELETE FROM tokens WHERE expires_at <= ?", (_iso(datetime.now(timezone.utc)),))
