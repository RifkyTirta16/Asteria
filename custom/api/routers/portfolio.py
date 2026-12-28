"""Paper account, trade journal and position management."""

from __future__ import annotations

import math
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import ClosePositionRequest, KillSwitchRequest, TradeJournalRequest
from custom.api.services.access import enforce_csrf
from custom.api.services.accounts import SLIPPAGE_BPS, TAKER_FEE_BPS, ensure_utc, repo_create_audit
from custom.api.services.market_data import fresh_quote, load_quotes_map_for_symbols
from custom.api.services.performance import compute_portfolio_analytics
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.storage.repositories import JournalRepository, PortfolioRepository, SnapshotRepository

router = APIRouter()


@router.get("/api/v1/portfolio")
async def portfolio(current_user: CurrentUser, session: DBSession):
    port_repo = PortfolioRepository(session)
    snap_repo = SnapshotRepository(session)
    journal_repo = JournalRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    positions = await port_repo.list_positions(current_user.id)
    trades = await port_repo.list_closed_trades(current_user.id, limit=200)
    journals_by_trade = await journal_repo.list_for_user(current_user.id)

    positions_out = []
    isolated_positions_equity = 0.0
    live_quotes_cache: Optional[dict[str, dict[str, Any]]] = None
    for p in positions:
        sym = p.symbol.upper()
        mkt_row = await snap_repo.latest_market(sym)
        stale = False
        if mkt_row is not None and fresh_quote(mkt_row.recorded_at_utc) and (mkt_row.source or "") != "hyperliquid_on_demand":
            mark = float(mkt_row.mark_price)
        else:
            if live_quotes_cache is None:
                live_quotes_cache = await load_quotes_map_for_symbols(
                    session, [pos.symbol for pos in positions]
                )
            q_mark = live_quotes_cache.get(sym, {}).get("mark_price")
            if q_mark is not None and math.isfinite(float(q_mark)) and float(q_mark) > 0.0:
                mark = float(q_mark)
            elif mkt_row is not None and math.isfinite(float(mkt_row.mark_price)) and float(mkt_row.mark_price) > 0.0:
                stale = True
                mark = float(mkt_row.mark_price)
            else:
                stale = True
                mark = float(p.entry_price)
        if p.side.upper() == "LONG":
            upnl = (mark - float(p.entry_price)) * float(p.size_coins)
        else:
            upnl = (float(p.entry_price) - mark) * float(p.size_coins)
        isolated_positions_equity += max(0.0, float(p.margin_locked_usd) + upnl)
        positions_out.append(
            {
                "id": p.id,
                "symbol": sym,
                "side": p.side,
                "size_coins": p.size_coins,
                "entry_price": p.entry_price,
                "mark_price": mark,
                "mark_stale": stale,
                "funding_usd": p.funding_usd,
                "stop_loss": p.stop_loss,
                "take_profit": p.take_profit,
                "liquidation_price": p.liquidation_price,
                "margin_locked_usd": p.margin_locked_usd,
                "unrealized_pnl_usd": round(upnl, 4),
                "opened_at_utc": ensure_utc(p.opened_at_utc).isoformat(),
            }
        )

    equity_usd = float(account.cash_balance) + isolated_positions_equity
    performance, equity_curve = compute_portfolio_analytics(
        initial_equity=float(account.initial_equity),
        current_equity=equity_usd,
        account_created_at=account.created_at,
        trades=trades,
    )

    trades_out = []
    for t in trades[:50]:
        j = journals_by_trade.get(t.id)
        trades_out.append(
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "realized_pnl_usd": t.realized_pnl_usd,
                "total_fee_usd": t.total_fee_usd,
                "total_funding_usd": t.total_funding_usd,
                "close_reason": t.close_reason,
                "closed_at_utc": ensure_utc(t.closed_at_utc).isoformat(),
                "journal": (
                    {
                        "strategy_tag": j.strategy_tag,
                        "emotion_tag": j.emotion_tag,
                        "notes": j.notes,
                        "updated_at": ensure_utc(j.updated_at).isoformat(),
                    }
                    if j is not None
                    else None
                ),
            }
        )

    return {
        "account_id": account.id,
        "user_id": current_user.id,
        "name": account.name,
        "initial_equity": account.initial_equity,
        "cash_balance": account.cash_balance,
        "equity_usd": round(equity_usd, 4),
        "peak_equity": account.peak_equity,
        "kill_switch_active": account.kill_switch_active,
        "risk_config": account.risk_config_json,
        "positions": positions_out,
        "recent_trades": trades_out,
        "performance": performance,
        "equity_curve": equity_curve,
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


@router.post("/api/v1/portfolio/mark-to-market")
async def portfolio_mark_to_market(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    """Evaluate open paper positions against live market prices and auto-close LIQ/SL/TP."""
    enforce_csrf(request)
    if not PAPER_TRADING_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    open_positions = await port_repo.list_positions(current_user.id)
    if not open_positions:
        return {
            "checked_positions": 0,
            "auto_closed_count": 0,
            "closed_trades": [],
            "kill_switch_active": account.kill_switch_active,
            "cash_balance": round(account.cash_balance, 4),
            "paper_trading_only": PAPER_TRADING_ONLY,
        }

    quotes = await load_quotes_map_for_symbols(session, [p.symbol for p in open_positions])
    mark_prices = {
        sym: float(q["mark_price"])
        for sym, q in quotes.items()
        if q.get("mark_price") is not None
        and math.isfinite(float(q["mark_price"]))
        and float(q["mark_price"]) > 0.0
    }
    account = await port_repo.lock_account(current_user.id)
    closed = await port_repo.evaluate_sl_tp_for_account(
        account,
        mark_prices,
        slippage_bps=SLIPPAGE_BPS,
        taker_fee_bps=TAKER_FEE_BPS,
    )
    for t in closed:
        await repo_create_audit(
            session,
            current_user.id,
            "position_auto_close",
            target=str(t.id),
            detail={
                "symbol": t.symbol,
                "side": t.side,
                "close_reason": t.close_reason,
                "realized_pnl_usd": round(t.realized_pnl_usd, 4),
            },
        )
    await session.commit()
    return {
        "checked_positions": len(open_positions),
        "auto_closed_count": len(closed),
        "closed_trades": [
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "close_reason": t.close_reason,
                "realized_pnl_usd": round(t.realized_pnl_usd, 4),
                "total_fee_usd": round(t.total_fee_usd, 4),
                "closed_at_utc": ensure_utc(t.closed_at_utc).isoformat(),
            }
            for t in closed
        ],
        "kill_switch_active": account.kill_switch_active,
        "cash_balance": round(account.cash_balance, 4),
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


@router.put("/api/v1/portfolio/trades/{trade_id}/journal")
async def portfolio_trade_journal_upsert(
    trade_id: int,
    req: TradeJournalRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    jrepo = JournalRepository(session)
    entry = await jrepo.upsert_for_trade(
        user_id=current_user.id,
        account_id=account.id,
        closed_trade_id=trade_id,
        strategy_tag=req.strategy_tag,
        emotion_tag=req.emotion_tag,
        notes=req.notes,
    )
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Closed trade not found")
    await session.commit()
    return {
        "closed_trade_id": entry.closed_trade_id,
        "strategy_tag": entry.strategy_tag,
        "emotion_tag": entry.emotion_tag,
        "notes": entry.notes,
        "updated_at": ensure_utc(entry.updated_at).isoformat(),
    }


@router.get("/api/v1/portfolio/journals")
async def portfolio_journals_list(current_user: CurrentUser, session: DBSession):
    jrepo = JournalRepository(session)
    entries = await jrepo.list_for_user(current_user.id)
    return {
        "journals": [
            {
                "closed_trade_id": cid,
                "strategy_tag": e.strategy_tag,
                "emotion_tag": e.emotion_tag,
                "notes": e.notes,
                "updated_at": ensure_utc(e.updated_at).isoformat(),
            }
            for cid, e in entries.items()
        ]
    }


@router.post("/api/v1/portfolio/reset")
async def portfolio_reset(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    await port_repo.reset_account(current_user.id)
    await repo_create_audit(session, current_user.id, "portfolio_reset")
    await session.commit()
    return {"status": "ok", "message": "Paper account reset"}


@router.post("/api/v1/portfolio/kill-switch")
async def portfolio_kill_switch(
    req: KillSwitchRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    try:
        account = await port_repo.set_kill_switch(current_user.id, req.active)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    await repo_create_audit(
        session,
        current_user.id,
        "kill_switch_toggle",
        detail={"active": account.kill_switch_active},
    )
    await session.commit()
    return {"status": "ok", "kill_switch_active": account.kill_switch_active}


@router.post("/api/v1/portfolio/positions/{position_id}/close")
async def close_position(
    position_id: int,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
    req: Optional[ClosePositionRequest] = None,
):
    enforce_csrf(request)
    if not PAPER_TRADING_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")
    port_repo = PortfolioRepository(session)
    account = await port_repo.lock_account(current_user.id)
    position = await port_repo.get_position(position_id, account.id)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found")

    if req is not None and req.exit_price is not None:
        exit_price = float(req.exit_price)
    else:
        snap_repo = SnapshotRepository(session)
        mkt_row = await snap_repo.latest_market(position.symbol)
        if mkt_row is None or not fresh_quote(mkt_row.recorded_at_utc):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Harga mark terkini untuk {position.symbol} tidak tersedia.",
            )
        exit_price = float(mkt_row.mark_price)

    trade = await port_repo.close_position(
        account,
        position,
        exit_price=exit_price,
        slippage_bps=SLIPPAGE_BPS,
        taker_fee_bps=TAKER_FEE_BPS,
        close_reason="MANUAL_CLOSE",
    )
    await repo_create_audit(
        session,
        current_user.id,
        "position_close",
        target=str(position_id),
        detail={"symbol": trade.symbol, "realized_pnl_usd": trade.realized_pnl_usd},
    )
    await session.commit()
    return {
        "status": "closed_paper",
        "position_id": position_id,
        "trade_id": trade.id,
        "symbol": trade.symbol,
        "side": trade.side,
        "realized_pnl_usd": round(trade.realized_pnl_usd, 4),
        "total_fee_usd": round(trade.total_fee_usd, 4),
        "cash_balance": round(account.cash_balance, 4),
        "kill_switch_active": account.kill_switch_active,
    }
