import hashlib
import hmac
import os
import time

from . import db

ATTEMPTS: dict[str, list[float]] = {}
MAX_ATTEMPTS = 5
WINDOW_SECONDS = 60


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def register(username: str, password: str) -> None:
    salt = os.urandom(16)
    db.insert_user(username, salt, hash_password(password, salt))


def verify(username: str, password: str) -> bool:
    row = db.get_user(username)
    return bool(row) and hmac.compare_digest(row[1], hash_password(password, row[0]))


def allow_attempt(username: str) -> bool:
    now = time.time()
    recent = [t for t in ATTEMPTS.get(username, []) if now - t < WINDOW_SECONDS]
    ATTEMPTS[username] = recent + [now]
    return len(recent) < MAX_ATTEMPTS
