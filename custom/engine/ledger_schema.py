"""Schema and initial balances for the standalone SQLite paper ledger."""

from __future__ import annotations

import sqlite3
from datetime import datetime


def initialize_ledger(conn: sqlite3.Connection, initial_balance_usd: float, now: datetime) -> None:
    now_iso = now.isoformat()
    today_utc = now.strftime("%Y-%m-%d")

    with conn:
        conn.execute(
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
        conn.execute(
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
        conn.execute(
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
        conn.execute(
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
        conn.execute(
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
        conn.execute(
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
        open_cols = {row["name"] for row in conn.execute("PRAGMA table_info(open_positions)").fetchall()}
        if "cumulative_funding_usd" not in open_cols:
            conn.execute(
                "ALTER TABLE open_positions ADD COLUMN cumulative_funding_usd REAL NOT NULL DEFAULT 0.0"
            )
        if "last_funding_hour_utc" not in open_cols:
            conn.execute("ALTER TABLE open_positions ADD COLUMN last_funding_hour_utc TEXT")
        if "initial_stop_distance_usd" not in open_cols:
            conn.execute("ALTER TABLE open_positions ADD COLUMN initial_stop_distance_usd REAL")
        if "trailing_active" not in open_cols:
            conn.execute("ALTER TABLE open_positions ADD COLUMN trailing_active INTEGER NOT NULL DEFAULT 0")

        closed_cols = {row["name"] for row in conn.execute("PRAGMA table_info(closed_trades)").fetchall()}
        if "total_funding_usd" not in closed_cols:
            conn.execute("ALTER TABLE closed_trades ADD COLUMN total_funding_usd REAL NOT NULL DEFAULT 0.0")

        existing = conn.execute("SELECT id FROM account_meta WHERE id = 1").fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO account_meta (
                    id, initial_balance, cash_balance, daily_start_equity,
                    daily_date_utc, peak_equity, updated_at_utc
                ) VALUES (1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    initial_balance_usd,
                    initial_balance_usd,
                    initial_balance_usd,
                    today_utc,
                    initial_balance_usd,
                    now_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO equity_snapshots (
                    timestamp_utc, equity_usd, cash_balance_usd,
                    margin_locked_usd, unrealized_pnl_usd, event
                ) VALUES (?, ?, ?, 0.0, 0.0, 'INIT')
                """,
                (now_iso, initial_balance_usd, initial_balance_usd),
            )
