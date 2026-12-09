"""Human-in-the-loop 1-Click Copilot Ticket Manager & Phase 4 Graduation Gate.

SAFETY GUARANTEE (NON-NEGOTIABLE):
- `PAPER_COPILOT_ONLY = True`
- `LIVE_EXECUTION_HARD_DISABLED = True`
- Any attempt to confirm a ticket with `execution_target != "paper"` raises
  `PermissionError("LIVE_EXECUTION_BLOCKED: ...")`.
- Builds dry-run `--prepare-only` CLI previews compatible with
  `FinceptTerminal/fincept-qt/scripts/exchange/place_order.py`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Final, Literal, Optional

from custom.data.schemas import MarketWhaleSnapshot
from custom.engine.ai_desk import AITradingDesk
from custom.engine.models import (
    AccountStats,
    BacktestReport,
    CopilotTicket,
    GateCheck,
    GraduationGateReport,
    PaperPosition,
    StrategyProfileLiteral,
    TradeProposal,
)
from custom.engine.paper_trader import PaperTrader
from custom.engine.risk_gate import RiskGate

PAPER_COPILOT_ONLY: Final[bool] = True
LIVE_EXECUTION_HARD_DISABLED: Final[bool] = True


def _utc_now(now_utc: Optional[datetime] = None) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def _compute_confirm_token(
    ticket_id: str,
    symbol: str,
    side: str,
    created_iso: str,
) -> str:
    raw = f"{ticket_id}:{symbol}:{side}:{created_iso}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:8].upper()


def build_fincept_prepare_command(
    symbol: str,
    side: Literal["LONG", "SHORT"],
    size_coins: float,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    leverage: float,
) -> str:
    """Format a dry-run `--prepare-only` command compatible with FinceptTerminal `place_order.py`."""
    clean_sym = symbol.strip().upper()
    order_side = "buy" if side == "LONG" else "sell"
    lev_str = str(int(leverage)) if float(leverage).is_integer() else f"{leverage:.2f}"
    return (
        f"python place_order.py hyperliquid {clean_sym}/USDC:USDC {order_side} limit "
        f"{size_coins:.6f} {entry_price:.4f} --sl {stop_loss:.4f} --tp {take_profit:.4f} "
        f"--margin-mode isolated --leverage {lev_str} --prepare-only"
    )


class CopilotManager:
    """Manages human-confirmed 1-click paper trade tickets backed by SQLite."""

    def __init__(
        self,
        paper_trader: PaperTrader,
        risk_gate: RiskGate,
        desk: AITradingDesk,
        ttl_seconds: int = 300,
        max_entry_drift_bps: float = 30.0,
    ) -> None:
        if ttl_seconds < 1:
            raise ValueError(f"ttl_seconds must be >= 1, got {ttl_seconds}")
        if not math.isfinite(max_entry_drift_bps) or max_entry_drift_bps <= 0.0:
            raise ValueError(f"max_entry_drift_bps must be finite and > 0, got {max_entry_drift_bps}")

        self.paper_trader = paper_trader
        self.risk_gate = risk_gate
        self.desk = desk
        self.ttl_seconds = int(ttl_seconds)
        self.max_entry_drift_bps = float(max_entry_drift_bps)

    @staticmethod
    def _row_to_ticket(row: Any) -> CopilotTicket:
        resolved_raw = row["resolved_at_utc"]
        return CopilotTicket(
            ticket_id=row["ticket_id"],
            symbol=row["symbol"],
            side=row["side"],
            status=row["status"],
            strategy_profile=row["strategy_profile"],
            entry_price=float(row["entry_price"]) if row["entry_price"] is not None else None,
            stop_loss=float(row["stop_loss"]) if row["stop_loss"] is not None else None,
            take_profit=float(row["take_profit"]) if row["take_profit"] is not None else None,
            size_coins=float(row["size_coins"]),
            notional_usd=float(row["notional_usd"]),
            margin_required_usd=float(row["margin_required_usd"]),
            effective_leverage=float(row["effective_leverage"]),
            risk_usd=float(row["risk_usd"]),
            rr_ratio=float(row["rr_ratio"]) if row["rr_ratio"] is not None else None,
            confirm_token=row["confirm_token"],
            max_entry_drift_bps=float(row["max_entry_drift_bps"]),
            fincept_prepare_cli_preview=row["fincept_prepare_cli_preview"],
            thesis=row["thesis"],
            rejection_reasons=json.loads(row["rejection_reasons_json"]),
            warnings=json.loads(row["warnings_json"]),
            paper_position_id=row["paper_position_id"],
            created_at_utc=datetime.fromisoformat(row["created_at_utc"]),
            expires_at_utc=datetime.fromisoformat(row["expires_at_utc"]),
            resolved_at_utc=datetime.fromisoformat(resolved_raw) if resolved_raw else None,
        )

    def _get_ticket_row(self, ticket_id: str) -> Any:
        row = self.paper_trader._conn.execute(
            "SELECT * FROM copilot_tickets WHERE ticket_id = ?", (ticket_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"Copilot ticket not found: {ticket_id}")
        return row

    def prepare_ticket(
        self,
        snapshot: MarketWhaleSnapshot,
        symbol: str,
        requested_leverage: float = 3.0,
        now_utc: Optional[datetime] = None,
    ) -> CopilotTicket:
        """Analyze `symbol`, run RiskGate, and persist a 1-click confirmation ticket in SQLite."""
        now = _utc_now(now_utc)
        target = symbol.strip().upper()
        debate = self.desk.analyze_symbol(
            snapshot=snapshot,
            symbol=target,
            requested_leverage=requested_leverage,
        )
        mark_prices = {s: m.mark_price for s, m in snapshot.markets.items()}
        state = self.paper_trader.get_account_state(mark_prices=mark_prices)
        recent_closed = self.paper_trader.get_closed_trades(limit=25)

        decision = self.risk_gate.evaluate(
            proposal=debate.proposal,
            equity_usd=state.equity_usd,
            daily_start_equity_usd=state.daily_start_equity_usd,
            open_positions=state.open_positions,
            current_funding_hourly=snapshot.markets[target].funding_rate_hourly,
            recent_closed_trades=recent_closed,
            eval_time_utc=now,
        )

        ticket_id = f"TKT-{target}-{uuid.uuid4().hex[:8].upper()}"
        created_iso = now.isoformat()
        expires_at = now + timedelta(seconds=self.ttl_seconds)
        expires_iso = expires_at.isoformat()
        confirm_token = _compute_confirm_token(ticket_id, target, decision.side, created_iso)

        status: Literal["PENDING_CONFIRMATION", "REJECTED_BY_RISK_GATE"] = (
            "PENDING_CONFIRMATION" if decision.approved else "REJECTED_BY_RISK_GATE"
        )
        prepare_preview: Optional[str] = None
        if (
            decision.approved
            and decision.side in ("LONG", "SHORT")
            and decision.entry_price is not None
            and decision.stop_loss is not None
            and decision.take_profit is not None
        ):
            prepare_preview = build_fincept_prepare_command(
                symbol=target,
                side=decision.side,
                size_coins=decision.position_size_coins,
                entry_price=decision.entry_price,
                stop_loss=decision.stop_loss,
                take_profit=decision.take_profit,
                leverage=decision.effective_leverage,
            )

        strategy_profile: StrategyProfileLiteral = getattr(
            self.desk, "strategy_profile", "regime_filtered"
        )
        resolved_at = None if decision.approved else now
        resolved_iso = resolved_at.isoformat() if resolved_at is not None else None

        with self.paper_trader._conn:
            self.paper_trader._conn.execute(
                """
                INSERT INTO copilot_tickets (
                    ticket_id, symbol, side, status, strategy_profile,
                    entry_price, stop_loss, take_profit,
                    size_coins, notional_usd, margin_required_usd, effective_leverage,
                    risk_usd, rr_ratio, confirm_token, max_entry_drift_bps,
                    fincept_prepare_cli_preview, thesis,
                    rejection_reasons_json, warnings_json, paper_position_id,
                    created_at_utc, expires_at_utc, resolved_at_utc
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?, ?
                )
                """,
                (
                    ticket_id,
                    target,
                    decision.side,
                    status,
                    strategy_profile,
                    decision.entry_price,
                    decision.stop_loss,
                    decision.take_profit,
                    decision.position_size_coins,
                    decision.notional_usd,
                    decision.margin_required_usd,
                    decision.effective_leverage,
                    decision.actual_risk_usd,
                    decision.rr_ratio,
                    confirm_token,
                    self.max_entry_drift_bps,
                    prepare_preview,
                    debate.proposal.thesis,
                    json.dumps(decision.rejection_reasons),
                    json.dumps(decision.warnings),
                    None,
                    created_iso,
                    expires_iso,
                    resolved_iso,
                ),
            )

        return CopilotTicket(
            ticket_id=ticket_id,
            symbol=target,
            side=decision.side,
            status=status,
            strategy_profile=strategy_profile,
            entry_price=decision.entry_price,
            stop_loss=decision.stop_loss,
            take_profit=decision.take_profit,
            size_coins=decision.position_size_coins,
            notional_usd=decision.notional_usd,
            margin_required_usd=decision.margin_required_usd,
            effective_leverage=decision.effective_leverage,
            risk_usd=decision.actual_risk_usd,
            rr_ratio=decision.rr_ratio,
            confirm_token=confirm_token,
            max_entry_drift_bps=self.max_entry_drift_bps,
            fincept_prepare_cli_preview=prepare_preview,
            thesis=debate.proposal.thesis,
            rejection_reasons=list(decision.rejection_reasons),
            warnings=list(decision.warnings),
            paper_position_id=None,
            created_at_utc=now,
            expires_at_utc=expires_at,
            resolved_at_utc=resolved_at,
        )

    def confirm_ticket(
        self,
        ticket_id: str,
        confirm_token: str,
        current_mark_price: float,
        execution_target: str = "paper",
        now_utc: Optional[datetime] = None,
    ) -> tuple[CopilotTicket, Optional[PaperPosition]]:
        """Confirm and open a PENDING_CONFIRMATION ticket in the PaperTrader ledger."""
        if execution_target != "paper":
            raise PermissionError(
                "LIVE_EXECUTION_BLOCKED: LIVE_EXECUTION_HARD_DISABLED=True; "
                "only execution_target='paper' is permitted."
            )
        if not math.isfinite(current_mark_price) or current_mark_price <= 0.0:
            raise ValueError(
                f"current_mark_price must be finite and > 0, got {current_mark_price!r}"
            )

        now = _utc_now(now_utc)
        now_iso = now.isoformat()
        row = self._get_ticket_row(ticket_id)
        ticket = self._row_to_ticket(row)

        if ticket.status != "PENDING_CONFIRMATION":
            raise ValueError(
                f"Copilot ticket {ticket_id} has status={ticket.status}; expected PENDING_CONFIRMATION."
            )

        if now >= ticket.expires_at_utc:
            with self.paper_trader._conn:
                self.paper_trader._conn.execute(
                    "UPDATE copilot_tickets SET status = 'EXPIRED', resolved_at_utc = ? WHERE ticket_id = ?",
                    (now_iso, ticket_id),
                )
            raise ValueError(
                f"Copilot ticket {ticket_id} expired at {ticket.expires_at_utc.isoformat()}."
            )

        if not hmac.compare_digest(ticket.confirm_token, confirm_token.strip()):
            raise ValueError(f"Invalid confirm_token for Copilot ticket {ticket_id}.")

        if ticket.entry_price is None or ticket.entry_price <= 0.0 or ticket.side not in ("LONG", "SHORT"):
            raise ValueError(f"Copilot ticket {ticket_id} does not represent a directional entry.")

        drift_bps = abs(current_mark_price - ticket.entry_price) / ticket.entry_price * 10_000.0
        if drift_bps > ticket.max_entry_drift_bps:
            raise ValueError(
                f"Market drifted {drift_bps:.1f} bps (> {ticket.max_entry_drift_bps:.1f} bps limit); "
                f"prepare a fresh ticket."
            )

        # Re-verify RiskGate against latest PaperTrader equity/positions at confirmation time
        state = self.paper_trader.get_account_state(mark_prices={ticket.symbol: current_mark_price})
        recent_closed = self.paper_trader.get_closed_trades(limit=25)
        recheck_proposal = TradeProposal(
            symbol=ticket.symbol,
            side=ticket.side,
            entry_price=current_mark_price,
            stop_loss=ticket.stop_loss,
            take_profit=ticket.take_profit,
            requested_leverage=ticket.effective_leverage,
            thesis=ticket.thesis,
        )
        recheck = self.risk_gate.evaluate(
            proposal=recheck_proposal,
            equity_usd=state.equity_usd,
            daily_start_equity_usd=state.daily_start_equity_usd,
            open_positions=state.open_positions,
            recent_closed_trades=recent_closed,
            eval_time_utc=now,
        )
        if not recheck.approved:
            with self.paper_trader._conn:
                self.paper_trader._conn.execute(
                    """
                    UPDATE copilot_tickets
                    SET status = 'REJECTED_BY_RISK_GATE', rejection_reasons_json = ?, resolved_at_utc = ?
                    WHERE ticket_id = ?
                    """,
                    (json.dumps(recheck.rejection_reasons), now_iso, ticket_id),
                )
            raise ValueError(
                "RiskGate rejected ticket at confirmation: "
                + "; ".join(recheck.rejection_reasons)
            )

        position = self.paper_trader.open_position(
            decision=recheck,
            thesis=ticket.thesis,
            now_utc=now,
        )

        with self.paper_trader._conn:
            self.paper_trader._conn.execute(
                """
                UPDATE copilot_tickets
                SET status = 'CONFIRMED_PAPER',
                    paper_position_id = ?,
                    warnings_json = ?,
                    resolved_at_utc = ?
                WHERE ticket_id = ?
                """,
                (position.position_id, json.dumps(recheck.warnings), now_iso, ticket_id),
            )
            updated_row = self._get_ticket_row(ticket_id)

        return self._row_to_ticket(updated_row), position

    def cancel_ticket(
        self,
        ticket_id: str,
        now_utc: Optional[datetime] = None,
    ) -> CopilotTicket:
        """Cancel a PENDING_CONFIRMATION ticket without opening any position."""
        now = _utc_now(now_utc)
        row = self._get_ticket_row(ticket_id)
        ticket = self._row_to_ticket(row)
        if ticket.status != "PENDING_CONFIRMATION":
            raise ValueError(
                f"Cannot cancel Copilot ticket {ticket_id}: status is {ticket.status}."
            )
        with self.paper_trader._conn:
            self.paper_trader._conn.execute(
                "UPDATE copilot_tickets SET status = 'CANCELLED', resolved_at_utc = ? WHERE ticket_id = ?",
                (now.isoformat(), ticket_id),
            )
            updated_row = self._get_ticket_row(ticket_id)
        return self._row_to_ticket(updated_row)

    def list_tickets(self, limit: int = 20) -> list[CopilotTicket]:
        """List recent Copilot tickets from SQLite, newest first."""
        rows = self.paper_trader._conn.execute(
            "SELECT * FROM copilot_tickets ORDER BY created_at_utc DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._row_to_ticket(r) for r in rows]


def evaluate_graduation_gate(
    backtest_report: BacktestReport,
    account_stats: Optional[AccountStats] = None,
    *,
    min_oos_pf: float = 1.15,
    min_oos_trades: int = 15,
    max_oos_dd_pct: float = 12.0,
) -> GraduationGateReport:
    """Evaluate objective Fase 4 readiness gates from OOS backtest & paper stats.

    `live_execution_unlocked` is ALWAYS False in this codebase because
    `LIVE_EXECUTION_HARD_DISABLED = True`.
    """
    oos = backtest_report.out_of_sample
    now = datetime.now(timezone.utc)

    exp_ok = oos.expectancy_usd > 0.0
    pf_ok = (
        (oos.profit_factor is not None and oos.profit_factor >= min_oos_pf)
        or (oos.profit_factor_note == "no_losses_yet_unbounded" and oos.wins > 0)
    )
    pf_actual = (
        f"{oos.profit_factor:.2f}" if oos.profit_factor is not None else oos.profit_factor_note
    )
    sample_ok = oos.total_trades >= min_oos_trades
    dd_ok = oos.max_drawdown_pct <= max_oos_dd_pct
    ret_ok = oos.net_return_pct > 0.0
    ks_ok = (account_stats is None) or (account_stats.daily_drawdown_pct < 5.0)
    ks_actual = (
        f"{account_stats.daily_drawdown_pct:.2f}% daily DD"
        if account_stats is not None
        else "N/A (no paper stats)"
    )

    checks = [
        GateCheck(
            name="oos_positive_expectancy",
            passed=exp_ok,
            actual=f"${oos.expectancy_usd:+.2f}/trade",
            threshold="> $0.00/trade",
            detail="Out-of-sample net expectancy per closed trade after fees & funding.",
        ),
        GateCheck(
            name="oos_profit_factor",
            passed=pf_ok,
            actual=pf_actual,
            threshold=f">= {min_oos_pf:.2f}",
            detail="Out-of-sample gross profit divided by gross loss.",
        ),
        GateCheck(
            name="oos_sample_size",
            passed=sample_ok,
            actual=f"{oos.total_trades} trades",
            threshold=f">= {min_oos_trades} trades",
            detail="Minimum OOS trade count required to reduce small-sample noise.",
        ),
        GateCheck(
            name="oos_max_drawdown",
            passed=dd_ok,
            actual=f"{oos.max_drawdown_pct:.2f}%",
            threshold=f"<= {max_oos_dd_pct:.2f}%",
            detail="Out-of-sample peak-to-trough equity drawdown cap.",
        ),
        GateCheck(
            name="oos_beats_or_protects_vs_bh",
            passed=ret_ok,
            actual=f"{oos.net_return_pct:+.2f}% (B&H {oos.buy_and_hold_return_pct:+.2f}%)",
            threshold="> +0.00% OOS net return",
            detail="Must achieve positive absolute OOS return, not merely smaller losses than Buy & Hold.",
        ),
        GateCheck(
            name="paper_kill_switch_clean",
            passed=ks_ok,
            actual=ks_actual,
            threshold="< 5.00% daily DD",
            detail="Paper trading daily drawdown must be clear of the 5% kill-switch.",
        ),
    ]

    passed_count = sum(1 for c in checks if c.passed)
    all_passed = passed_count == len(checks)
    failed_names = [c.name for c in checks if not c.passed]

    if all_passed:
        verdict = (
            f"READY FOR CONTROLLED-AUTO CANDIDACY ({passed_count}/{len(checks)} checks passed) — "
            f"Paper Copilot active; live execution remains hard-disabled in code "
            f"(LIVE_EXECUTION_HARD_DISABLED=True)."
        )
    else:
        verdict = (
            f"NOT READY FOR PHASE 4 AUTO-EXECUTION ({passed_count}/{len(checks)} checks passed; "
            f"blocked by: {', '.join(failed_names)}). Stay in Paper / 1-Click Copilot mode."
        )

    return GraduationGateReport(
        evaluated_at_utc=now,
        strategy_profile=backtest_report.strategy_profile,
        days_evaluated=backtest_report.days,
        ready_for_copilot_paper=ks_ok,
        ready_for_controlled_auto=all_passed,
        live_execution_unlocked=False,
        checks=checks,
        verdict_summary=verdict,
    )


__all__ = [
    "CopilotManager",
    "LIVE_EXECUTION_HARD_DISABLED",
    "PAPER_COPILOT_ONLY",
    "build_fincept_prepare_command",
    "evaluate_graduation_gate",
]
