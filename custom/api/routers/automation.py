"""Mission Control automation status, event timeline, and idempotent action endpoints (C2/C3)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import AutomationActionRequest
from custom.api.services.access import enforce_csrf
from custom.api.services.accounts import ensure_utc, repo_create_audit
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.storage.repos.automation import (
    AutomationConflictError,
    AutomationForbiddenError,
    AutomationRepository,
    serialize_automation_status,
)
from custom.storage.repositories import PortfolioRepository, SnapshotRepository

router = APIRouter()

AUTOMATION_CONTROLS_ENABLED = True
_RESUME_MAX_SNAPSHOT_AGE_SECONDS = 3900.0


@router.get("/api/v1/automation/status")
async def automation_status(current_user: CurrentUser, session: DBSession):
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    auto_repo = AutomationRepository(session)
    state_row = await auto_repo.get_or_create_state(current_user.id, account.id)
    await session.commit()
    return serialize_automation_status(state_row, controls_enabled=AUTOMATION_CONTROLS_ENABLED)


@router.get("/api/v1/automation/events")
async def automation_events(
    current_user: CurrentUser,
    session: DBSession,
    limit: int = Query(default=20, ge=1, le=100),
    cursor: Optional[str] = Query(default=None),
):
    auto_repo = AutomationRepository(session)
    items, next_cursor = await auto_repo.list_events(current_user.id, limit=limit, cursor=cursor)
    return {
        "items": items,
        "next_cursor": next_cursor,
    }


@router.post("/api/v1/automation/actions")
async def automation_actions(
    req: AutomationActionRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    if not (PAPER_TRADING_ONLY and PAPER_COPILOT_ONLY and LIVE_EXECUTION_HARD_DISABLED):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")

    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    auto_repo = AutomationRepository(session)
    state_row = await auto_repo.get_or_create_state(current_user.id, account.id)

    fresh_data_verified = True
    if req.action == "resume":
        snap_repo = SnapshotRepository(session)
        latest = await snap_repo.latest_market(state_row.symbol)
        if latest is None:
            fresh_data_verified = False
        else:
            age_sec = (datetime.now(timezone.utc) - ensure_utc(latest.recorded_at_utc)).total_seconds()
            fresh_data_verified = -30.0 <= age_sec <= _RESUME_MAX_SNAPSHOT_AGE_SECONDS

    try:
        payload = await auto_repo.apply_action(
            user_id=current_user.id,
            account_id=account.id,
            action=req.action,
            request_id=req.request_id,
            expected_version=req.expected_version,
            acknowledge_emergency_stop=req.acknowledge_emergency_stop,
            requested_mode=req.mode,
            kill_switch_active=bool(account.kill_switch_active),
            fresh_data_verified=fresh_data_verified,
        )
    except AutomationForbiddenError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except AutomationConflictError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    await repo_create_audit(
        session,
        current_user.id,
        f"automation_{req.action}",
        target=req.request_id,
        detail={
            "expected_version": req.expected_version,
            "resulting_version": payload["version"],
            "resulting_state": payload["state"],
            "mode": payload["mode"],
        },
    )
    await session.commit()
    return payload
