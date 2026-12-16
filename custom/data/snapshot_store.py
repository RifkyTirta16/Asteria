"""Persistent snapshot store for Whale + Orderbook L2 + Tick data (Fase 5B).

Provides a clean `SnapshotStore` abstraction with an initial `SQLiteSnapshotStore`
implementation (WAL mode). The schema uses column types & indexes that map directly
to PostgreSQL in Fase 6, and every query enforces strict point-in-time (zero-lookahead)
semantics: only snapshots with `timestamp_ms <= requested_ms` are ever returned.

All float payloads are validated finite (no NaN/Inf) before being written.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator

from custom.data.schemas import (
    L2BookSnapshotRecord,
    MarketWhaleSnapshot,
)

_DEFAULT_DB_PATH = "custom/snapshots.db"
_WAL_BUSY_TIMEOUT_MS = 5000


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _ts_ms(value: datetime) -> int:
    return int(_ensure_utc(value).timestamp() * 1000)


def _require_finite(value: Any, label: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a finite number, got {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{label} must be finite (no NaN/Inf), got {value!r}")
    return parsed


class SnapshotStoreCounts(BaseModel):
    """Aggregate row counts exposed by `get_counts()`."""

    model_config = ConfigDict(allow_inf_nan=False)

    snapshot_cycles: int = Field(..., ge=0)
    market_l2_snapshots: int = Field(..., ge=0)
    whale_wallet_snapshots: int = Field(..., ge=0)
    whale_symbol_summaries: int = Field(..., ge=0)
    whale_delta_events: int = Field(..., ge=0)
    exchange_flow_snapshots: int = Field(..., ge=0)


class SnapshotStore:
    """Persistent snapshot store (SQLite/WAL backend).

    Concrete implementation of the `SnapshotStore` abstraction. Enforces strict
    point-in-time (zero-lookahead) semantics: only snapshots with
    `timestamp_ms <= requested_ms` are ever returned. All float payloads are
    validated finite (no NaN/Inf) before being written.
    """
    def __init__(self, db_file: str = _DEFAULT_DB_PATH) -> None:
        self.db_file = db_file
        self._conn: Optional[sqlite3.Connection] = None
        self._open()

    def _open(self) -> None:
        readonly = self.db_file == ":memory:"
        self._conn = sqlite3.connect(self.db_file, timeout=30.0, isolation_level=None)
        conn = self._conn
        assert conn is not None
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(f"PRAGMA busy_timeout = {_WAL_BUSY_TIMEOUT_MS};")
        if readonly:
            conn.execute("PRAGMA journal_mode = MEMORY;")
        else:
            conn.execute("PRAGMA journal_mode = WAL;")
        self._create_schema()

    def _create_schema(self) -> None:
        conn = self._conn
        assert conn is not None
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS snapshot_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at_utc TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                symbols_json TEXT NOT NULL,
                source_mode TEXT NOT NULL DEFAULT 'cli_watch_ws',
                ws_enabled INTEGER NOT NULL DEFAULT 0,
                errors_json TEXT NOT NULL DEFAULT '[]'
            );

            CREATE TABLE IF NOT EXISTS market_l2_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle_id INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                recorded_at_utc TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                collected_at_ms INTEGER NOT NULL,
                source TEXT NOT NULL,
                mark_price REAL NOT NULL,
                index_price REAL,
                funding_rate_hourly REAL NOT NULL,
                open_interest_usd REAL NOT NULL,
                volume_24h_usd REAL NOT NULL,
                best_bid REAL NOT NULL,
                best_ask REAL NOT NULL,
                spread_bps REAL NOT NULL,
                imbalance_ratio REAL NOT NULL,
                bid_depth_usd REAL NOT NULL,
                ask_depth_usd REAL NOT NULL,
                regime_1h TEXT,
                adx_1h REAL,
                er_1h REAL,
                raw_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (cycle_id) REFERENCES snapshot_runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS whale_wallet_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle_id INTEGER NOT NULL,
                address TEXT NOT NULL,
                wallet TEXT NOT NULL,
                label TEXT NOT NULL,
                wallet_type TEXT NOT NULL,
                account_value_usd REAL NOT NULL,
                total_notional_usd REAL NOT NULL,
                withdrawable_usd REAL NOT NULL,
                fetch_error TEXT,
                positions_json TEXT NOT NULL DEFAULT '[]',
                recorded_at_utc TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                FOREIGN KEY (cycle_id) REFERENCES snapshot_runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS whale_symbol_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle_id INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                recorded_at_utc TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                net_notional_usd REAL NOT NULL,
                healthy_net_notional_usd REAL NOT NULL,
                directional_healthy_net_notional_usd REAL NOT NULL,
                market_maker_net_notional_usd REAL NOT NULL,
                underwater_long_pct REAL NOT NULL,
                underwater_short_pct REAL NOT NULL,
                bagholder_warning INTEGER NOT NULL DEFAULT 0,
                signal_quality TEXT NOT NULL DEFAULT 'neutral',
                FOREIGN KEY (cycle_id) REFERENCES snapshot_runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS whale_delta_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle_id INTEGER NOT NULL,
                address TEXT NOT NULL,
                label TEXT NOT NULL,
                wallet_type TEXT NOT NULL,
                symbol TEXT NOT NULL,
                event_type TEXT NOT NULL,
                side TEXT NOT NULL,
                delta_notional_usd REAL NOT NULL,
                new_notional_usd REAL NOT NULL,
                recorded_at_utc TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                FOREIGN KEY (cycle_id) REFERENCES snapshot_runs(run_id)
            );

            CREATE TABLE IF NOT EXISTS exchange_flow_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cycle_id INTEGER NOT NULL,
                recorded_at_utc TEXT NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                status TEXT NOT NULL,
                net_inflow_eth REAL,
                net_inflow_usd_stablecoins REAL,
                raw_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (cycle_id) REFERENCES snapshot_runs(run_id)
            );

            CREATE INDEX IF NOT EXISTS idx_market_l2_symbol_ts
                ON market_l2_snapshots(symbol, timestamp_ms);
            CREATE INDEX IF NOT EXISTS idx_market_l2_cycle_symbol
                ON market_l2_snapshots(cycle_id, symbol);
            CREATE INDEX IF NOT EXISTS idx_market_l2_collected_at
                ON market_l2_snapshots(collected_at_ms);
            CREATE INDEX IF NOT EXISTS idx_whale_wallet_addr_ts
                ON whale_wallet_snapshots(address, timestamp_ms);
            CREATE INDEX IF NOT EXISTS idx_whale_wallet_cycle
                ON whale_wallet_snapshots(cycle_id, address);
            CREATE INDEX IF NOT EXISTS idx_whale_symbol_sym_ts
                ON whale_symbol_summaries(symbol, timestamp_ms);
            CREATE INDEX IF NOT EXISTS idx_whale_delta_sym_ts
                ON whale_delta_events(symbol, timestamp_ms);
            CREATE INDEX IF NOT EXISTS idx_whale_delta_cycle
                ON whale_delta_events(cycle_id, symbol);
            CREATE INDEX IF NOT EXISTS idx_exchange_flow_ts
                ON exchange_flow_snapshots(timestamp_ms);
            """
        )

    def close(self) -> None:
        conn = self._conn
        if conn is not None:
            try:
                conn.commit()
            finally:
                conn.close()
                self._conn = None

    @property
    def _conn_ref(self) -> sqlite3.Connection:
        conn = self._conn
        if conn is None:
            raise RuntimeError("SnapshotStore is closed")
        return conn

    def record_cycle(
        self,
        snap: MarketWhaleSnapshot,
        *,
        ws_orderbooks: Optional[Sequence[L2BookSnapshotRecord]] = None,
        ws_windows: Optional[Sequence[Any]] = None,
    ) -> int:
        conn = self._conn_ref
        collected_at = _ensure_utc(snap.collected_at_utc)
        recorded_at_utc = collected_at.isoformat()
        timestamp_ms = _ts_ms(collected_at)
        symbols = [str(s).upper() for s in (snap.symbols or [])]
        symbols_json = json.dumps(symbols)
        ws_enabled = 1 if (ws_orderbooks or ws_windows) else 0
        errors_json = json.dumps(list(snap.warnings or []))

        cursor = conn.execute(
            """
            INSERT INTO snapshot_runs
                (recorded_at_utc, timestamp_ms, symbols_json, source_mode, ws_enabled, errors_json)
            VALUES (?, ?, ?, 'cli_watch_ws', ?, ?)
            """,
            (recorded_at_utc, timestamp_ms, symbols_json, ws_enabled, errors_json),
        )
        cycle_id = int(cursor.lastrowid)

        # --- Market L2 snapshots: one REST row per market + WS rows provided ---
        l2_records: list[L2BookSnapshotRecord] = []
        for sym, market in (snap.markets or {}).items():
            ob = market.orderbook
            l2_records.append(
                L2BookSnapshotRecord(
                    symbol=str(sym).upper(),
                    observed_at_utc=collected_at,
                    timestamp_ms=timestamp_ms,
                    exchange_time_ms=None,
                    source="rest_l2Book",
                    orderbook=ob,
                )
            )
        if ws_orderbooks:
            l2_records.extend(ws_orderbooks)

        for rec in l2_records:
            sym = str(rec.symbol).upper()
            ob = rec.orderbook
            conn.execute(
                """
                INSERT INTO market_l2_snapshots
                    (cycle_id, symbol, recorded_at_utc, timestamp_ms, collected_at_ms, source,
                     mark_price, index_price, funding_rate_hourly, open_interest_usd,
                     volume_24h_usd, best_bid, best_ask, spread_bps, imbalance_ratio,
                     bid_depth_usd, ask_depth_usd, regime_1h, adx_1h, er_1h, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    sym,
                    recorded_at_utc,
                    _ts_ms(rec.observed_at_utc),
                    timestamp_ms,
                    rec.source,
                    _require_finite(market.mark_price if sym in (snap.markets or {}) else ob.mid_price, f"{sym}.mark_price"),
                    _require_finite(
                        (snap.markets[sym].oracle_price if sym in (snap.markets or {}) else None)
                        or ob.mid_price,
                        f"{sym}.index_price",
                    ),
                    _require_finite(
                        (snap.markets[sym].funding_rate_hourly if sym in (snap.markets or {}) else 0.0),
                        f"{sym}.funding_rate_hourly",
                    ),
                    _require_finite(
                        (snap.markets[sym].open_interest_usd if sym in (snap.markets or {}) else 0.0),
                        f"{sym}.open_interest_usd",
                    ),
                    _require_finite(
                        (snap.markets[sym].volume_24h_usd if sym in (snap.markets or {}) else 0.0),
                        f"{sym}.volume_24h_usd",
                    ),
                    _require_finite(ob.best_bid, f"{sym}.best_bid"),
                    _require_finite(ob.best_ask, f"{sym}.best_ask"),
                    _require_finite(ob.spread_bps, f"{sym}.spread_bps"),
                    _require_finite(ob.imbalance_ratio, f"{sym}.imbalance_ratio"),
                    _require_finite(ob.bid_notional_top_n, f"{sym}.bid_depth_usd"),
                    _require_finite(ob.ask_notional_top_n, f"{sym}.ask_depth_usd"),
                    (snap.markets[sym].timeframes.get("1h").regime if sym in (snap.markets or {})
                     and snap.markets[sym].timeframes.get("1h") else "unknown"),
                    _require_finite(
                        (snap.markets[sym].timeframes.get("1h").adx_14
                         if sym in (snap.markets or {}) and snap.markets[sym].timeframes.get("1h")
                         and snap.markets[sym].timeframes["1h"].adx_14 is not None else 0.0),
                        f"{sym}.adx_1h",
                    ),
                    _require_finite(
                        (snap.markets[sym].timeframes.get("1h").efficiency_ratio_20
                         if sym in (snap.markets or {}) and snap.markets[sym].timeframes.get("1h")
                         and snap.markets[sym].timeframes["1h"].efficiency_ratio_20 is not None else 0.0),
                        f"{sym}.er_1h",
                    ),
                    json.dumps({}),
                ),
            )

        # --- Whale wallet snapshots ---
        for whale in (snap.whales or []):
            addr = str(whale.wallet).upper()
            conn.execute(
                """
                INSERT INTO whale_wallet_snapshots
                    (cycle_id, address, wallet, label, wallet_type, account_value_usd,
                     total_notional_usd, withdrawable_usd, fetch_error, positions_json,
                     recorded_at_utc, timestamp_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    addr,
                    addr,
                    whale.label,
                    whale.wallet_type,
                    _require_finite(whale.account_value_usd, f"{addr}.account_value_usd"),
                    _require_finite(whale.total_notional_usd, f"{addr}.total_notional_usd"),
                    _require_finite(whale.withdrawable_usd, f"{addr}.withdrawable_usd"),
                    whale.fetch_error,
                    json.dumps([p.model_dump(mode="json") for p in (whale.positions or [])]),
                    recorded_at_utc,
                    timestamp_ms,
                ),
            )

        # --- Whale symbol summaries ---
        for sym in symbols:
            summary = snap.whale_summary_for_symbol(sym)
            conn.execute(
                """
                INSERT INTO whale_symbol_summaries
                    (cycle_id, symbol, recorded_at_utc, timestamp_ms,
                     net_notional_usd, healthy_net_notional_usd,
                     directional_healthy_net_notional_usd, market_maker_net_notional_usd,
                     underwater_long_pct, underwater_short_pct, bagholder_warning,
                     signal_quality)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    sym,
                    recorded_at_utc,
                    timestamp_ms,
                    _require_finite(summary.get("net_notional_usd", 0.0), f"{sym}.net_notional_usd"),
                    _require_finite(summary.get("healthy_net_notional_usd", 0.0), f"{sym}.healthy_net_notional_usd"),
                    _require_finite(summary.get("directional_healthy_net_notional_usd", 0.0), f"{sym}.dir_healthy_net_notional_usd"),
                    _require_finite(summary.get("market_maker_net_notional_usd", 0.0), f"{sym}.mm_net_notional_usd"),
                    _require_finite(summary.get("underwater_long_pct", 0.0), f"{sym}.underwater_long_pct"),
                    _require_finite(summary.get("underwater_short_pct", 0.0), f"{sym}.underwater_short_pct"),
                    1 if bool(summary.get("bagholder_warning", False)) else 0,
                    str(summary.get("signal_quality", "neutral")),
                ),
            )

        # --- Whale delta events ---
        for delta in (snap.whale_deltas or []):
            conn.execute(
                """
                INSERT INTO whale_delta_events
                    (cycle_id, address, label, wallet_type, symbol, event_type, side,
                     delta_notional_usd, new_notional_usd, recorded_at_utc, timestamp_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle_id,
                    str(delta.wallet).upper(),
                    delta.label,
                    delta.wallet_type,
                    str(delta.symbol).upper(),
                    delta.event_type,
                    delta.side,
                    _require_finite(delta.delta_notional_usd, f"{delta.wallet}.delta_notional_usd"),
                    _require_finite(delta.curr_notional_usd, f"{delta.wallet}.curr_notional_usd"),
                    recorded_at_utc,
                    _ts_ms(_ensure_utc(delta.observed_at_utc)),
                ),
            )

        # --- Exchange flow snapshots ---
        flows = snap.onchain_flows
        conn.execute(
            """
            INSERT INTO exchange_flow_snapshots
                (cycle_id, recorded_at_utc, timestamp_ms, status,
                 net_inflow_eth, net_inflow_usd_stablecoins, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cycle_id,
                recorded_at_utc,
                timestamp_ms,
                flows.status,
                _require_finite(flows.net_inflow_eth or 0.0, "exchange_flow.net_inflow_eth"),
                _require_finite(flows.net_inflow_usd_stablecoins or 0.0, "exchange_flow.net_inflow_usd_stablecoins"),
                json.dumps({
                    "reason": flows.reason,
                    "lookback_hours": flows.lookback_hours,
                    "monitored_wallets": flows.monitored_wallets,
                    "events": [e.model_dump(mode="json") for e in (flows.events or [])],
                }),
            ),
        )

        conn.commit()
        return cycle_id

    def get_counts(self) -> SnapshotStoreCounts:
        conn = self._conn_ref

        def count(table: str) -> int:
            row = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()
            return int(row["c"])

        return SnapshotStoreCounts(
            snapshot_cycles=count("snapshot_runs"),
            market_l2_snapshots=count("market_l2_snapshots"),
            whale_wallet_snapshots=count("whale_wallet_snapshots"),
            whale_symbol_summaries=count("whale_symbol_summaries"),
            whale_delta_events=count("whale_delta_events"),
            exchange_flow_snapshots=count("exchange_flow_snapshots"),
        )

    def query_l2_snapshots(
        self, symbol: str, *, as_of_ms: Optional[int] = None, end_ms: Optional[int] = None
    ) -> list[sqlite3.Row]:
        conn = self._conn_ref
        sym = str(symbol).upper()
        limit_ms: Optional[int] = None
        if as_of_ms is not None:
            limit_ms = int(as_of_ms)
        elif end_ms is not None:
            limit_ms = int(end_ms)
        if limit_ms is not None:
            rows = conn.execute(
                """
                SELECT * FROM market_l2_snapshots
                WHERE symbol = ? AND timestamp_ms <= ?
                ORDER BY timestamp_ms DESC, id DESC
                """,
                (sym, limit_ms),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM market_l2_snapshots
                WHERE symbol = ?
                ORDER BY timestamp_ms DESC, id DESC
                """,
                (sym,),
            ).fetchall()
        return list(rows)

    def query_whale_snapshots_at(
        self, *, as_of_ms: Optional[int] = None, end_ms: Optional[int] = None
    ) -> list[sqlite3.Row]:
        """Point-in-time whale snapshots: the LATEST row per wallet at/before `as_of_ms`.

        This guarantees zero-lookahead: a query at time `t` never sees a whale
        position recorded after `t`, and collapses repeat snapshots of the same
        wallet to their most recent state.
        """
        conn = self._conn_ref
        limit_ms: Optional[int] = None
        if as_of_ms is not None:
            limit_ms = int(as_of_ms)
        elif end_ms is not None:
            limit_ms = int(end_ms)
        if limit_ms is not None:
            rows = conn.execute(
                """
                SELECT w.* FROM whale_wallet_snapshots w
                INNER JOIN (
                    SELECT address, MAX(timestamp_ms) AS max_ts
                    FROM whale_wallet_snapshots
                    WHERE timestamp_ms <= ?
                    GROUP BY address
                ) latest
                  ON w.address = latest.address AND w.timestamp_ms = latest.max_ts
                WHERE w.timestamp_ms <= ?
                ORDER BY w.address
                """,
                (limit_ms, limit_ms),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM whale_wallet_snapshots
                ORDER BY timestamp_ms DESC, id DESC
                """
            ).fetchall()
        return list(rows)

    def __enter__(self) -> "SnapshotStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


SQLiteSnapshotStore = SnapshotStore

__all__ = [
    "SnapshotStore",
    "SQLiteSnapshotStore",
    "SnapshotStoreCounts",
    "_DEFAULT_DB_PATH",
]
