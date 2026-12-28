"""Mission Control automation status, event timeline, actions, and M4 AI memory endpoints (C2/C3/M4)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import (
    AIPolicyUpdateRequest,
    AutomationActionRequest,
    DecisionEvaluationCreateRequest,
)
from custom.api.services.access import enforce_csrf
from custom.api.services.accounts import ensure_utc, repo_create_audit
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.storage.repos.ai_memory import (
    AI_DEFAULT_CURRENCY,
    AI_MODEL_TARIFFS,
    AI_TARIFF_VERSION,
    AIMemoryRepository,
    serialize_evaluation,
)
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


def _parse_optional_iso_utc(raw: Optional[str], field_name: str) -> Optional[datetime]:
    if raw is None or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ISO-8601 UTC timestamp for '{field_name}'.",
        )
    return ensure_utc(parsed)


@router.get("/api/v1/automation/status")
async def automation_status(current_user: CurrentUser, session: DBSession):
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    auto_repo = AutomationRepository(session)
    state_row = await auto_repo.get_or_create_state(current_user.id, account.id)
    mem_repo = AIMemoryRepository(session)
    live_ai_usage = await mem_repo.build_status_ai_usage(state_row)
    await session.commit()
    return serialize_automation_status(
        state_row,
        controls_enabled=AUTOMATION_CONTROLS_ENABLED,
        ai_usage_override=live_ai_usage,
    )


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
    mem_repo = AIMemoryRepository(session)
    live_ai_usage = await mem_repo.build_status_ai_usage(state_row)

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
            ai_usage_override=live_ai_usage,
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


@router.get("/api/v1/automation/decisions")
async def automation_decisions(
    current_user: CurrentUser,
    session: DBSession,
    symbol: Optional[str] = Query(default=None, max_length=24),
    timeframe: Optional[str] = Query(default=None, max_length=16),
    regime: Optional[str] = Query(default=None, max_length=24),
    strategy_name: Optional[str] = Query(default=None, max_length=64),
    strategy_version: Optional[str] = Query(default=None, max_length=32),
    outcome: Optional[str] = Query(default=None, max_length=32),
    signal: Optional[str] = Query(default=None, max_length=16),
    as_of: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: Optional[str] = Query(default=None),
):
    as_of_utc = _parse_optional_iso_utc(as_of, "as_of")
    mem_repo = AIMemoryRepository(session)
    return await mem_repo.query_decisions(
        current_user.id,
        symbol=symbol,
        timeframe=timeframe,
        regime=regime,
        strategy_name=strategy_name,
        strategy_version=strategy_version,
        outcome=outcome,
        signal=signal,
        as_of_utc=as_of_utc,
        limit=limit,
        cursor=cursor,
    )


@router.get("/api/v1/automation/decisions/{decision_id}")
async def automation_decision_detail(
    decision_id: str,
    current_user: CurrentUser,
    session: DBSession,
    as_of: Optional[str] = Query(default=None, max_length=64),
):
    as_of_utc = _parse_optional_iso_utc(as_of, "as_of")
    mem_repo = AIMemoryRepository(session)
    detail = await mem_repo.get_decision_detail(current_user.id, decision_id, as_of_utc=as_of_utc)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found.")
    return detail


@router.post("/api/v1/automation/decisions/{decision_id}/evaluations")
async def create_decision_evaluation(
    decision_id: str,
    req: DecisionEvaluationCreateRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    if req.method_version.strip().lower() in ("ledger_v1", "horizon_v1"):
        raise HTTPException(status_code=400, detail="Reserved evaluation method.")
    evaluated_at = _parse_optional_iso_utc(req.evaluated_at, "evaluated_at") or datetime.now(timezone.utc)
    mem_repo = AIMemoryRepository(session)
    try:
        ev = await mem_repo.record_evaluation(
            user_id=current_user.id,
            decision_id=decision_id,
            evaluated_at=evaluated_at,
            horizon=req.horizon,
            position_status=req.position_status,
            pnl_after_fees_usd=req.pnl_after_fees_usd,
            funding_usd=req.funding_usd,
            fees_usd=req.fees_usd,
            method_version=req.method_version,
            notes=req.notes,
        )
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if ev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found.")

    await repo_create_audit(
        session,
        current_user.id,
        "automation_decision_evaluated",
        target=decision_id,
        detail={
            "evaluation_id": ev.evaluation_id,
            "horizon": ev.horizon,
            "position_status": ev.position_status,
        },
    )
    await session.commit()
    return serialize_evaluation(ev)


@router.get("/api/v1/automation/ai-usage")
async def automation_ai_usage(
    current_user: CurrentUser,
    session: DBSession,
    limit: int = Query(default=25, ge=1, le=100),
):
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    auto_repo = AutomationRepository(session)
    state_row = await auto_repo.get_or_create_state(current_user.id, account.id)
    mem_repo = AIMemoryRepository(session)
    spend = await mem_repo.get_spend_summary(account.id)
    items = await mem_repo.list_ai_usage(current_user.id, limit=limit)
    await session.commit()
    return {
        "policy": {
            "advisor_provider": state_row.advisor_provider,
            "ai_enabled": bool(state_row.ai_enabled),
            "ai_requires_opinion": bool(state_row.ai_requires_opinion),
            "currency": state_row.ai_currency or AI_DEFAULT_CURRENCY,
            "daily_limit": state_row.ai_daily_limit,
            "monthly_limit": state_row.ai_monthly_limit,
            "retention_days": int(state_row.ai_retention_days),
            "tariff_version": AI_TARIFF_VERSION,
            "registered_models": sorted(AI_MODEL_TARIFFS.keys()),
        },
        "spend": spend,
        "items": items,
    }


@router.put("/api/v1/automation/ai-policy")
async def update_automation_ai_policy(
    req: AIPolicyUpdateRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    auto_repo = AutomationRepository(session)
    state_row = await auto_repo.get_or_create_state(current_user.id, account.id)
    mem_repo = AIMemoryRepository(session)
    try:
        updated = await mem_repo.update_ai_policy(
            state_row=state_row,
            ai_enabled=req.ai_enabled,
            ai_requires_opinion=req.ai_requires_opinion,
            daily_limit=req.daily_limit,
            monthly_limit=req.monthly_limit,
            clear_daily_limit=req.clear_daily_limit,
            clear_monthly_limit=req.clear_monthly_limit,
            retention_days=req.retention_days,
        )
        if "advisor_provider" in req.model_fields_set:
            updated.advisor_provider = req.advisor_provider
        if not updated.ai_enabled:
            updated.advisor_provider = None
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    await repo_create_audit(
        session,
        current_user.id,
        "automation_ai_policy_updated",
        target=str(account.id),
        detail={
            "advisor_provider": updated.advisor_provider,
            "ai_enabled": bool(updated.ai_enabled),
            "ai_requires_opinion": bool(updated.ai_requires_opinion),
            "daily_limit": updated.ai_daily_limit,
            "monthly_limit": updated.ai_monthly_limit,
            "retention_days": int(updated.ai_retention_days),
        },
    )
    spend = await mem_repo.get_spend_summary(account.id)
    await session.commit()
    return {
        "policy": {
            "advisor_provider": updated.advisor_provider,
            "ai_enabled": bool(updated.ai_enabled),
            "ai_requires_opinion": bool(updated.ai_requires_opinion),
            "currency": updated.ai_currency or AI_DEFAULT_CURRENCY,
            "daily_limit": updated.ai_daily_limit,
            "monthly_limit": updated.ai_monthly_limit,
            "retention_days": int(updated.ai_retention_days),
            "tariff_version": AI_TARIFF_VERSION,
            "registered_models": sorted(AI_MODEL_TARIFFS.keys()),
        },
        "spend": spend,
    }


@router.get("/api/v1/automation/memory/export")
async def export_automation_memory(current_user: CurrentUser, session: DBSession):
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    auto_repo = AutomationRepository(session)
    state_row = await auto_repo.get_or_create_state(current_user.id, account.id)
    mem_repo = AIMemoryRepository(session)
    bundle = await mem_repo.export_user_memory(current_user.id, state_row)
    await session.commit()
    return bundle


@router.delete("/api/v1/automation/memory")
async def delete_automation_memory(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
    older_than_days: Optional[int] = Query(default=None, ge=1, le=3650),
):
    enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    mem_repo = AIMemoryRepository(session)
    try:
        result = await mem_repo.delete_user_memory(
            current_user.id,
            account.id,
            older_than_days=older_than_days,
        )
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    await repo_create_audit(
        session,
        current_user.id,
        "automation_memory_deleted",
        target=str(account.id),
        detail={**result, "older_than_days": older_than_days},
    )
    await session.commit()
    return result
