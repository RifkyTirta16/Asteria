"""Compute portfolio statistics from the account history."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from custom.api.services.accounts import ensure_utc


def compute_portfolio_analytics(
    *,
    initial_equity: float,
    current_equity: float,
    account_created_at: datetime,
    trades: list[Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compute deterministic realized trade metrics and cumulative equity curve."""
    chrono = sorted(trades, key=lambda t: ensure_utc(t.closed_at_utc))
    wins = 0
    losses = 0
    gross_profit = 0.0
    gross_loss = 0.0
    total_fees = 0.0
    net_realized = 0.0
    reason_counts: dict[str, int] = {}

    start_ts = int(ensure_utc(account_created_at).timestamp())
    now_ts = int(datetime.now(timezone.utc).timestamp())
    if start_ts >= now_ts:
        start_ts = now_ts - 60

    cum_eq = float(initial_equity)
    peak_eq = max(1e-6, cum_eq)
    max_dd_pct = 0.0
    curve: list[dict[str, Any]] = [{"time": start_ts, "equity": round(cum_eq, 2), "label": "INITIAL"}]
    last_ts = start_ts

    for t in chrono:
        pnl = float(t.realized_pnl_usd or 0.0)
        fee = float(t.total_fee_usd or 0.0)
        reason = str(t.close_reason or "UNKNOWN")
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
        total_fees += fee
        net_realized += pnl
        if pnl > 0.0:
            wins += 1
            gross_profit += pnl
        elif pnl < 0.0:
            losses += 1
            gross_loss += abs(pnl)

        cum_eq += pnl
        if cum_eq > peak_eq:
            peak_eq = cum_eq
        elif peak_eq > 0.0:
            dd = ((peak_eq - cum_eq) / peak_eq) * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd

        t_ts = int(ensure_utc(t.closed_at_utc).timestamp())
        if t_ts <= last_ts:
            t_ts = last_ts + 1
        last_ts = t_ts
        curve.append(
            {
                "time": t_ts,
                "equity": round(cum_eq, 2),
                "label": f"{t.symbol} {t.side} ({reason})",
            }
        )

    final_ts = max(now_ts, last_ts + 1)
    if current_equity < peak_eq and peak_eq > 0.0:
        dd_now = ((peak_eq - current_equity) / peak_eq) * 100.0
        if dd_now > max_dd_pct:
            max_dd_pct = dd_now
    curve.append({"time": final_ts, "equity": round(float(current_equity), 2), "label": "LIVE"})

    total = len(chrono)
    win_rate = round((wins / total) * 100.0, 2) if total > 0 else 0.0
    expectancy = round(net_realized / total, 2) if total > 0 else 0.0
    profit_factor: Optional[float]
    if gross_loss > 0.0:
        profit_factor = round(gross_profit / gross_loss, 3)
    elif gross_profit > 0.0:
        profit_factor = round(gross_profit, 3)
    else:
        profit_factor = None

    perf = {
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": win_rate,
        "profit_factor": profit_factor,
        "expectancy_usd": expectancy,
        "gross_profit_usd": round(gross_profit, 2),
        "gross_loss_usd": round(gross_loss, 2),
        "total_fees_usd": round(total_fees, 2),
        "net_realized_pnl_usd": round(net_realized, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "close_reason_counts": reason_counts,
    }
    return perf, curve
