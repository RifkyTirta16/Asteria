"""Alert rules, evaluations and event history."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import AlertRuleCreateRequest, AlertRuleToggleRequest
from custom.api.services.access import enforce_csrf
from custom.api.services.accounts import ensure_utc, repo_create_audit
from custom.api.services.market_data import load_quotes_map_for_symbols
from custom.engine.alerts import evaluate_rule_condition
from custom.storage.repositories import WatchlistAlertRepository

router = APIRouter()


@router.get("/api/v1/alerts/rules")
async def alerts_rules_list(current_user: CurrentUser, session: DBSession):
    repo = WatchlistAlertRepository(session)
    rules = await repo.list_rules(current_user.id)
    quotes = await load_quotes_map_for_symbols(session, [r.symbol for r in rules])
    return {
        "rules": [
            {
                "id": r.id,
                "symbol": r.symbol,
                "condition": r.condition,
                "threshold": r.threshold,
                "note": r.note,
                "is_active": r.is_active,
                "cooldown_seconds": r.cooldown_seconds,
                "last_triggered_at": ensure_utc(r.last_triggered_at).isoformat()
                if r.last_triggered_at
                else None,
                "created_at": ensure_utc(r.created_at).isoformat(),
                "current_mark_price": quotes.get(r.symbol.upper(), {}).get("mark_price"),
                "current_funding_apr_pct": quotes.get(r.symbol.upper(), {}).get(
                    "funding_rate_annualized_pct"
                ),
            }
            for r in rules
        ]
    }


@router.post("/api/v1/alerts/rules")
async def alerts_rule_create(
    req: AlertRuleCreateRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    sym = req.symbol.strip().upper()
    if not sym.isalnum():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Simbol hanya boleh terdiri dari huruf dan angka.",
        )
    repo = WatchlistAlertRepository(session)
    rule = await repo.create_rule(
        user_id=current_user.id,
        symbol=sym,
        condition=req.condition,
        threshold=req.threshold,
        note=req.note.strip(),
        cooldown_seconds=req.cooldown_seconds,
    )
    await repo_create_audit(
        session,
        current_user.id,
        "alert_rule_create",
        target=f"{sym}:{req.condition}",
        detail={"rule_id": rule.id, "threshold": rule.threshold},
    )
    await session.commit()
    return {
        "id": rule.id,
        "symbol": rule.symbol,
        "condition": rule.condition,
        "threshold": rule.threshold,
        "note": rule.note,
        "is_active": rule.is_active,
        "cooldown_seconds": rule.cooldown_seconds,
        "created_at": ensure_utc(rule.created_at).isoformat(),
    }


@router.patch("/api/v1/alerts/rules/{rule_id}")
async def alerts_rule_toggle(
    rule_id: int,
    req: AlertRuleToggleRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    updated = await repo.set_rule_active(current_user.id, rule_id, req.is_active)
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert rule not found")
    await session.commit()
    return {"id": updated.id, "is_active": updated.is_active}


@router.delete("/api/v1/alerts/rules/{rule_id}")
async def alerts_rule_delete(
    rule_id: int,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    deleted = await repo.delete_rule(current_user.id, rule_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert rule not found")
    await session.commit()
    return {"status": "deleted", "rule_id": rule_id}


@router.post("/api/v1/alerts/evaluate")
async def alerts_evaluate(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    rules = await repo.list_rules(current_user.id)
    active_rules = [r for r in rules if r.is_active]
    quotes = await load_quotes_map_for_symbols(session, [r.symbol for r in active_rules])
    now = datetime.now(timezone.utc)
    new_events = []
    for r in active_rules:
        if r.last_triggered_at is not None:
            elapsed = (now - ensure_utc(r.last_triggered_at)).total_seconds()
            if elapsed < float(r.cooldown_seconds):
                continue
        quote = quotes.get(r.symbol.upper())
        if quote is None:
            continue
        matched, obs, msg = evaluate_rule_condition(r.condition, r.threshold, quote)
        if matched and obs is not None:
            ev = await repo.record_trigger(
                user_id=current_user.id,
                rule=r,
                observed_value=obs,
                message=msg,
            )
            if ev is None:  # another evaluator already claimed this cooldown
                continue
            new_events.append(
                {
                    "id": ev.id,
                    "rule_id": ev.rule_id,
                    "symbol": ev.symbol,
                    "condition": ev.condition,
                    "threshold": ev.threshold,
                    "observed_value": ev.observed_value,
                    "message": ev.message,
                    "acknowledged": ev.acknowledged,
                    "triggered_at_utc": ensure_utc(ev.triggered_at_utc).isoformat(),
                }
            )
    unread_count = await repo.count_unacknowledged(current_user.id)
    await session.commit()
    return {
        "evaluated_rules": len(active_rules),
        "triggered_count": len(new_events),
        "unread_count": unread_count,
        "new_events": new_events,
    }


@router.get("/api/v1/alerts/events")
async def alerts_events_list(
    current_user: CurrentUser,
    session: DBSession,
    limit: int = 50,
):
    repo = WatchlistAlertRepository(session)
    events = await repo.list_events(current_user.id, limit=limit)
    unread = await repo.count_unacknowledged(current_user.id)
    return {
        "unread_count": unread,
        "events": [
            {
                "id": e.id,
                "rule_id": e.rule_id,
                "symbol": e.symbol,
                "condition": e.condition,
                "threshold": e.threshold,
                "observed_value": e.observed_value,
                "message": e.message,
                "acknowledged": e.acknowledged,
                "triggered_at_utc": ensure_utc(e.triggered_at_utc).isoformat(),
            }
            for e in events
        ],
    }


@router.post("/api/v1/alerts/events/ack")
async def alerts_events_ack(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    acked = await repo.acknowledge_all(current_user.id)
    await session.commit()
    return {"status": "ok", "acknowledged_count": acked, "unread_count": 0}
