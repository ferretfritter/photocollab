"""Passwords, sessions and slowing down password guessing."""
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from threading import Lock

SESSION_SECONDS = 60 * 24 * 3600
MIN_PASSWORD = 8


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


NOBODY = hash_password(secrets.token_hex(16))


def check_password(password: str, stored: str | None) -> bool:
    """Takes as long for an unknown username as for a wrong password."""
    salt, digest = (stored or NOBODY).split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest) and stored is not None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(con, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
    con.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), user_id, time.time() + SESSION_SECONDS))
    return token


def session_user(con, token: str | None):
    if not token:
        return None
    return con.execute("SELECT users.* FROM sessions JOIN users ON users.id = user_id"
                       " WHERE token = ? AND expires_at > ? AND active", (token_hash(token), time.time())).fetchone()


class Throttle:
    """Allows a number of failed sign-ins for each key in fifteen minutes."""

    def __init__(self, limit: int = 10, seconds: int = 900):
        self.limit, self.seconds = limit, seconds
        self.failures: dict[str, deque] = defaultdict(deque)
        self.lock = Lock()

    def blocked(self, key: str) -> bool:
        with self.lock:
            recent = self.failures.get(key)
            while recent and recent[0] < time.time() - self.seconds:
                recent.popleft()
            if recent is not None and not recent:
                del self.failures[key]
            return bool(recent) and len(recent) >= self.limit

    def failed(self, key: str) -> None:
        with self.lock:
            self.failures[key].append(time.time())

    def clear(self, key: str) -> None:
        with self.lock:
            self.failures.pop(key, None)
