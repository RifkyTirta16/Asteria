"""Replay a bounded sequence of forward observations in two isolated, in-memory paper ledgers."""

from datetime import datetime, timezone
from math import isfinite

from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.models import RiskConfig, TradeProposal
from custom.engine.paper_trader import PAPER_TRADING_ONLY, PaperTrader
from custom.engine.risk_gate import RiskGate

BALANCE = 10_000.0
RISK = RiskConfig()
SYMBOL = "BTC"


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc)


def gate(book, proposal, rate, now):
    state = book.get_account_state()
    if state.open_positions:
        return None, "POSITION_OPEN"
    if proposal.side == "PASS":
        return None, "HOLD"
    decision = RiskGate(RISK).evaluate(
        proposal=proposal,
        equity_usd=state.equity_usd,
        daily_start_equity_usd=state.daily_start_equity_usd,
        open_positions=state.open_positions,
        current_funding_hourly=rate,
        recent_closed_trades=book.get_closed_trades(limit=25),
        eval_time_utc=now,
    )
    if not decision.approved:
        return None, "RISK_REJECTED"
    fill = decision.entry_price * (1 + (1 if decision.side == "LONG" else -1) * book.slippage_bps / 10000)
    cost = (
        decision.position_size_coins * fill * (1 / decision.effective_leverage + book.taker_fee_bps / 10000)
    )
    if cost > state.cash_balance_usd:
        return None, "CASH_LIMIT"
    return decision, decision.side


def mark(book, event):
    now = utc(event["at"])
    price = event["price"]
    low, high = event.get("range", [price, price])
    if not (0 < low <= price <= high and isfinite(high)):
        raise ValueError("Invalid quote")
    prices = {SYMBOL: price}
    book.update_mark_to_market(
        prices,
        now_utc=now,
        price_ranges={SYMBOL: (low, high)},
        enable_trailing_stop=event["kind"] == "hour",
    )
    if "funding" in event:
        book.apply_funding_rates({SYMBOL: event["funding"]}, prices, now_utc=now)
    if event["kind"] == "end":
        for position in book.get_open_positions():
            book.close_position(position.position_id, price, now_utc=now)


def stats(book):
    state = book.get_account_state()
    trades = book.get_closed_trades(limit=25)
    wins = sum(t.realized_pnl_usd > 0 for t in trades)
    return {
        "equity": round(state.equity_usd, 2),
        "net": round(state.equity_usd - BALANCE, 2),
        "open": len(state.open_positions),
        "closed": len(trades),
        "wins": wins,
        "win_rate": round(100 * wins / len(trades), 2) if trades else None,
        "drawdown": round(book.get_stats().max_drawdown_pct, 4),
        "exits": [
            {
                "at": int(t.closed_at_utc.timestamp()),
                "reason": t.close_reason,
                "pnl": round(t.realized_pnl_usd, 2),
            }
            for t in reversed(trades)
        ],
    }


def replay(events):
    """A fresh veto is needed only for an executable control signal also eligible on the AI path."""
    if not PAPER_TRADING_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise RuntimeError("Paper-only required")
    previous = 0
    journal = []
    with PaperTrader(":memory:", BALANCE) as control, PaperTrader(":memory:", BALANCE) as ai:
        for event in events:
            if event["at"] <= previous:
                raise ValueError("Out of order")
            previous = event["at"]
            for book in (control, ai):
                mark(book, event)
            if event["kind"] != "hour":
                continue
            proposal = TradeProposal.model_validate(event["proposal"])
            if proposal.symbol != SYMBOL:
                raise ValueError("Unexpected instrument")
            # A common quote after the review prevents trading on a pre-response price.
            if "fill" in event:
                proposal = proposal.model_copy(update={"entry_price": event["fill"]})
            now = utc(event["at"])
            baseline, base_label = gate(control, proposal, event["funding"], now)
            candidate, ai_label = gate(ai, proposal, event["funding"], now)
            review = event.get("review")
            eligible = bool(baseline and candidate)
            if not baseline:
                ai_label = "NO_CONTROL_ENTRY"
            if baseline and review == "CHECK":
                base_label = "PENDING"
                ai_label = "PENDING"
            elif baseline and review in ("ALLOW", "VETO", "ERROR", "INELIGIBLE"):
                control.open_position(decision=baseline, thesis="M12 control", now_utc=now)
                if candidate and review == "ALLOW":
                    ai.open_position(decision=candidate, thesis="M12 Gemini", now_utc=now)
                elif candidate:
                    ai_label = review
            elif baseline:
                base_label = ai_label = "SKIPPED"
            journal.append(
                {
                    "slot": event["slot"],
                    "at": event["at"],
                    "signal": proposal.side,
                    "control": base_label,
                    "gemini": ai_label,
                    "eligible": eligible,
                    "regime": event["regime"],
                    "trend1": event["trend1"],
                    "trend4": event["trend4"],
                    "review": review,
                    "error": event.get("error"),
                    "price": event.get("fill", event["price"]),
                    "reason": proposal.thesis[:260],
                }
            )
        return {"control": stats(control), "gemini": stats(ai), "journal": journal}
