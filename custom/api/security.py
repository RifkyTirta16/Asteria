"""Keamanan & autentikasi untuk API Asteria (Fase 7).

- Hash kata sandi Argon2id.
- JWT (HS256) untuk access token; refresh token disimpan di DB (dilihat via storage).
- Cookie `HttpOnly; Secure; SameSite=Lax`.
- Rate limiting berbasis Redis dengan fallback memori (jika Redis tidak tersedia).
- Nol kunci privat disimpan; endpoint eksekusi non-paper diblokir keras.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


def is_valid_email(email: str) -> bool:
    cleaned = (email or "").strip()
    return 3 <= len(cleaned) <= 254 and bool(_EMAIL_RE.match(cleaned))


def hash_token(token: str) -> str:
    """Hash opaque/JWT refresh token using SHA-256 before persisting to DB."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

_JWT_SECRET = os.getenv("API_JWT_SECRET")
if not _JWT_SECRET:
    # Dev-only: acak saat proses dijalankan; token tidak tahan restart (dihasilkan ulang).
    _JWT_SECRET = secrets.token_hex(32)
_JWT_ALGORITHM = "HS256"
_ACCESS_TOKEN_TTL_SECONDS = 15 * 60
_REFRESH_TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60
_COOKIE_NAME = "asteria_access_token"
_REFRESH_COOKIE_NAME = "asteria_refresh_token"
_CSRF_COOKIE_NAME = "asteria_csrf_token"

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        _hasher.verify(password_hash, password)
        return True
    except (VerificationError, InvalidHashError, ValueError):
        return False


def create_access_token(user_id: int, email: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "email": email,
        "iat": now,
        "exp": now + timedelta(seconds=_ACCESS_TOKEN_TTL_SECONDS),
        "type": "access",
    }
    return jwt.encode(payload, _JWT_SECRET, algorithm=_JWT_ALGORITHM)


def create_refresh_token_payload(user_id: int) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    return {
        "sub": str(user_id),
        "jti": secrets.token_hex(16),
        "iat": now,
        "exp": now + timedelta(seconds=_REFRESH_TOKEN_TTL_SECONDS),
        "type": "refresh",
    }


def encode_refresh_token(user_id: int) -> str:
    return jwt.encode(create_refresh_token_payload(user_id), _JWT_SECRET, algorithm=_JWT_ALGORITHM)


def decode_token(token: str) -> Optional[dict[str, Any]]:
    try:
        payload = jwt.decode(token, _JWT_SECRET, algorithms=[_JWT_ALGORITHM])
        return payload
    except jwt.PyJWTError:
        return None


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def constant_time_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)


# ---------------------------------------------------------------------------
# Rate limiting (Redis dengan fallback memori)
# ---------------------------------------------------------------------------


class RateLimiter:
    """Token sederhana per kunci (ip atau user_id): hitungan dalam jendela waktu."""

    def __init__(self, *, redis_client: Optional[Any] = None) -> None:
        self._redis = redis_client
        self._memory: dict[str, list[float]] = {}

    def _window_key(self, key: str, window: int) -> str:
        return f"rl:{key}:{int(time.time()) // window}"

    async def is_allowed(self, key: str, *, limit: int, window_seconds: int = 60) -> bool:
        if self._redis is not None:
            try:
                k = self._window_key(key, window_seconds)
                current = await self._redis.incr(k)  # type: ignore[attr-defined]
                if current == 1:
                    await self._redis.expire(k, window_seconds + 5)  # type: ignore[attr-defined]
                return current <= limit
            except Exception as exc:
                logger.warning("Redis rate limiter error, fallback memori: %r", exc)
        # Fallback memori.
        now = time.time()
        window_start = int(now // window_seconds) * window_seconds
        bucket = self._memory.setdefault(key, [])
        bucket[:] = [t for t in bucket if t >= window_start]
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True

    def reset(self) -> None:
        """Hapus semua counter memori (khusus uji)."""
        self._memory.clear()


rate_limiter = RateLimiter()


def client_ip(request: Any) -> str:
    forwarded = request.headers.get("x-forwarded-for") if hasattr(request, "headers") else None
    if forwarded:
        return forwarded.split(",")[0].strip()
    client = getattr(request, "client", None)
    return getattr(client, "host", "unknown") if client else "unknown"


__all__ = [
    "hash_password",
    "verify_password",
    "hash_token",
    "is_valid_email",
    "create_access_token",
    "encode_refresh_token",
    "decode_token",
    "generate_csrf_token",
    "constant_time_compare",
    "rate_limiter",
    "client_ip",
    "_COOKIE_NAME",
    "_REFRESH_COOKIE_NAME",
    "_CSRF_COOKIE_NAME",
    "_ACCESS_TOKEN_TTL_SECONDS",
    "_JWT_SECRET",
]
