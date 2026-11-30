"""Accounts, passwords, tokens and groups (spec: *Accounts and login*, *Groups and participants*).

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

from src.config import Config
from src.errors import BadRequest, Conflict, NotFound, Unauthorized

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


def add_demo_participant(conn, email, first_name, last_name, password):
    """Creates a participant for `seed`, unless the email is taken. Returns whether it was created.

    The configured domain and password length restrict who may register, so they do not apply here.
    """
    if conn.execute("SELECT 1 FROM accounts WHERE email = ?", (normalize_email(email),)).fetchone():
        return False
    account, password = _new_account(Config(), email, password, first_name, last_name, "participant")
    with conn:
        return bool(conn.execute(
            "INSERT OR IGNORE INTO accounts (email, password_hash, first_name, last_name, role) "
            "VALUES (?, ?, ?, ?, ?)",
            (account.email, _hasher.hash(password), account.first_name, account.last_name, account.role)).rowcount)


def host_email(conn):
    """The host's email, or None if there is no host yet."""
    row = conn.execute("SELECT email FROM accounts WHERE role = 'host'").fetchone()
    return row["email"] if row else None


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


# ---- groups ----

def _member_emails(value):
    """The normalized emails in `value`, each once. Whether they have accounts is checked on writing."""
    if type(value) is not list:
        raise BadRequest("members must be a list of email addresses", "members")
    return list(dict.fromkeys(normalize_email(_text(email, "members")) for email in value))


def _check_group_exists(conn, group_id):
    # an id too big for SQLite cannot be bound to a query, and no group has it
    if not (0 < group_id < 2**63
            and conn.execute("SELECT 1 FROM groups WHERE group_id = ?", (group_id,)).fetchone()):
        raise NotFound("there is no such group")


def _check_group_name_free(conn, name, group_id=None):
    """Compared here because SQLite ignores the case of ASCII letters only."""
    for row in conn.execute("SELECT group_id, name FROM groups"):
        if row["group_id"] != group_id and row["name"].casefold() == name.casefold():
            raise Conflict("a group with this name already exists", "name")


def _group_is_used(conn, group_id):
    return bool(conn.execute(
        "SELECT EXISTS (SELECT 1 FROM sessions WHERE group_id = ?)", (group_id,)).fetchone()[0])


def _replace_members(conn, group_id, emails):
    """All or nothing: the caller's transaction is rolled back if any email has no participant account."""
    participants = {row["email"] for row in conn.execute("SELECT email FROM accounts WHERE role = 'participant'")}
    refused = [email for email in emails if email not in participants]
    if refused:
        raise BadRequest(f"no participant account for: {', '.join(refused)}", "members")
    conn.execute("DELETE FROM group_members WHERE group_id = ?", (group_id,))
    conn.executemany("INSERT INTO group_members (group_id, email) VALUES (?, ?)",
                     [(group_id, email) for email in emails])


def list_groups(conn):
    rows = conn.execute(
        "SELECT g.group_id, g.name, "
        "(SELECT count(*) FROM group_members m WHERE m.group_id = g.group_id) AS size, "
        "EXISTS (SELECT 1 FROM sessions s WHERE s.group_id = g.group_id) AS used "
        "FROM groups g ORDER BY g.group_id").fetchall()
    return [{**dict(row), "used": bool(row["used"])} for row in rows]


def get_group(conn, group_id):
    _check_group_exists(conn, group_id)
    name = conn.execute("SELECT name FROM groups WHERE group_id = ?", (group_id,)).fetchone()["name"]
    members = conn.execute(
        "SELECT a.email, a.first_name, a.last_name FROM group_members m JOIN accounts a ON a.email = m.email "
        "WHERE m.group_id = ? ORDER BY a.email", (group_id,)).fetchall()
    return {"group_id": group_id, "name": name, "used": _group_is_used(conn, group_id),
            "members": sort_people([dict(row) for row in members])}


# Each write takes the write lock before it checks anything, so nothing can change between check and write.

def create_group(conn, body):
    name = check_name(_text(body.get("name"), "name"), "name")
    emails = _member_emails(body.get("members", []))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _check_group_name_free(conn, name)
        group_id = conn.execute("INSERT INTO groups (name) VALUES (?)", (name,)).lastrowid
        _replace_members(conn, group_id, emails)
    return get_group(conn, group_id)


def rename_group(conn, group_id, body):
    name = check_name(_text(body.get("name"), "name"), "name")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _check_group_exists(conn, group_id)
        _check_group_name_free(conn, name, group_id)
        conn.execute("UPDATE groups SET name = ? WHERE group_id = ?", (name, group_id))
    return get_group(conn, group_id)


def set_members(conn, group_id, body):
    """Replaces the whole member list. Rosters of sessions already started are separate rows, and stay."""
    emails = _member_emails(body.get("members"))
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _check_group_exists(conn, group_id)
        _replace_members(conn, group_id, emails)
    return get_group(conn, group_id)


def delete_group(conn, group_id):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        _check_group_exists(conn, group_id)
        if _group_is_used(conn, group_id):
            raise Conflict("a session has used this group, so it cannot be deleted")
        conn.execute("DELETE FROM groups WHERE group_id = ?", (group_id,))


def list_participants(conn):
    """Every participant account, each with the ids of its groups."""
    # one query, so the accounts and their groups are read at the same moment
    rows = conn.execute(
        "SELECT a.email, a.first_name, a.last_name, m.group_id FROM accounts a "
        "LEFT JOIN group_members m ON m.email = a.email WHERE a.role = 'participant' "
        "ORDER BY a.email, m.group_id").fetchall()
    people = {}
    for row in rows:
        person = people.setdefault(row["email"], {
            "email": row["email"], "first_name": row["first_name"], "last_name": row["last_name"],
            "group_ids": []})
        if row["group_id"] is not None:
            person["group_ids"].append(row["group_id"])
    return sort_people(people.values())
