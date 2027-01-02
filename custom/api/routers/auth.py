"""Account registration, authentication and session rotation."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Request, Response, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import LoginRequest, RegisterRequest
from custom.api.security import (
    _COOKIE_NAME,
    _CSRF_COOKIE_NAME,
    _REFRESH_COOKIE_NAME,
    client_ip,
    create_access_token,
    decode_token,
    encode_refresh_token,
    generate_csrf_token,
    hash_password,
    hash_token,
    is_valid_email,
    rate_limiter,
    verify_password,
)
from custom.api.services.access import enforce_csrf
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.storage.repositories import UserRepository
from custom.storage.repos.m12 import follow_session_rotation

router = APIRouter()


def _set_auth_cookies(response: Response, access_token: str, refresh_token: str, csrf_token: str) -> None:
    secure = os.getenv("COOKIE_SECURE", "true").lower() == "true"
    response.set_cookie(
        _COOKIE_NAME,
        access_token,
        httponly=True,
        secure=secure,
        samesite="Lax",
        max_age=15 * 60,
        path="/",
    )
    response.set_cookie(
        _REFRESH_COOKIE_NAME,
        refresh_token,
        httponly=True,
        secure=secure,
        samesite="Lax",
        max_age=7 * 24 * 60 * 60,
        path="/",
    )
    response.set_cookie(
        _CSRF_COOKIE_NAME,
        csrf_token,
        httponly=False,
        secure=secure,
        samesite="Lax",
        max_age=15 * 60,
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    for name in (_COOKIE_NAME, _REFRESH_COOKIE_NAME, _CSRF_COOKIE_NAME):
        response.delete_cookie(name, path="/")


@router.post("/api/v1/auth/register")
async def auth_register(
    req: RegisterRequest,
    request: Request,
    session: DBSession,
):
    ip = client_ip(request)
    if not await rate_limiter.is_allowed(f"reg:{ip}", limit=5, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")
    email = req.email.strip().lower()
    if not is_valid_email(email):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid email format")
    repo = UserRepository(session)
    try:
        user = await repo.create_user(
            email=email,
            password_hash=hash_password(req.password),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    await repo.create_audit_log(user.id, "register", target=user.email)
    await session.commit()
    return {"status": "ok", "user_id": user.id, "email": user.email}


@router.post("/api/v1/auth/login")
async def auth_login(req: LoginRequest, request: Request, response: Response, session: DBSession):
    ip = client_ip(request)
    if not await rate_limiter.is_allowed(f"login:{ip}", limit=10, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")
    repo = UserRepository(session)
    user = await repo.get_by_email(req.email.strip().lower())
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    access_token = create_access_token(user.id, user.email)
    refresh_token = encode_refresh_token(user.id)
    csrf_token = generate_csrf_token()
    await repo.create_refresh_session(
        user.id,
        hash_token(refresh_token),
        datetime.now(timezone.utc) + timedelta(seconds=7 * 24 * 60 * 60),
    )
    await repo.create_audit_log(user.id, "login", target=ip)
    await session.commit()
    _set_auth_cookies(response, access_token, refresh_token, csrf_token)
    return {"status": "ok", "user_id": user.id, "email": user.email}


@router.post("/api/v1/auth/logout")
async def auth_logout(request: Request, response: Response, session: DBSession, current_user: CurrentUser):
    enforce_csrf(request)
    repo = UserRepository(session)
    refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME, "")
    if refresh_token:
        await repo.revoke_refresh_session(hash_token(refresh_token))
    else:
        await repo.revoke_all_refresh_sessions(current_user.id)
    await repo.create_audit_log(current_user.id, "logout")
    await session.commit()
    _clear_auth_cookies(response)
    return {"status": "ok"}


@router.post("/api/v1/auth/refresh")
async def auth_refresh(request: Request, response: Response, session: DBSession):
    refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME, "")
    payload = decode_token(refresh_token) if refresh_token else None
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    try:
        user_id = int(payload["sub"])
    except KeyError, TypeError, ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    repo = UserRepository(session)
    token_digest = hash_token(refresh_token)
    active_session = await repo.get_active_refresh_session(user_id, token_digest)
    if active_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh session revoked or expired",
        )
    user = await repo.get_by_id(user_id)
    if user is None or user.status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    # Single-use rotation: revoke previous token hash and mint a new one.
    await repo.revoke_refresh_session(token_digest)
    access_token = create_access_token(user.id, user.email)
    new_refresh = encode_refresh_token(user.id)
    csrf_token = generate_csrf_token()
    successor = await repo.create_refresh_session(
        user.id,
        hash_token(new_refresh),
        datetime.now(timezone.utc) + timedelta(seconds=7 * 24 * 60 * 60),
    )
    await follow_session_rotation(session, user.id, active_session.id, successor.id)
    await session.commit()
    _set_auth_cookies(response, access_token, new_refresh, csrf_token)
    return {"status": "ok"}


@router.get("/api/v1/auth/me")
async def auth_me(current_user: CurrentUser):
    return {
        "user_id": current_user.id,
        "email": current_user.email,
        "role": current_user.role,
        "status": current_user.status,
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
    }
