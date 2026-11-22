"""Password hashing (argon2) and login tokens (random; only their SHA-256 is stored)."""
import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

HASHER = PasswordHasher()
_DUMMY = None  # checked against when an email is unknown, so a login takes as long either way


def hash_password(password):
    return HASHER.hash(password)


def verify_password(stored_hash, password):
    global _DUMMY
    if stored_hash is None:
        _DUMMY = _DUMMY or HASHER.hash("pollan-dummy-password")
    try:
        HASHER.verify(stored_hash or _DUMMY, password)
    except (VerificationError, InvalidHashError):
        return False
    return stored_hash is not None


def new_token():
    return secrets.token_urlsafe(32)


def hash_token(token):
    """Tokens are stored hashed, so a copied database cannot be used to log in."""
    return hashlib.sha256(token.encode()).hexdigest()
