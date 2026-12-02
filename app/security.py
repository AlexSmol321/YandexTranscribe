"""Пароли, сессии, CSRF и шифрование секретов в БД."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict, deque

from cryptography.fernet import Fernet, InvalidToken

from .config import Config

_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SESSION_COOKIE = "yt_session"


# ------------------------------------------------------------------ пароли

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=64
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected)
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, AttributeError):
        return False


# ------------------------------------------------------------------ сессии

def _session_key() -> bytes:
    return hashlib.sha256(("session:" + Config.SECRET_KEY).encode()).digest()


def make_session(user_id: int, login: str, role: str) -> tuple[str, str]:
    """Возвращает (cookie, csrf-токен)."""
    csrf = secrets.token_urlsafe(24)
    payload = {
        "u": int(user_id),
        "l": login,
        "r": role,
        "c": csrf,
        "e": int(time.time()) + Config.SESSION_HOURS * 3600,
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    body = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    sig = hmac.new(_session_key(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}", csrf


def read_session(cookie: str | None) -> dict | None:
    if not cookie or "." not in cookie:
        return None
    body, _, sig = cookie.rpartition(".")
    expected = hmac.new(_session_key(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
        if int(payload.get("e", 0)) < time.time():
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


# ------------------------------------------------------------------ шифрование

def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(("settings:" + Config.SECRET_KEY).encode()).digest())
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return "enc:v1:" + _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    if value.startswith("enc:v1:"):
        try:
            return _fernet().decrypt(value[len("enc:v1:"):].encode()).decode()
        except InvalidToken:
            return ""
    return value


def mask_secret(value: str, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep + 4:
        return "•" * len(value)
    return "•" * 6 + value[-keep:]


# ------------------------------------------------------------------ лимиты

class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.time()
        bucket = self._hits[key]
        while bucket and bucket[0] < now - self.window:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return False
        bucket.append(now)
        return True

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)


login_limiter = SlidingWindowLimiter(Config.LOGIN_ATTEMPTS, Config.LOGIN_WINDOW_MIN * 60)


def new_csrf() -> str:
    return secrets.token_urlsafe(24)
