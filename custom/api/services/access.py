"""One BYOK encryption context per process and the shared CSRF guard."""

from __future__ import annotations

import os

from fastapi import HTTPException, Request, status

from custom.api.security import _CSRF_COOKIE_NAME, constant_time_compare
from custom.storage.encryption import EnvelopeEncryption

SESSION_ENCRYPTION = (
    EnvelopeEncryption.from_env() if os.getenv("ASTERIA_MASTER_KEY") else EnvelopeEncryption()
)


def enforce_csrf(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    csrf_cookie = request.cookies.get(_CSRF_COOKIE_NAME, "")
    csrf_header = request.headers.get("csrf-token", "")
    if not csrf_cookie or not csrf_header or not constant_time_compare(csrf_cookie, csrf_header):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token mismatch")
