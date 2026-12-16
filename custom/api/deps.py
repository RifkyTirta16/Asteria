"""Ketergantungan FastAPI: sesi database & user saat ini (dari cookie JWT)."""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from custom.storage.db import get_session
from custom.storage.models import User
from custom.storage.repositories import UserRepository
from custom.api.security import decode_token, _COOKIE_NAME


async def get_db_session() -> AsyncSession:
    async for session in get_session():
        yield session


async def get_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    access_token: Optional[str] = Cookie(default=None, alias=_COOKIE_NAME),
) -> User:
    if not access_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    payload = decode_token(access_token)
    if payload is None or payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject")
    repo = UserRepository(session)
    user = await repo.get_by_id(user_id)
    if user is None or user.status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
DBSession = Annotated[AsyncSession, Depends(get_db_session)]

__all__ = ["get_db_session", "get_current_user", "CurrentUser", "DBSession"]
