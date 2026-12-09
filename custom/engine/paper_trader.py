"""Local SQLite Paper Trading Simulator for Fincept Futures AI & Whale Terminal.

STRICTLY PAPER TRADING ONLY:
- `PAPER_TRADING_ONLY = True`
- Zero exchange API keys, zero network calls, zero live order placement.
- Only accepts RiskGate-approved `RiskDecision` objects.
- Simulates adverse entry/exit slippage, entry/exit taker fees, isolated margin
  locking, mark-to-market unrealized PnL, and automatic STOP_LOSS / TAKE_PROFIT
  / LIQUIDATION triggers.
"""

from __future__ import annotations

import math
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final, Literal, Optional

from custom.engine.models import (
    AccountState,
    AccountStats,
    ClosedTrade,
    FundingPayment,
    PaperPosition,
    RiskDecision,
)
from custom.engine.risk_gate import estimate_isolated_liquidation_price

PAPER_TRADING_ONLY: Final[bool] = True


def _utc_now(now_utc: Optional[datetime] = None) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def _compute_unrealized_pnl(
    side: Literal["LONG", "SHORT"],
    entry_fill_price: float,
    mark_price: float,
    size_coins: float,
) -> float:
    if side == "LONG":
        return (mark_price - entry_fill_price) * size_coins
    return (entry_fill_price - mark_price) * size_coins


