"""Mission Control automation status & event timeline endpoints (C2)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from custom.api.deps import CurrentUser, DBSession
from custom.storage.repos.automation import (
    AutomationRepository,
    serialize_automation_status,
)
from custom.storage.repositories import PortfolioRepository

router = APIRouter()

# C3 enables command execution via POST /api/v1/automation/actions; C2 serves read-only status/events.
AUTOMATION_CONTROLS_ENABLED = False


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
