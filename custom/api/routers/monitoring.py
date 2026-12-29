"""Authenticated, read-only mobile status and owner-controlled Telegram pairing."""

from datetime import datetime, timezone
import os
import re

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy.exc import IntegrityError

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import TelegramConfirmation, TelegramPreferences
from custom.api.security import rate_limiter
from custom.api.services.access import enforce_csrf
from custom.storage.encryption import require_master_key
from custom.storage.repositories import MonitoringRepository
from custom.storage.repos.monitoring import PAIR_TTL, iso, utc

router = APIRouter(prefix="/api/v1/monitoring", tags=["Monitoring"])


def _bot_id() -> str:
    value = os.getenv("ASTERIA_TELEGRAM_BOT_ID", "").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,19}", value):
        return ""
    try:
        require_master_key()
    except RuntimeError:
        return ""
    return value


async def _pair_guard(request: Request, user_id: int, operation: str) -> None:
    enforce_csrf(request)
    if not await rate_limiter.is_allowed(f"telegram:{operation}:{user_id}", limit=5, window_seconds=60):
        raise HTTPException(429, "TELEGRAM_RATE_LIMITED")


@router.get("/status")
async def monitoring_status(current_user: CurrentUser, session: DBSession):
    repo = MonitoringRepository(session)
    now = datetime.now(timezone.utc)
    report = await repo.report(current_user.id, now)
    if report is None:
        raise HTTPException(401, "SESSION_EXPIRED")
    bot_id = _bot_id()
    poller = await repo.poller(bot_id, now)
    link = await repo.link(current_user.id)
    state = "unlinked"
    if link and link.linked_at:
        state = "linked"
    elif link and link.expires_at and utc(link.expires_at) > now:
        state = "awaiting_confirmation" if link.code_digest else "pending"
    available = poller is not None and (state == "unlinked" or link.bot_id == bot_id)
    return {
        "report": report,
        "telegram": {
            "state": state,
            "available": available,
            "expires_at": iso(link.expires_at) if state in {"pending", "awaiting_confirmation"} else None,
            "linked_at": iso(link.linked_at) if state == "linked" else None,
            "notifications": bool(link and link.linked_at and link.notifications),
            "delivery_failed": bool(link and link.linked_at and link.delivery_failed),
        },
    }


@router.post("/telegram/pair", status_code=201)
async def pair_telegram(request: Request, current_user: CurrentUser, session: DBSession):
    await _pair_guard(request, current_user.id, "pair")
    now = datetime.now(timezone.utc)
    repo = MonitoringRepository(session)
    poller = await repo.poller(_bot_id(), now)
    if not poller:
        raise HTTPException(503, "TELEGRAM_UNAVAILABLE")
    try:
        token = await repo.begin(current_user.id, poller.bot_id, now)
        if not token:
            raise HTTPException(409, "TELEGRAM_ALREADY_LINKED")
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(409, "TELEGRAM_PAIR_CONFLICT") from None
    return {"start_url": f"https://t.me/{poller.username}?start={token}", "expires_at": iso(now + PAIR_TTL)}


@router.post("/telegram/confirm")
async def confirm_telegram(
    req: TelegramConfirmation,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    await _pair_guard(request, current_user.id, "confirm")
    now = datetime.now(timezone.utc)
    repo = MonitoringRepository(session)
    poller = await repo.poller(_bot_id(), now)
    if not poller:
        raise HTTPException(503, "TELEGRAM_UNAVAILABLE")
    if not await repo.confirm(current_user.id, poller.bot_id, req.code, now):
        raise HTTPException(409, "TELEGRAM_PAIR_INVALID_OR_EXPIRED")
    await session.commit()
    return {"state": "linked", "notifications": False}


@router.put("/telegram/preferences")
async def telegram_preferences(
    req: TelegramPreferences,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    repo = MonitoringRepository(session)
    now = datetime.now(timezone.utc)
    link = await repo.link(current_user.id)
    if not link or not link.linked_at:
        raise HTTPException(409, "TELEGRAM_NOT_LINKED")
    if req.notifications and (link.bot_id != _bot_id() or not await repo.poller(link.bot_id, now)):
        raise HTTPException(503, "TELEGRAM_UNAVAILABLE")
    if not await repo.preferences(current_user.id, req.notifications, now):
        raise HTTPException(409, "TELEGRAM_NOT_LINKED")
    await session.commit()
    return {"notifications": req.notifications}


@router.delete("/telegram")
async def revoke_telegram(request: Request, current_user: CurrentUser, session: DBSession):
    enforce_csrf(request)
    await MonitoringRepository(session).revoke(current_user.id)
    await session.commit()
    return {"state": "unlinked"}