class PaperTrader:
    """SQLite-backed isolated-margin perpetual futures paper trading simulator."""

    def __init__(
        self,
        db_path: str | Path = "custom/paper_trading.db",
        initial_balance_usd: float = 10_000.0,
        slippage_bps: float = 5.0,
        taker_fee_bps: float = 5.0,
        maintenance_margin_rate: float = 0.005,
    ) -> None:
        if not math.isfinite(initial_balance_usd) or initial_balance_usd <= 0.0:
            raise ValueError(f"initial_balance_usd must be finite and > 0, got {initial_balance_usd}")
        if not math.isfinite(slippage_bps) or slippage_bps < 0.0:
            raise ValueError(f"slippage_bps must be finite and >= 0, got {slippage_bps}")
        if not math.isfinite(taker_fee_bps) or taker_fee_bps < 0.0:
            raise ValueError(f"taker_fee_bps must be finite and >= 0, got {taker_fee_bps}")
        if not (0.0 < maintenance_margin_rate < 0.5):
            raise ValueError(
                f"maintenance_margin_rate must be in (0, 0.5), got {maintenance_margin_rate}"
            )

        self.db_path_str: str = str(db_path)
        self.db_path: Path = Path(db_path)
        self.initial_balance_usd: float = float(initial_balance_usd)
        self.slippage_bps: float = float(slippage_bps)
        self.taker_fee_bps: float = float(taker_fee_bps)
        self.maintenance_margin_rate: float = float(maintenance_margin_rate)

        if self.db_path_str != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(self.db_path_str, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self.db_path_str != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA foreign_keys=ON;")

        self._init_schema()

    def __enter__(self) -> "PaperTrader":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        if getattr(self, "_conn", None) is not None:
            self._conn.close()
            self._conn = None  # type: ignore[assignment]

    def _init_schema(self) -> None:
        now = _utc_now()
        now_iso = now.isoformat()
        today_utc = now.strftime("%Y-%m-%d")

        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS account_meta (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    initial_balance REAL NOT NULL,
                    cash_balance REAL NOT NULL,
                    daily_start_equity REAL NOT NULL,
                    daily_date_utc TEXT NOT NULL,
                    peak_equity REAL NOT NULL,
                    updated_at_utc TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS open_positions (
                    position_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL UNIQUE,
                    side TEXT NOT NULL,
                    size_coins REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_fill_price REAL NOT NULL,
                    mark_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit REAL NOT NULL,
                    liquidation_price REAL NOT NULL,
                    leverage REAL NOT NULL,
                    notional_usd REAL NOT NULL,
                    margin_locked_usd REAL NOT NULL,
                    entry_fee_usd REAL NOT NULL,
                    cumulative_funding_usd REAL NOT NULL DEFAULT 0.0,
                    last_funding_hour_utc TEXT,
                    initial_stop_distance_usd REAL,
                    trailing_active INTEGER NOT NULL DEFAULT 0,
                    unrealized_pnl_usd REAL NOT NULL,
                    thesis TEXT NOT NULL,
                    opened_at_utc TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS closed_trades (
                    trade_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    size_coins REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    entry_fill_price REAL NOT NULL,
                    exit_price REAL NOT NULL,
                    exit_fill_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit REAL NOT NULL,
                    liquidation_price REAL NOT NULL,
                    leverage REAL NOT NULL,
                    entry_notional_usd REAL NOT NULL,
                    exit_notional_usd REAL NOT NULL,
                    margin_locked_usd REAL NOT NULL,
                    entry_fee_usd REAL NOT NULL,
                    exit_fee_usd REAL NOT NULL,
                    total_fee_usd REAL NOT NULL,
                    total_funding_usd REAL NOT NULL DEFAULT 0.0,
                    gross_pnl_usd REAL NOT NULL,
                    realized_pnl_usd REAL NOT NULL,
                    return_on_margin_pct REAL NOT NULL,
                    bankruptcy_capped INTEGER NOT NULL,
                    close_reason TEXT NOT NULL,
                    thesis TEXT NOT NULL,
                    opened_at_utc TEXT NOT NULL,
                    closed_at_utc TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS funding_payments (
                    payment_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    position_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    funding_hour_utc TEXT NOT NULL,
                    funding_rate_hourly REAL NOT NULL,
                    notional_usd REAL NOT NULL,
                    payment_usd REAL NOT NULL,
                    recorded_at_utc TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS equity_snapshots (
                    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp_utc TEXT NOT NULL,
                    equity_usd REAL NOT NULL,
                    cash_balance_usd REAL NOT NULL,
                    margin_locked_usd REAL NOT NULL,
                    unrealized_pnl_usd REAL NOT NULL,
                    event TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS copilot_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    status TEXT NOT NULL,
                    strategy_profile TEXT NOT NULL,
                    entry_price REAL,
                    stop_loss REAL,
                    take_profit REAL,
                    size_coins REAL NOT NULL,
                    notional_usd REAL NOT NULL,
                    margin_required_usd REAL NOT NULL,
                    effective_leverage REAL NOT NULL,
                    risk_usd REAL NOT NULL,
                    rr_ratio REAL,
                    confirm_token TEXT NOT NULL,
                    max_entry_drift_bps REAL NOT NULL,
                    fincept_prepare_cli_preview TEXT,
                    thesis TEXT NOT NULL,
                    rejection_reasons_json TEXT NOT NULL,
                    warnings_json TEXT NOT NULL,
                    paper_position_id TEXT,
                    created_at_utc TEXT NOT NULL,
                    expires_at_utc TEXT NOT NULL,
                    resolved_at_utc TEXT
                )
                """
            )

            # Safe Phase-1/2-to-Phase-3 schema migration for pre-existing SQLite databases
            open_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(open_positions)").fetchall()
            }
            if "cumulative_funding_usd" not in open_cols:
                self._conn.execute(
                    "ALTER TABLE open_positions ADD COLUMN cumulative_funding_usd REAL NOT NULL DEFAULT 0.0"
                )
            if "last_funding_hour_utc" not in open_cols:
                self._conn.execute(
                    "ALTER TABLE open_positions ADD COLUMN last_funding_hour_utc TEXT"
                )
            if "initial_stop_distance_usd" not in open_cols:
                self._conn.execute(
                    "ALTER TABLE open_positions ADD COLUMN initial_stop_distance_usd REAL"
                )
            if "trailing_active" not in open_cols:
                self._conn.execute(
                    "ALTER TABLE open_positions ADD COLUMN trailing_active INTEGER NOT NULL DEFAULT 0"
                )

            closed_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(closed_trades)").fetchall()
            }
            if "total_funding_usd" not in closed_cols:
                self._conn.execute(
                    "ALTER TABLE closed_trades ADD COLUMN total_funding_usd REAL NOT NULL DEFAULT 0.0"
                )

            existing = self._conn.execute("SELECT id FROM account_meta WHERE id = 1").fetchone()
            if existing is None:
                self._conn.execute(
                    """
                    INSERT INTO account_meta (
                        id, initial_balance, cash_balance, daily_start_equity,
                        daily_date_utc, peak_equity, updated_at_utc
                    ) VALUES (1, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.initial_balance_usd,
                        self.initial_balance_usd,
                        self.initial_balance_usd,
                        today_utc,
                        self.initial_balance_usd,
                        now_iso,
                    ),
                )
                self._conn.execute(
                    """
                    INSERT INTO equity_snapshots (
                        timestamp_utc, equity_usd, cash_balance_usd,
                        margin_locked_usd, unrealized_pnl_usd, event
                    ) VALUES (?, ?, ?, 0.0, 0.0, 'INIT')
                    """,
                    (now_iso, self.initial_balance_usd, self.initial_balance_usd),
                )

    def _get_meta_row(self) -> sqlite3.Row:
        row = self._conn.execute("SELECT * FROM account_meta WHERE id = 1").fetchone()
        if row is None:
            raise RuntimeError("Paper trading account_meta row missing from SQLite database.")
        return row

    @staticmethod
    def _row_to_position(row: sqlite3.Row) -> PaperPosition:
        last_funding_raw = row["last_funding_hour_utc"]
        init_dist_raw = row["initial_stop_distance_usd"]
        return PaperPosition(
            position_id=row["position_id"],
            symbol=row["symbol"],
            side=row["side"],
            size_coins=float(row["size_coins"]),
            entry_price=float(row["entry_price"]),
            entry_fill_price=float(row["entry_fill_price"]),
            mark_price=float(row["mark_price"]),
            stop_loss=float(row["stop_loss"]),
            take_profit=float(row["take_profit"]),
            liquidation_price=float(row["liquidation_price"]),
            leverage=float(row["leverage"]),
            notional_usd=float(row["notional_usd"]),
            margin_locked_usd=float(row["margin_locked_usd"]),
            entry_fee_usd=float(row["entry_fee_usd"]),
            cumulative_funding_usd=float(row["cumulative_funding_usd"]),
            last_funding_hour_utc=(
                datetime.fromisoformat(last_funding_raw) if last_funding_raw else None
            ),
            initial_stop_distance_usd=(
                float(init_dist_raw) if init_dist_raw is not None else None
            ),
            trailing_active=bool(row["trailing_active"]),
            unrealized_pnl_usd=float(row["unrealized_pnl_usd"]),
            thesis=row["thesis"],
            opened_at_utc=datetime.fromisoformat(row["opened_at_utc"]),
            updated_at_utc=datetime.fromisoformat(row["updated_at_utc"]),
        )

    @staticmethod
    def _row_to_closed_trade(row: sqlite3.Row) -> ClosedTrade:
        return ClosedTrade(
            trade_id=row["trade_id"],
            position_id=row["position_id"],
            symbol=row["symbol"],
            side=row["side"],
            size_coins=float(row["size_coins"]),
            entry_price=float(row["entry_price"]),
            entry_fill_price=float(row["entry_fill_price"]),
            exit_price=float(row["exit_price"]),
            exit_fill_price=float(row["exit_fill_price"]),
            stop_loss=float(row["stop_loss"]),
            take_profit=float(row["take_profit"]),
            liquidation_price=float(row["liquidation_price"]),
            leverage=float(row["leverage"]),
            entry_notional_usd=float(row["entry_notional_usd"]),
            exit_notional_usd=float(row["exit_notional_usd"]),
            margin_locked_usd=float(row["margin_locked_usd"]),
            entry_fee_usd=float(row["entry_fee_usd"]),
            exit_fee_usd=float(row["exit_fee_usd"]),
            total_fee_usd=float(row["total_fee_usd"]),
            total_funding_usd=float(row["total_funding_usd"]),
            gross_pnl_usd=float(row["gross_pnl_usd"]),
            realized_pnl_usd=float(row["realized_pnl_usd"]),
            return_on_margin_pct=float(row["return_on_margin_pct"]),
            bankruptcy_capped=bool(row["bankruptcy_capped"]),
            close_reason=row["close_reason"],
            thesis=row["thesis"],
            opened_at_utc=datetime.fromisoformat(row["opened_at_utc"]),
            closed_at_utc=datetime.fromisoformat(row["closed_at_utc"]),
        )

    @staticmethod
    def _row_to_funding_payment(row: sqlite3.Row) -> FundingPayment:
        return FundingPayment(
            position_id=row["position_id"],
            symbol=row["symbol"],
            side=row["side"],
            funding_hour_utc=datetime.fromisoformat(row["funding_hour_utc"]),
            funding_rate_hourly=float(row["funding_rate_hourly"]),
            notional_usd=float(row["notional_usd"]),
            payment_usd=float(row["payment_usd"]),
        )

    def _compute_equity_components(
        self,
        cash_balance: float,
        positions: list[PaperPosition],
        mark_overrides: Optional[dict[str, float]] = None,
    ) -> tuple[float, float, float]:
        """Return (equity_usd, total_margin_locked, total_unrealized_pnl)."""
        total_margin = 0.0
        total_upnl = 0.0
        isolated_positions_equity = 0.0

        upper_overrides = (
            {k.upper(): v for k, v in mark_overrides.items()} if mark_overrides else None
        )
        for pos in positions:
            if upper_overrides and pos.symbol.upper() in upper_overrides:
                mark = upper_overrides[pos.symbol.upper()]
                if not math.isfinite(mark) or mark <= 0.0:
                    raise ValueError(f"Invalid mark price for {pos.symbol}: {mark}")
                upnl = _compute_unrealized_pnl(pos.side, pos.entry_fill_price, mark, pos.size_coins)
            else:
                upnl = pos.unrealized_pnl_usd

            total_margin += pos.margin_locked_usd
            total_upnl += upnl
            # Isolated margin position equity cannot drop below 0.0
            isolated_positions_equity += max(0.0, pos.margin_locked_usd + upnl)

        equity = cash_balance + isolated_positions_equity
        return equity, total_margin, total_upnl

    def _record_equity_snapshot_in_tx(
        self,
        now_iso: str,
        cash_balance: float,
        positions: list[PaperPosition],
        event: str,
    ) -> float:
        equity, total_margin, total_upnl = self._compute_equity_components(cash_balance, positions)
        self._conn.execute(
            """
            INSERT INTO equity_snapshots (
                timestamp_utc, equity_usd, cash_balance_usd,
                margin_locked_usd, unrealized_pnl_usd, event
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (now_iso, equity, cash_balance, total_margin, total_upnl, event),
        )
        return equity

    def get_open_positions(self) -> list[PaperPosition]:
        """Return all currently open paper positions ordered by open timestamp."""
        rows = self._conn.execute(
            "SELECT * FROM open_positions ORDER BY opened_at_utc ASC"
        ).fetchall()
        return [self._row_to_position(r) for r in rows]

    def get_closed_trades(self, limit: int = 50) -> list[ClosedTrade]:
        """Return closed paper trades, most recent first."""
        rows = self._conn.execute(
            "SELECT * FROM closed_trades ORDER BY closed_at_utc DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._row_to_closed_trade(r) for r in rows]

    def get_funding_payments(self, limit: int = 100) -> list[FundingPayment]:
        """Return persisted hourly funding payments, most recent first."""
        rows = self._conn.execute(
            "SELECT * FROM funding_payments ORDER BY funding_hour_utc DESC, payment_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._row_to_funding_payment(r) for r in rows]

    def get_equity_curve(self) -> list[dict[str, Any]]:
        """Return the chronological equity snapshot series from SQLite."""
        rows = self._conn.execute(
            "SELECT * FROM equity_snapshots ORDER BY snapshot_id ASC"
        ).fetchall()
        return [
            {
                "snapshot_id": int(r["snapshot_id"]),
                "timestamp_utc": r["timestamp_utc"],
                "equity_usd": float(r["equity_usd"]),
                "cash_balance_usd": float(r["cash_balance_usd"]),
                "margin_locked_usd": float(r["margin_locked_usd"]),
                "unrealized_pnl_usd": float(r["unrealized_pnl_usd"]),
                "event": r["event"],
            }
            for r in rows
        ]

    def get_account_state(
        self, mark_prices: Optional[dict[str, float]] = None
    ) -> AccountState:
        """Return current simulated account balances, equity, daily drawdown, and open positions."""
        meta = self._get_meta_row()
        positions = self.get_open_positions()
        cash_balance = float(meta["cash_balance"])
        daily_start_equity = float(meta["daily_start_equity"])

        # Preview updated mark prices without mutating SQLite
        display_positions: list[PaperPosition] = []
        upper_marks = {k.upper(): v for k, v in mark_prices.items()} if mark_prices else {}
        for pos in positions:
            if pos.symbol.upper() in upper_marks:
                mark = upper_marks[pos.symbol.upper()]
                if not math.isfinite(mark) or mark <= 0.0:
                    raise ValueError(f"Invalid mark price for {pos.symbol}: {mark}")
                upnl = _compute_unrealized_pnl(pos.side, pos.entry_fill_price, mark, pos.size_coins)
                display_positions.append(
                    pos.model_copy(update={"mark_price": mark, "unrealized_pnl_usd": upnl})
                )
            else:
                display_positions.append(pos)

        equity, total_margin, total_upnl = self._compute_equity_components(
            cash_balance, display_positions
        )
        daily_dd = (
            max(0.0, (daily_start_equity - equity) / daily_start_equity)
            if daily_start_equity > 0.0
            else 0.0
        )

        return AccountState(
            initial_balance_usd=float(meta["initial_balance"]),
            cash_balance_usd=cash_balance,
            margin_locked_usd=total_margin,
            unrealized_pnl_usd=total_upnl,
            equity_usd=equity,
            daily_start_equity_usd=daily_start_equity,
            daily_date_utc=str(meta["daily_date_utc"]),
            daily_drawdown_pct=daily_dd,
            peak_equity_usd=max(float(meta["peak_equity"]), equity),
            open_positions=display_positions,
            updated_at_utc=datetime.fromisoformat(meta["updated_at_utc"]),
        )

    def open_position(
        self,
        decision: RiskDecision,
        thesis: str = "",
        now_utc: Optional[datetime] = None,
    ) -> PaperPosition:
        """Open a simulated isolated-margin perpetual position from an approved RiskDecision.

        Raises ValueError if `decision.approved` is False, side is not LONG/SHORT,
        a position for the symbol is already open, or free cash is insufficient.
        """
        if not decision.approved:
            reasons = "; ".join(decision.rejection_reasons) or "not approved by RiskGate"
            raise ValueError(f"Cannot open paper position from unapproved RiskDecision: {reasons}")
        if decision.side not in ("LONG", "SHORT"):
            raise ValueError(f"Cannot open paper position with side={decision.side!r}")
        if (
            decision.entry_price is None
            or decision.stop_loss is None
            or decision.take_profit is None
            or decision.position_size_coins <= 0.0
            or decision.effective_leverage < 1.0
        ):
            raise ValueError("Approved RiskDecision is missing required price/sizing fields.")

        side: Literal["LONG", "SHORT"] = decision.side
        symbol = decision.symbol.strip().upper()
        entry_price = float(decision.entry_price)
        stop_loss = float(decision.stop_loss)
        take_profit = float(decision.take_profit)
        size_coins = float(decision.position_size_coins)
        leverage = float(decision.effective_leverage)

        # Adverse entry slippage
        slip_factor = self.slippage_bps / 10_000.0
        if side == "LONG":
            entry_fill = entry_price * (1.0 + slip_factor)
        else:
            entry_fill = entry_price * (1.0 - slip_factor)
        if entry_fill <= 0.0:
            raise ValueError(f"Computed non-positive entry_fill_price: {entry_fill}")

        entry_notional = size_coins * entry_fill
        margin_locked = entry_notional / leverage
        entry_fee = entry_notional * (self.taker_fee_bps / 10_000.0)
        liquidation_price = estimate_isolated_liquidation_price(
            entry_price=entry_fill,
            side=side,
            leverage=leverage,
            maintenance_margin_rate=self.maintenance_margin_rate,
        )
        initial_upnl = _compute_unrealized_pnl(side, entry_fill, entry_price, size_coins)
        initial_stop_distance = abs(entry_fill - stop_loss)

        now = _utc_now(now_utc)
        now_iso = now.isoformat()
        today_utc = now.strftime("%Y-%m-%d")
        position_id = f"PAPER-{symbol}-{uuid.uuid4().hex[:8].upper()}"

        with self._conn:
            existing_sym = self._conn.execute(
                "SELECT position_id FROM open_positions WHERE symbol = ?", (symbol,)
            ).fetchone()
            if existing_sym is not None:
                raise ValueError(
                    f"Duplicate open paper position for {symbol} ({existing_sym['position_id']})."
                )

            meta = self._get_meta_row()
            cash_balance = float(meta["cash_balance"])
            required_cash = margin_locked + entry_fee
            if cash_balance + 1e-9 < required_cash:
                raise ValueError(
                    f"Insufficient free cash to open {symbol} {side}: "
                    f"need ${required_cash:,.2f} (margin ${margin_locked:,.2f} + "
                    f"fee ${entry_fee:,.2f}), available ${cash_balance:,.2f}."
                )

            # Handle UTC day rollover before mutating cash so daily_start_equity reflects pre-trade equity
            positions_before = self.get_open_positions()
            equity_before, _, _ = self._compute_equity_components(cash_balance, positions_before)
            daily_date_utc = str(meta["daily_date_utc"])
            daily_start_equity = float(meta["daily_start_equity"])
            if today_utc != daily_date_utc:
                daily_date_utc = today_utc
                daily_start_equity = equity_before

            new_cash = max(0.0, cash_balance - required_cash)

            self._conn.execute(
                """
                INSERT INTO open_positions (
                    position_id, symbol, side, size_coins, entry_price, entry_fill_price,
                    mark_price, stop_loss, take_profit, liquidation_price, leverage,
                    notional_usd, margin_locked_usd, entry_fee_usd, initial_stop_distance_usd,
                    trailing_active, unrealized_pnl_usd, thesis, opened_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    position_id,
                    symbol,
                    side,
                    size_coins,
                    entry_price,
                    entry_fill,
                    entry_price,
                    stop_loss,
                    take_profit,
                    liquidation_price,
                    leverage,
                    entry_notional,
                    margin_locked,
                    entry_fee,
                    initial_stop_distance,
                    initial_upnl,
                    thesis,
                    now_iso,
                    now_iso,
                ),
            )

            positions_after = self.get_open_positions()
            equity_after = self._record_equity_snapshot_in_tx(
                now_iso, new_cash, positions_after, f"OPEN:{symbol}"
            )
            peak_equity = max(float(meta["peak_equity"]), equity_after)

            self._conn.execute(
                """
                UPDATE account_meta
                SET cash_balance = ?, daily_start_equity = ?, daily_date_utc = ?,
                    peak_equity = ?, updated_at_utc = ?
                WHERE id = 1
                """,
                (new_cash, daily_start_equity, daily_date_utc, peak_equity, now_iso),
            )

        return PaperPosition(
            position_id=position_id,
            symbol=symbol,
            side=side,
            size_coins=size_coins,
            entry_price=entry_price,
            entry_fill_price=entry_fill,
            mark_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            liquidation_price=liquidation_price,
            leverage=leverage,
            notional_usd=entry_notional,
            margin_locked_usd=margin_locked,
            entry_fee_usd=entry_fee,
            initial_stop_distance_usd=initial_stop_distance,
            trailing_active=False,
            unrealized_pnl_usd=initial_upnl,
            thesis=thesis,
            opened_at_utc=now,
            updated_at_utc=now,
        )

    def _close_position_in_tx(
        self,
        pos: PaperPosition,
        exit_price: float,
        reason: Literal["STOP_LOSS", "TAKE_PROFIT", "LIQUIDATION", "MANUAL"],
        now: datetime,
    ) -> ClosedTrade:
        if not math.isfinite(exit_price) or exit_price <= 0.0:
            raise ValueError(f"exit_price must be finite and > 0, got {exit_price}")

        slip_factor = self.slippage_bps / 10_000.0
        if pos.side == "LONG":
            exit_fill = exit_price * (1.0 - slip_factor)
            gross_pnl = (exit_fill - pos.entry_fill_price) * pos.size_coins
        else:
            exit_fill = exit_price * (1.0 + slip_factor)
            gross_pnl = (pos.entry_fill_price - exit_fill) * pos.size_coins

        if exit_fill <= 0.0:
            raise ValueError(f"Computed non-positive exit_fill_price: {exit_fill}")

        exit_notional = pos.size_coins * exit_fill
        exit_fee = exit_notional * (self.taker_fee_bps / 10_000.0)
        total_fee = pos.entry_fee_usd + exit_fee

        # Isolated margin settlement with zero-floor bankruptcy cap + cumulative funding:
        # Since each hourly funding payment already adjusted cash_balance by `payment_usd`,
        # round-trip cash delta = (actual_payout - margin - entry_fee) + cumulative_funding_usd.
        # Normal close: net_pnl = gross_pnl - entry_fee - exit_fee + cumulative_funding_usd
        # Bankruptcy:   net_pnl = -(margin + entry_fee) + cumulative_funding_usd
        # In BOTH cases: final_cash - initial_balance == sum(realized_pnl_usd) EXACTLY.
        raw_payout = pos.margin_locked_usd + gross_pnl - exit_fee
        bankruptcy_capped = raw_payout < 0.0
        actual_payout = max(0.0, raw_payout)
        total_funding = pos.cumulative_funding_usd
        net_realized_pnl = (
            actual_payout - pos.margin_locked_usd - pos.entry_fee_usd + total_funding
        )
        return_on_margin_pct = (net_realized_pnl / pos.margin_locked_usd) * 100.0

        now_iso = now.isoformat()
        today_utc = now.strftime("%Y-%m-%d")
        trade_id = f"TRD-{pos.symbol}-{uuid.uuid4().hex[:8].upper()}"

        meta = self._get_meta_row()
        positions_before = self.get_open_positions()
        cash_before = float(meta["cash_balance"])
        equity_before, _, _ = self._compute_equity_components(cash_before, positions_before)
        daily_date_utc = str(meta["daily_date_utc"])
        daily_start_equity = float(meta["daily_start_equity"])
        if today_utc != daily_date_utc:
            daily_date_utc = today_utc
            daily_start_equity = equity_before

        new_cash = cash_before + actual_payout

        self._conn.execute("DELETE FROM open_positions WHERE position_id = ?", (pos.position_id,))
        self._conn.execute(
            """
            INSERT INTO closed_trades (
                trade_id, position_id, symbol, side, size_coins,
                entry_price, entry_fill_price, exit_price, exit_fill_price,
                stop_loss, take_profit, liquidation_price, leverage,
                entry_notional_usd, exit_notional_usd, margin_locked_usd,
                entry_fee_usd, exit_fee_usd, total_fee_usd, total_funding_usd,
                gross_pnl_usd, realized_pnl_usd, return_on_margin_pct,
                bankruptcy_capped, close_reason, thesis, opened_at_utc, closed_at_utc
            ) VALUES (
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?, ?, ?
            )
            """,
            (
                trade_id,
                pos.position_id,
                pos.symbol,
                pos.side,
                pos.size_coins,
                pos.entry_price,
                pos.entry_fill_price,
                exit_price,
                exit_fill,
                pos.stop_loss,
                pos.take_profit,
                pos.liquidation_price,
                pos.leverage,
                pos.notional_usd,
                exit_notional,
                pos.margin_locked_usd,
                pos.entry_fee_usd,
                exit_fee,
                total_fee,
                total_funding,
                gross_pnl,
                net_realized_pnl,
                return_on_margin_pct,
                1 if bankruptcy_capped else 0,
                reason,
                pos.thesis,
                pos.opened_at_utc.isoformat(),
                now_iso,
            ),
        )

        remaining_positions = self.get_open_positions()
        equity_after = self._record_equity_snapshot_in_tx(
            now_iso, new_cash, remaining_positions, f"CLOSE:{pos.symbol}:{reason}"
        )
        peak_equity = max(float(meta["peak_equity"]), equity_after)

        self._conn.execute(
            """
            UPDATE account_meta
            SET cash_balance = ?, daily_start_equity = ?, daily_date_utc = ?,
                peak_equity = ?, updated_at_utc = ?
            WHERE id = 1
            """,
            (new_cash, daily_start_equity, daily_date_utc, peak_equity, now_iso),
        )

        return ClosedTrade(
            trade_id=trade_id,
            position_id=pos.position_id,
            symbol=pos.symbol,
            side=pos.side,
            size_coins=pos.size_coins,
            entry_price=pos.entry_price,
            entry_fill_price=pos.entry_fill_price,
            exit_price=exit_price,
            exit_fill_price=exit_fill,
            stop_loss=pos.stop_loss,
            take_profit=pos.take_profit,
            liquidation_price=pos.liquidation_price,
            leverage=pos.leverage,
            entry_notional_usd=pos.notional_usd,
            exit_notional_usd=exit_notional,
            margin_locked_usd=pos.margin_locked_usd,
            entry_fee_usd=pos.entry_fee_usd,
            exit_fee_usd=exit_fee,
            total_fee_usd=total_fee,
            total_funding_usd=total_funding,
            gross_pnl_usd=gross_pnl,
            realized_pnl_usd=net_realized_pnl,
            return_on_margin_pct=return_on_margin_pct,
            bankruptcy_capped=bankruptcy_capped,
            close_reason=reason,
            thesis=pos.thesis,
            opened_at_utc=pos.opened_at_utc,
            closed_at_utc=now,
        )

    def close_position(
        self,
        position_id: str,
        exit_price: float,
        reason: Literal["STOP_LOSS", "TAKE_PROFIT", "LIQUIDATION", "MANUAL"] = "MANUAL",
        now_utc: Optional[datetime] = None,
    ) -> ClosedTrade:
        """Close an open paper position by `position_id` at `exit_price` (with adverse slippage & fee)."""
        now = _utc_now(now_utc)
        with self._conn:
            row = self._conn.execute(
                "SELECT * FROM open_positions WHERE position_id = ?", (position_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Open paper position not found: {position_id}")
            pos = self._row_to_position(row)
            return self._close_position_in_tx(pos, float(exit_price), reason, now)

    def apply_funding_rates(
        self,
        funding_rates_hourly: dict[str, float],
        mark_prices: dict[str, float],
        now_utc: Optional[datetime] = None,
    ) -> list[FundingPayment]:
        """Settle hourly perpetual funding on eligible open positions (idempotent per UTC hour).

        Standard crypto perpetual sign convention:
        - funding_rate > 0: LONG pays (-notional * rate), SHORT receives (+notional * rate)
        - funding_rate < 0: SHORT pays, LONG receives

        Idempotency: floors `now_utc` to its UTC hour boundary (`funding_hour_utc`). A position
        only settles if `opened_at_utc < funding_hour_utc` AND
        `(last_funding_hour_utc is None or last_funding_hour_utc < funding_hour_utc)`.
        """
        upper_rates: dict[str, float] = {}
        for sym, rate in funding_rates_hourly.items():
            if not math.isfinite(rate):
                raise ValueError(f"Invalid hourly funding rate for {sym}: {rate}")
            upper_rates[sym.strip().upper()] = float(rate)

        upper_marks: dict[str, float] = {}
        for sym, px in mark_prices.items():
            if not math.isfinite(px) or px <= 0.0:
                raise ValueError(f"Invalid mark price for {sym}: {px}")
            upper_marks[sym.strip().upper()] = float(px)

        now = _utc_now(now_utc)
        now_iso = now.isoformat()
        today_utc = now.strftime("%Y-%m-%d")
        funding_hour = now.replace(minute=0, second=0, microsecond=0)
        funding_hour_iso = funding_hour.isoformat()

        payments: list[FundingPayment] = []

        with self._conn:
            meta_before = self._get_meta_row()
            positions = self.get_open_positions()
            cash_balance = float(meta_before["cash_balance"])
            daily_date_utc = str(meta_before["daily_date_utc"])
            daily_start_equity = float(meta_before["daily_start_equity"])

            if today_utc != daily_date_utc:
                pre_equity, _, _ = self._compute_equity_components(cash_balance, positions)
                daily_date_utc = today_utc
                daily_start_equity = pre_equity

            for pos in positions:
                sym = pos.symbol.upper()
                if sym not in upper_rates or sym not in upper_marks:
                    continue
                if pos.opened_at_utc >= funding_hour:
                    continue
                if pos.last_funding_hour_utc is not None and pos.last_funding_hour_utc >= funding_hour:
                    continue

                rate = upper_rates[sym]
                mark = upper_marks[sym]
                notional = pos.size_coins * mark
                payment_usd = (-notional * rate) if pos.side == "LONG" else (notional * rate)
                cash_balance += payment_usd

                self._conn.execute(
                    """
                    UPDATE open_positions
                    SET cumulative_funding_usd = cumulative_funding_usd + ?,
                        last_funding_hour_utc = ?,
                        updated_at_utc = ?
                    WHERE position_id = ?
                    """,
                    (payment_usd, funding_hour_iso, now_iso, pos.position_id),
                )
                self._conn.execute(
                    """
                    INSERT INTO funding_payments (
                        position_id, symbol, side, funding_hour_utc,
                        funding_rate_hourly, notional_usd, payment_usd, recorded_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pos.position_id,
                        sym,
                        pos.side,
                        funding_hour_iso,
                        rate,
                        notional,
                        payment_usd,
                        now_iso,
                    ),
                )
                payments.append(
                    FundingPayment(
                        position_id=pos.position_id,
                        symbol=sym,
                        side=pos.side,
                        funding_hour_utc=funding_hour,
                        funding_rate_hourly=rate,
                        notional_usd=notional,
                        payment_usd=payment_usd,
                    )
                )

            if payments:
                updated_positions = self.get_open_positions()
                equity_after = self._record_equity_snapshot_in_tx(
                    now_iso, cash_balance, updated_positions, "FUNDING"
                )
                peak_equity = max(float(meta_before["peak_equity"]), equity_after)
                self._conn.execute(
                    """
                    UPDATE account_meta
                    SET cash_balance = ?, daily_start_equity = ?, daily_date_utc = ?,
                        peak_equity = ?, updated_at_utc = ?
                    WHERE id = 1
                    """,
                    (cash_balance, daily_start_equity, daily_date_utc, peak_equity, now_iso),
                )

        return payments

    def update_mark_to_market(
        self,
        mark_prices: dict[str, float],
        now_utc: Optional[datetime] = None,
        price_ranges: Optional[dict[str, tuple[float, float]]] = None,
        enable_trailing_stop: bool = False,
    ) -> list[ClosedTrade]:
        """Update open positions with latest mark prices and trigger SL / TP / LIQUIDATION closes.

        Optional `price_ranges` maps `symbol -> (low, high)` for intra-bar / intra-interval
        wick-aware trigger checks. Trigger precedence is ALWAYS conservative:
        1. LIQUIDATION
        2. STOP_LOSS
        3. TAKE_PROFIT (so an intra-bar wick hitting both SL and TP resolves as STOP_LOSS)

        When `enable_trailing_stop=True`, stop-loss ratcheting (breakeven+buffer at >= 1.5R,
        trailing at >= 2.0R) runs STRICTLY AFTER surviving this bar's trigger evaluation
        to avoid any same-bar lookahead.
        """
        upper_marks: dict[str, float] = {}
        for sym, px in mark_prices.items():
            if not math.isfinite(px) or px <= 0.0:
                raise ValueError(f"Invalid mark price for {sym}: {px}")
            upper_marks[sym.strip().upper()] = float(px)

        upper_ranges: dict[str, tuple[float, float]] = {}
        if price_ranges is not None:
            for sym, bounds in price_ranges.items():
                low_px, high_px = bounds
                if (
                    not math.isfinite(low_px)
                    or not math.isfinite(high_px)
                    or low_px <= 0.0
                    or high_px <= 0.0
                    or low_px > high_px
                ):
                    raise ValueError(
                        f"Invalid price_range for {sym}: ({low_px}, {high_px}); expected 0 < low <= high."
                    )
                upper_ranges[sym.strip().upper()] = (float(low_px), float(high_px))

        now = _utc_now(now_utc)
        now_iso = now.isoformat()
        today_utc = now.strftime("%Y-%m-%d")
        closed_trades: list[ClosedTrade] = []

        with self._conn:
            # Roll over UTC day baseline BEFORE applying new mark-to-market PnL/closes
            meta_before = self._get_meta_row()
            positions = self.get_open_positions()
            if today_utc != str(meta_before["daily_date_utc"]):
                pre_equity, _, _ = self._compute_equity_components(
                    float(meta_before["cash_balance"]), positions
                )
                self._conn.execute(
                    """
                    UPDATE account_meta
                    SET daily_start_equity = ?, daily_date_utc = ?, updated_at_utc = ?
                    WHERE id = 1
                    """,
                    (pre_equity, today_utc, now_iso),
                )

            for pos in positions:
                sym = pos.symbol.upper()
                if sym not in upper_marks:
                    continue
                mark = upper_marks[sym]
                has_range = sym in upper_ranges
                if has_range:
                    bar_low, bar_high = upper_ranges[sym]
                    eff_low = min(bar_low, mark)
                    eff_high = max(bar_high, mark)
                else:
                    eff_low = mark
                    eff_high = mark

                trigger_reason: Optional[Literal["LIQUIDATION", "STOP_LOSS", "TAKE_PROFIT"]] = None
                exit_ref_price = mark

                if pos.side == "LONG":
                    if eff_low <= pos.liquidation_price:
                        trigger_reason = "LIQUIDATION"
                        exit_ref_price = min(mark, pos.liquidation_price) if has_range else mark
                    elif eff_low <= pos.stop_loss:
                        trigger_reason = "STOP_LOSS"
                        exit_ref_price = min(mark, pos.stop_loss) if has_range else mark
                    elif eff_high >= pos.take_profit:
                        trigger_reason = "TAKE_PROFIT"
                        exit_ref_price = pos.take_profit if has_range else mark
                else:  # SHORT
                    if eff_high >= pos.liquidation_price:
                        trigger_reason = "LIQUIDATION"
                        exit_ref_price = max(mark, pos.liquidation_price) if has_range else mark
                    elif eff_high >= pos.stop_loss:
                        trigger_reason = "STOP_LOSS"
                        exit_ref_price = max(mark, pos.stop_loss) if has_range else mark
                    elif eff_low <= pos.take_profit:
                        trigger_reason = "TAKE_PROFIT"
                        exit_ref_price = pos.take_profit if has_range else mark

                if trigger_reason is not None:
                    closed = self._close_position_in_tx(pos, exit_ref_price, trigger_reason, now)
                    closed_trades.append(closed)
                else:
                    upnl = _compute_unrealized_pnl(
                        pos.side, pos.entry_fill_price, mark, pos.size_coins
                    )
                    new_stop_loss = pos.stop_loss
                    new_trailing_active = pos.trailing_active

                    if enable_trailing_stop:
                        init_dist = (
                            pos.initial_stop_distance_usd
                            if (pos.initial_stop_distance_usd is not None and pos.initial_stop_distance_usd > 0.0)
                            else abs(pos.entry_fill_price - pos.stop_loss)
                        )
                        if init_dist > 0.0:
                            candidate_sl: Optional[float] = None
                            if pos.side == "LONG":
                                favorable_move = mark - pos.entry_fill_price
                                if favorable_move >= 2.0 * init_dist:
                                    candidate_sl = mark - 1.5 * init_dist
                                elif favorable_move >= 1.5 * init_dist:
                                    candidate_sl = pos.entry_fill_price * 1.0015
                                if (
                                    candidate_sl is not None
                                    and candidate_sl > new_stop_loss
                                    and candidate_sl < mark
                                ):
                                    new_stop_loss = candidate_sl
                                    new_trailing_active = True
                            else:  # SHORT
                                favorable_move = pos.entry_fill_price - mark
                                if favorable_move >= 2.0 * init_dist:
                                    candidate_sl = mark + 1.5 * init_dist
                                elif favorable_move >= 1.5 * init_dist:
                                    candidate_sl = pos.entry_fill_price * 0.9985
                                if (
                                    candidate_sl is not None
                                    and candidate_sl < new_stop_loss
                                    and candidate_sl > mark
                                ):
                                    new_stop_loss = candidate_sl
                                    new_trailing_active = True

                    self._conn.execute(
                        """
                        UPDATE open_positions
                        SET mark_price = ?, unrealized_pnl_usd = ?, stop_loss = ?,
                            trailing_active = ?, updated_at_utc = ?
                        WHERE position_id = ?
                        """,
                        (
                            mark,
                            upnl,
                            new_stop_loss,
                            1 if new_trailing_active else 0,
                            now_iso,
                            pos.position_id,
                        ),
                    )

            meta = self._get_meta_row()
            cash_balance = float(meta["cash_balance"])
            remaining_positions = self.get_open_positions()
            equity = self._record_equity_snapshot_in_tx(
                now_iso, cash_balance, remaining_positions, "MARK_TO_MARKET"
            )

            daily_date_utc = str(meta["daily_date_utc"])
            daily_start_equity = float(meta["daily_start_equity"])
            if today_utc != daily_date_utc:
                daily_date_utc = today_utc
                daily_start_equity = equity
            peak_equity = max(float(meta["peak_equity"]), equity)

            self._conn.execute(
                """
                UPDATE account_meta
                SET daily_start_equity = ?, daily_date_utc = ?,
                    peak_equity = ?, updated_at_utc = ?
                WHERE id = 1
                """,
                (daily_start_equity, daily_date_utc, peak_equity, now_iso),
            )

        return closed_trades

    def get_stats(
        self, mark_prices: Optional[dict[str, float]] = None
    ) -> AccountStats:
        """Compute honest, fee-inclusive performance stats from the SQLite journal."""
        state = self.get_account_state(mark_prices=mark_prices)
        all_closed_rows = self._conn.execute(
            "SELECT * FROM closed_trades ORDER BY closed_at_utc ASC, rowid ASC"
        ).fetchall()
        closed_trades = [self._row_to_closed_trade(r) for r in all_closed_rows]

        total_trades = len(closed_trades)
        wins = sum(1 for t in closed_trades if t.realized_pnl_usd > 0.0)
        losses = sum(1 for t in closed_trades if t.realized_pnl_usd < 0.0)
        breakeven = total_trades - wins - losses

        win_rate_pct = (wins / total_trades * 100.0) if total_trades > 0 else 0.0
        gross_profit = sum(t.realized_pnl_usd for t in closed_trades if t.realized_pnl_usd > 0.0)
        gross_loss = abs(sum(t.realized_pnl_usd for t in closed_trades if t.realized_pnl_usd < 0.0))
        net_realized_pnl = sum(t.realized_pnl_usd for t in closed_trades)

        closed_fees = sum(t.total_fee_usd for t in closed_trades)
        open_entry_fees = sum(p.entry_fee_usd for p in state.open_positions)
        total_fees = closed_fees + open_entry_fees

        closed_funding = sum(t.total_funding_usd for t in closed_trades)
        open_funding = sum(p.cumulative_funding_usd for p in state.open_positions)
        total_funding = closed_funding + open_funding

        if total_trades == 0:
            profit_factor: Optional[float] = None
            profit_factor_note = "no_closed_trades"
        elif gross_loss == 0.0:
            profit_factor = None
            profit_factor_note = (
                "no_losses_yet_unbounded" if gross_profit > 0.0 else "no_profit_or_loss"
            )
        else:
            profit_factor = gross_profit / gross_loss
            profit_factor_note = "computed"

        # Compute true peak-to-trough max drawdown across persisted equity curve + current equity
        snapshot_rows = self._conn.execute(
            "SELECT equity_usd FROM equity_snapshots ORDER BY snapshot_id ASC"
        ).fetchall()
        equity_curve = [float(r["equity_usd"]) for r in snapshot_rows]
        equity_curve.append(state.equity_usd)

        running_peak = 0.0
        max_dd_ratio = 0.0
        for eq in equity_curve:
            if eq > running_peak:
                running_peak = eq
            if running_peak > 0.0:
                dd = (running_peak - eq) / running_peak
                if dd > max_dd_ratio:
                    max_dd_ratio = dd

        return_pct = (
            ((state.equity_usd - state.initial_balance_usd) / state.initial_balance_usd) * 100.0
            if state.initial_balance_usd > 0.0
            else 0.0
        )

        return AccountStats(
            initial_balance_usd=state.initial_balance_usd,
            current_equity_usd=state.equity_usd,
            cash_balance_usd=state.cash_balance_usd,
            margin_locked_usd=state.margin_locked_usd,
            unrealized_pnl_usd=state.unrealized_pnl_usd,
            net_realized_pnl_usd=net_realized_pnl,
            gross_profit_usd=gross_profit,
            gross_loss_usd=gross_loss,
            total_fees_usd=total_fees,
            total_funding_usd=total_funding,
            return_pct=return_pct,
            daily_start_equity_usd=state.daily_start_equity_usd,
            daily_drawdown_pct=state.daily_drawdown_pct * 100.0,
            max_drawdown_pct=max_dd_ratio * 100.0,
            total_trades=total_trades,
            wins=wins,
            losses=losses,
            breakeven=breakeven,
            open_positions_count=len(state.open_positions),
            win_rate_pct=win_rate_pct,
            profit_factor=profit_factor,
            profit_factor_note=profit_factor_note,
        )


__all__ = ["PAPER_TRADING_ONLY", "PaperTrader"]
