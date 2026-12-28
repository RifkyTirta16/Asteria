"""Paper copilot ticket preparation, confirmation and cancellation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import CopilotConfirmRequest, CopilotPrepareRequest
from custom.api.security import rate_limiter
from custom.api.services.access import enforce_csrf
from custom.api.services.accounts import (
    MAX_DRIFT_BPS,
    SLIPPAGE_BPS,
    TAKER_FEE_BPS,
    compute_domain_isolated_equity,
    ensure_utc,
    orm_positions_to_domain,
    repo_create_audit,
    risk_config_from_account,
)
from custom.api.services.market_data import build_snapshot_from_db, fresh_quote
from custom.data.schemas import PerpMarketData
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.models import TradeProposal
from custom.engine.risk_gate import RiskGate
from custom.storage.repositories import (
    CopilotRepository,
    PortfolioRepository,
    SnapshotRepository,
    UserRepository,
)

router = APIRouter()


def _derive_sl_tp(
    *,
    mark_price: float,
    side: Literal["LONG", "SHORT"],
    perp_market: PerpMarketData,
    stop_loss: Optional[float],
    take_profit: Optional[float],
) -> tuple[float, float, Optional[float]]:
    tf_1h = perp_market.timeframes.get("1h")
    atr = tf_1h.atr_14 if (tf_1h is not None and tf_1h.atr_14 is not None and tf_1h.atr_14 > 0) else None
    stop_dist = (atr * 2.2) if atr is not None else (mark_price * 0.015)
    if side == "LONG":
        sl = stop_loss if stop_loss is not None else max(1e-6, mark_price - stop_dist)
        tp = take_profit if take_profit is not None else mark_price + (mark_price - sl) * 2.8
    else:
        sl = stop_loss if stop_loss is not None else (mark_price + stop_dist)
        tp = take_profit if take_profit is not None else max(1e-6, mark_price - (sl - mark_price) * 2.8)
    return sl, tp, atr


@router.post("/api/v1/copilot/prepare")
async def copilot_prepare(
    req: CopilotPrepareRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    if not await rate_limiter.is_allowed(f"copilot:{current_user.id}", limit=10, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")

    sym = req.symbol.strip().upper()
    _snap, mkt = await build_snapshot_from_db(
        session,
        sym,
        allow_live_fetch=req.allow_live_fetch,
    )

    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    orm_positions = await port_repo.list_positions(current_user.id)
    domain_positions = orm_positions_to_domain(orm_positions, {sym: mkt.mark_price})
    risk_cfg = risk_config_from_account(account.risk_config_json)

    if account.kill_switch_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kill-switch aktif — tidak dapat menyiapkan tiket baru.",
        )

    sl, tp, atr = _derive_sl_tp(
        mark_price=mkt.mark_price,
        side=req.side,
        perp_market=mkt,
        stop_loss=req.stop_loss,
        take_profit=req.take_profit,
    )
    proposal = TradeProposal(
        symbol=sym,
        side=req.side,
        entry_price=mkt.mark_price,
        stop_loss=sl,
        take_profit=tp,
        requested_leverage=req.leverage,
        atr_value=atr,
        thesis=f"1-Click Paper Copilot {req.side} {sym}",
    )
    equity_usd = compute_domain_isolated_equity(float(account.cash_balance), domain_positions)
    decision = RiskGate(risk_cfg).evaluate(
        proposal=proposal,
        equity_usd=equity_usd,
        **await port_repo.risk_inputs(account, equity_usd),
        open_positions=domain_positions,
        current_funding_hourly=mkt.funding_rate_hourly,
    )
    if not decision.approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="; ".join(decision.rejection_reasons) or "Rejected by RiskGate",
        )

    copilot_repo = CopilotRepository(session)
    ticket = await copilot_repo.create_ticket(account.id, current_user.id, sym, req.side, ttl_seconds=300)
    await repo_create_audit(
        session,
        current_user.id,
        "copilot_prepare",
        target=ticket.ticket_id,
        detail={
            "prepared_mark_price": mkt.mark_price,
            "stop_loss": sl,
            "take_profit": tp,
            "leverage": decision.effective_leverage,
            "atr": atr,
            "funding_rate_hourly": mkt.funding_rate_hourly,
        },
    )
    await session.commit()
    return {
        "ticket_id": ticket.ticket_id,
        "confirm_token": ticket.confirm_token,
        "symbol": ticket.symbol,
        "side": ticket.side,
        "status": ticket.status,
        "prepared_mark_price": mkt.mark_price,
        "stop_loss": sl,
        "take_profit": tp,
        "approved_leverage": decision.effective_leverage,
        "position_size_coins": decision.position_size_coins,
        "margin_required_usd": decision.margin_required_usd,
        "estimated_liquidation_price": decision.estimated_liquidation_price,
        "max_loss_usd": decision.actual_risk_usd,
        "expires_at": ensure_utc(ticket.expires_at).isoformat(),
        "ttl_seconds": 300,
        "paper_only": PAPER_COPILOT_ONLY,
        "live_execution_blocked": LIVE_EXECUTION_HARD_DISABLED,
    }


@router.post("/api/v1/copilot/confirm")
async def copilot_confirm(
    req: CopilotConfirmRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    if not PAPER_COPILOT_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")

    port_repo = PortfolioRepository(session)
    account = await port_repo.lock_account(current_user.id)
    copilot_repo = CopilotRepository(session)

    # Pre-check ticket existence, status, token, and TTL before opening position.
    existing = await copilot_repo.get_ticket(req.ticket_id, account.id)
    if existing is None or existing.confirm_token != req.confirm_token:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    if existing.status != "PENDING_CONFIRMATION":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ticket not pending")
    if datetime.now(timezone.utc) > ensure_utc(existing.expires_at):
        existing.status = "EXPIRED"
        await session.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Ticket expired")

    user_repo = UserRepository(session)
    prep_log = await user_repo.get_audit_log_by_target(current_user.id, "copilot_prepare", existing.ticket_id)
    prep_detail = prep_log.detail_json if prep_log is not None else {}

    snap_repo = SnapshotRepository(session)
    mkt_row = await snap_repo.latest_market(existing.symbol)
    if mkt_row is not None and fresh_quote(mkt_row.recorded_at_utc) and mkt_row.mark_price > 0:
        current_mark = float(mkt_row.mark_price)
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Harga mark terkini untuk {existing.symbol} tidak tersedia.",
        )

    prepared_mark = float(prep_detail.get("prepared_mark_price") or current_mark)
    drift_bps = abs(current_mark - prepared_mark) / prepared_mark * 10_000.0 if prepared_mark > 0 else 0.0
    # A client quote may reject a stale preview, but cannot set the simulated fill.
    if req.current_mark_price is not None and prepared_mark > 0:
        drift_bps = max(drift_bps, abs(req.current_mark_price - prepared_mark) / prepared_mark * 10_000)
    if drift_bps > MAX_DRIFT_BPS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"PRICE_DRIFT_EXCEEDED: drift {drift_bps:.1f} bps > max {MAX_DRIFT_BPS:.1f} bps",
        )

    side: Literal["LONG", "SHORT"] = "LONG" if existing.side.upper() == "LONG" else "SHORT"
    if not all(prep_detail.get(k) for k in ("stop_loss", "take_profit", "leverage", "prepared_mark_price")):
        raise HTTPException(status_code=409, detail="Incomplete ticket, prepare again.")
    sl = float(prep_detail["stop_loss"])
    tp = float(prep_detail["take_profit"])
    lev = float(prep_detail["leverage"])
    atr = prep_detail.get("atr")
    funding = float(mkt_row.funding_rate_hourly)

    orm_positions = await port_repo.list_positions(current_user.id)
    domain_positions = orm_positions_to_domain(orm_positions, {existing.symbol: current_mark})
    risk_cfg = risk_config_from_account(account.risk_config_json)
    equity_usd = compute_domain_isolated_equity(float(account.cash_balance), domain_positions)

    if account.kill_switch_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Kill-switch aktif — konfirmasi tiket diblokir.",
        )

    slip_frac = SLIPPAGE_BPS / 10_000.0
    fill_entry = current_mark * (1.0 + slip_frac) if side == "LONG" else current_mark * (1.0 - slip_frac)
    proposal = TradeProposal(
        symbol=existing.symbol,
        side=side,
        entry_price=fill_entry,
        stop_loss=sl,
        take_profit=tp,
        requested_leverage=lev,
        atr_value=float(atr) if atr is not None else None,
        thesis=f"Confirmed Copilot ticket {existing.ticket_id}",
    )
    decision = RiskGate(risk_cfg).evaluate(
        proposal=proposal,
        equity_usd=equity_usd,
        **await port_repo.risk_inputs(account, equity_usd),
        open_positions=domain_positions,
        current_funding_hourly=funding,
    )
    if not decision.approved:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="RiskGate rejected at confirm: " + "; ".join(decision.rejection_reasons),
        )

    # Atomically claim the pending ticket BEFORE mutating account cash/positions so
    # double-confirmations yield at most one balance mutation.
    ticket = await copilot_repo.confirm_ticket(req.ticket_id, account.id, req.confirm_token)
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ticket already claimed or invalid")
    if ticket.status == "EXPIRED":
        await session.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Ticket expired")
    if ticket.status != "CONFIRMED_PAPER":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ticket confirmation failed")

    entry_fee = decision.notional_usd * (TAKER_FEE_BPS / 10_000.0)
    try:
        position = await port_repo.open_position(
            account,
            symbol=existing.symbol,
            side=side,
            size_coins=decision.position_size_coins,
            entry_price=fill_entry,
            stop_loss=sl,
            take_profit=tp,
            liquidation_price=decision.estimated_liquidation_price or (fill_entry * 0.5),
            margin_locked_usd=decision.margin_required_usd,
            entry_fee_usd=entry_fee,
        )
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    await repo_create_audit(
        session,
        current_user.id,
        "copilot_confirm",
        target=ticket.ticket_id,
        detail={
            "position_id": position.id,
            "fill_entry": fill_entry,
            "drift_bps": round(drift_bps, 2),
            "size_coins": position.size_coins,
            "margin_locked_usd": position.margin_locked_usd,
        },
    )
    await session.commit()
    return {
        "status": "confirmed_paper",
        "ticket_id": ticket.ticket_id,
        "position_id": position.id,
        "symbol": ticket.symbol,
        "side": ticket.side,
        "entry_price": fill_entry,
        "size_coins": position.size_coins,
        "margin_locked_usd": position.margin_locked_usd,
        "drift_bps": round(drift_bps, 2),
        "message": "Paper position opened (simulated). No live execution.",
    }


@router.post("/api/v1/copilot/cancel")
async def copilot_cancel(
    req: CopilotConfirmRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    copilot_repo = CopilotRepository(session)
    ok = await copilot_repo.cancel_ticket(req.ticket_id, account.id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found or not pending")
    await repo_create_audit(session, current_user.id, "copilot_cancel", target=req.ticket_id)
    await session.commit()
    return {"status": "cancelled"}
