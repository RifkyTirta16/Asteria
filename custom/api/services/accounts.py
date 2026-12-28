"""Account conversions, trading constants and audit records."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Optional

from custom.api.deps import DBSession
from custom.engine.models import PaperPosition as DomainPaperPosition
from custom.engine.models import RiskConfig
from custom.storage.repositories import UserRepository

MAX_DRIFT_BPS = 30.0
SLIPPAGE_BPS = 5.0
TAKER_FEE_BPS = 5.0


def ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def risk_config_from_account(account_cfg: Optional[dict[str, Any]]) -> RiskConfig:
    base = RiskConfig.from_env()
    cfg = account_cfg or {}
    updates: dict[str, Any] = {}
    if "max_risk_per_trade_pct" in cfg:
        val = float(cfg["max_risk_per_trade_pct"])
        if math.isfinite(val) and 0.0 < val <= 0.02:
            updates["max_risk_per_trade_pct"] = val
    if "max_leverage" in cfg:
        val = float(cfg["max_leverage"])
        if math.isfinite(val) and 1.0 <= val <= 10.0:
            updates["max_leverage"] = val
    if "min_risk_reward" in cfg:
        val = float(cfg["min_risk_reward"])
        if math.isfinite(val) and val >= 2.0:
            updates["min_rr_ratio"] = val
    return base.model_copy(update=updates)


def compute_domain_isolated_equity(
    cash_balance: float,
    domain_positions: list[DomainPaperPosition],
) -> float:
    """Compute total isolated-margin equity where each open position is floored at 0.0."""
    positions_equity = sum(
        max(0.0, float(p.margin_locked_usd) + float(p.unrealized_pnl_usd)) for p in domain_positions
    )
    return float(cash_balance) + positions_equity


def orm_positions_to_domain(
    orm_positions: list[Any],
    mark_prices: dict[str, float],
) -> list[DomainPaperPosition]:
    domain_positions: list[DomainPaperPosition] = []
    upper_marks = {k.upper(): v for k, v in mark_prices.items()}
    for pos in orm_positions:
        sym = pos.symbol.upper()
        entry_px = float(pos.entry_price)
        raw_mark = upper_marks.get(sym)
        mark = (
            float(raw_mark)
            if (raw_mark is not None and math.isfinite(float(raw_mark)) and float(raw_mark) > 0.0)
            else entry_px
        )
        size = float(pos.size_coins)
        notional = entry_px * size
        margin = max(1e-6, float(pos.margin_locked_usd))
        lev = max(1.0, min(10.0, notional / margin))
        sl = (
            float(pos.stop_loss)
            if pos.stop_loss is not None
            else (entry_px * 0.98 if pos.side.upper() == "LONG" else entry_px * 1.02)
        )
        tp = (
            float(pos.take_profit)
            if pos.take_profit is not None
            else (entry_px * 1.04 if pos.side.upper() == "LONG" else entry_px * 0.96)
        )
        liq = (
            float(pos.liquidation_price)
            if pos.liquidation_price is not None
            else (entry_px * (1.0 - 0.9 / lev) if pos.side.upper() == "LONG" else entry_px * (1.0 + 0.9 / lev))
        )
        if pos.side.upper() == "LONG":
            upnl = (mark - entry_px) * size
        else:
            upnl = (entry_px - mark) * size
        if raw_mark is None:
            upnl = float(pos.unrealized_pnl_usd)
        opened = ensure_utc(pos.opened_at_utc)
        domain_positions.append(
            DomainPaperPosition(
                position_id=f"POS-{pos.id}",
                symbol=sym,
                side="LONG" if pos.side.upper() == "LONG" else "SHORT",
                entry_price=entry_px,
                entry_fill_price=entry_px,
                size_coins=size,
                notional_usd=max(1e-6, notional),
                leverage=lev,
                margin_locked_usd=margin,
                stop_loss=sl,
                take_profit=tp,
                liquidation_price=max(1e-6, liq),
                opened_at_utc=opened,
                updated_at_utc=opened,
                mark_price=mark,
                unrealized_pnl_usd=upnl,
                entry_fee_usd=pos.entry_fee_usd if getattr(pos,"entry_fee_usd", None) is not None else notional * (TAKER_FEE_BPS / 10_000.0),
                cumulative_funding_usd=float(getattr(pos, "funding_usd", 0.0) or 0.0),
                last_funding_hour_utc=getattr(pos, "last_funding_at", None),
            )
        )
    return domain_positions


async def repo_create_audit(
    session: DBSession,
    user_id: int,
    action: str,
    target: Optional[str] = None,
    detail: Optional[dict[str, Any]] = None,
) -> None:
    repo = UserRepository(session)
    await repo.create_audit_log(user_id, action, target=target, detail=detail)
