"""Tier 1 E2E Feature Coverage Tests (R1, R2, R3 — 21 tests total)."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from custom.cli import build_arg_parser, main
from custom.data.historical import fetch_backtest_dataset
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import (
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    TickPriceWindow,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.data.ws_feed import HyperliquidWebSocketFeed
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import (
    LIVE_EXECUTION_HARD_DISABLED,
    PAPER_COPILOT_ONLY,
    CopilotManager,
    evaluate_graduation_gate,
)
from custom.engine.ai_desk import AITradingDesk
from custom.engine.models import BacktestReport, RiskConfig
from custom.engine.paper_trader import PAPER_TRADING_ONLY, PaperTrader
from custom.engine.risk_gate import RiskGate
from custom.integration.finagent_bridge import dispatch_finagent_payload
from custom.integration.mcp_server import handle_jsonrpc_message
from custom.tests.e2e.conftest import (
    CUSTOM_DIR,
    REPORTS_DIR,
    assert_all_numbers_finite,
    assert_fincept_terminal_clean,
    assert_process_group_gone,
    audit_pydantic_allow_inf_nan,
    call_with_supported_kwargs,
    collect_keys_and_strings,
    extract_module_imports,
    find_bare_or_silent_excepts,
    find_lingering_processes,
    get_attr_or_key,
    iter_custom_python_files,
    make_synthetic_dataset,
    make_synthetic_snapshot,
    make_valid_proposal,
    strict_json_loads,
)


# ===========================================================================
# R1: 180+d `1h+4h` `ranging` Benchmark & `--backtest --timeframes` (7 tests)
# ===========================================================================


def test_r1_t1_backtest_default_and_single_strategy_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dataset = make_synthetic_dataset(symbols=("SOL",), n_1h_bars=160, regime_pattern="mixed")
    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", lambda **kwargs: dataset)

    rc = main(["--backtest", "--symbols", "SOL", "--days", "7", "--json"])
    assert rc == 0

    captured = capsys.readouterr()
    assert "\x1b[" not in captured.out
    payload = strict_json_loads(captured.out)
    assert payload["paper_trading_only"] is True
    assert payload["mode"] == "walk_forward_backtest"

    report = BacktestReport.model_validate(payload["report"])
    assert report.strategy_profile == "regime_filtered"
    assert report.symbols == ["SOL"]
    assert report.in_sample.bars_evaluated + report.out_of_sample.bars_evaluated == report.overall.bars_evaluated


def test_r1_t1_backtest_timeframes_1h_4h_parsed_and_forwarded(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build_arg_parser()
    parsed = parser.parse_args(["--backtest", "--timeframes", "1h,4h", "--days", "190"])
    assert getattr(parsed, "timeframes") == "1h,4h"

    dataset = make_synthetic_dataset(
        symbols=("BTC",),
        n_1h_bars=180,
        regime_pattern="mixed",
        include_15m=False,
    )
    recorded_calls: list[dict[str, Any]] = []

    def _spy_fetch(**kwargs: Any) -> dict[str, dict[str, Any]]:
        recorded_calls.append(dict(kwargs))
        return dataset

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", _spy_fetch)

    rc = main(["--backtest", "--symbols", "BTC", "--timeframes", "1h,4h", "--days", "190", "--json"])
    assert rc == 0
    assert len(recorded_calls) == 1
    assert recorded_calls[0]["days"] == 190
    assert tuple(recorded_calls[0]["timeframes"]) == ("1h", "4h")

    payload = strict_json_loads(capsys.readouterr().out)
    report = BacktestReport.model_validate(payload["report"])
    assert report.days >= 1


def test_r1_t1_fetch_backtest_dataset_timeframes_isolation_via_mock_http() -> None:
    seen_intervals: list[tuple[str, str]] = []
    end_dt = datetime(2026, 6, 15, 0, 0, 0, tzinfo=timezone.utc)
    end_ms = int(end_dt.timestamp() * 1000)

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode("utf-8"))
        req_type = body.get("type")
        if req_type == "candleSnapshot":
            req = body["req"]
            coin = req["coin"]
            interval = req["interval"]
            seen_intervals.append((coin, interval))
            interval_ms = TIMEFRAME_INTERVAL_MS[interval]
            start_ms = int(req["startTime"])
            req_end_ms = int(req["endTime"])
            first_ts = ((start_ms + interval_ms - 1) // interval_ms) * interval_ms
            candles = []
            ts = first_ts
            px = 100.0
            while ts <= req_end_ms:
                candles.append(
                    {
                        "t": ts,
                        "T": ts + interval_ms - 1,
                        "s": coin,
                        "i": interval,
                        "o": f"{px:.2f}",
                        "h": f"{px + 1.0:.2f}",
                        "l": f"{px - 1.0:.2f}",
                        "c": f"{px + 0.5:.2f}",
                        "v": "1000.0",
                    }
                )
                px += 0.2
                ts += interval_ms
            return httpx.Response(200, json=candles)
        if req_type == "fundingHistory":
            coin = body["coin"]
            start_ms = int(body["startTime"])
            req_end_ms = int(body["endTime"])
            first_ts = ((start_ms + 3_600_000 - 1) // 3_600_000) * 3_600_000
            points = []
            ts = first_ts
            while ts <= req_end_ms and len(points) < 500:
                points.append({"coin": coin, "fundingRate": "0.00001", "premium": "0.0", "time": ts})
                ts += 3_600_000
            return httpx.Response(200, json=points)
        return httpx.Response(400, json={"error": f"unexpected {req_type}"})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        ds = fetch_backtest_dataset(
            ["BTC", "ETH", "SOL"],
            days=10,
            timeframes=("1h", "4h"),
            end_time_utc=end_dt,
            client=client,
        )

    assert all(tf != "15m" for _, tf in seen_intervals)
    for sym in ("BTC", "ETH", "SOL"):
        assert set(ds[sym]["candles"].keys()) == {"1h", "4h"}
        assert "15m" not in ds[sym]["candles"]
        assert len(ds[sym]["candles"]["4h"]) > 10 * 6
        for tf, iv_ms in (("1h", 3_600_000), ("4h", 14_400_000)):
            for c in ds[sym]["candles"][tf]:
                assert c.timestamp_ms + iv_ms <= end_ms


def test_r1_t1_walk_forward_180d_plus_synthetic_1h_4h_execution() -> None:
    n_1h_bars = 4400  # 183.3 days
    dataset = make_synthetic_dataset(
        symbols=("BTC", "ETH", "SOL"),
        n_1h_bars=n_1h_bars,
        regime_pattern="mixed",
        include_15m=False,
    )
    for profile in ("regime_filtered", "baseline_legacy"):
        bt = WalkForwardBacktester(strategy_profile=profile)
        report = bt.run(dataset, symbols=("BTC", "ETH", "SOL"))
        assert report.days >= 180
        assert report.overall.bars_evaluated == n_1h_bars - 55
        assert set(report.per_symbol_buy_and_hold_pct.keys()) == {"BTC", "ETH", "SOL"}
        avg_bh = sum(report.per_symbol_buy_and_hold_pct.values()) / 3.0
        assert report.overall.buy_and_hold_return_pct == pytest.approx(avg_bh, abs=1e-2)
        dumped = report.model_dump_json()
        strict_json_loads(dumped)


def test_r1_t1_split_metrics_sharpe_and_sortino_populated_and_finite() -> None:
    dataset = make_synthetic_dataset(
        symbols=("BTC", "ETH"),
        n_1h_bars=260,
        regime_pattern="mixed",
        include_15m=False,
    )
    bt = WalkForwardBacktester(strategy_profile="baseline_legacy")
    report = bt.run(dataset, symbols=("BTC", "ETH"))

    for split in (report.overall, report.in_sample, report.out_of_sample):
        assert hasattr(split, "sharpe_ratio")
        assert hasattr(split, "sortino_ratio")
        if split.sharpe_ratio is not None:
            assert isinstance(split.sharpe_ratio, float)
            assert math.isfinite(split.sharpe_ratio)
        if split.sortino_ratio is not None:
            assert isinstance(split.sortino_ratio, float)
            assert math.isfinite(split.sortino_ratio)

    assert report.overall.total_trades > 0
    assert report.overall.sharpe_ratio is not None
    assert math.isfinite(report.overall.sharpe_ratio)
    strict_json_loads(report.model_dump_json())


def test_r1_t1_180d_benchmark_json_artifact_contract() -> None:
    json_path = REPORTS_DIR / "walk_forward_ranging_180d.json"
    assert json_path.exists(), f"Missing M1 benchmark JSON artifact: {json_path}"
    raw_text = json_path.read_text(encoding="utf-8")
    assert raw_text.strip()
    data = strict_json_loads(raw_text)
    assert_all_numbers_finite(data)

    keys, strings = collect_keys_and_strings(data)
    tokens = keys | strings

    # Reject placeholder tokens anywhere in JSON keys or string values
    placeholder_pat = re.compile(r"\b(?:tbd|todo|placeholder)\b", re.IGNORECASE)
    for k in keys:
        assert not placeholder_pat.search(k), f"Found placeholder key in benchmark JSON: {k!r}"
    for s in strings:
        assert not placeholder_pat.search(s), f"Found placeholder string in benchmark JSON: {s!r}"

    for sym in ("btc", "eth", "sol"):
        assert sym in tokens, f"Missing symbol {sym.upper()} in benchmark JSON"
    assert "regime_filtered" in tokens
    assert "baseline_legacy" in tokens
    assert any("buy_and_hold" in t or "buy & hold" in t for t in tokens)
    assert "in_sample" in tokens
    assert "out_of_sample" in tokens
    assert "ranging" in tokens
    assert any(r in tokens for r in ("trending", "volatile_chop", "non_ranging", "non-ranging"))
    assert "1h" in tokens and "4h" in tokens

    # Require actual numeric performance/trade/return metrics inside structured dicts
    metric_key_markers = (
        "return",
        "trade",
        "pnl",
        "win",
        "profit_factor",
        "sharpe",
        "sortino",
        "drawdown",
        "expectancy",
        "bars",
    )

    def _has_numeric_perf_metric(node: Any) -> bool:
        if isinstance(node, dict):
            for k, v in node.items():
                kl = str(k).lower()
                if (
                    isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and any(marker in kl for marker in metric_key_markers)
                ):
                    return True
                if _has_numeric_perf_metric(v):
                    return True
        elif isinstance(node, list):
            return any(_has_numeric_perf_metric(item) for item in node)
        return False

    def _has_structured_metrics_for(aliases: tuple[str, ...]) -> bool:
        found = False

        def _walk(node: Any) -> None:
            nonlocal found
            if found:
                return
            if isinstance(node, dict):
                for k, v in node.items():
                    kl = str(k).lower()
                    if kl in aliases and isinstance(v, dict) and _has_numeric_perf_metric(v):
                        found = True
                        return
                    if isinstance(v, str) and v.lower() in aliases and _has_numeric_perf_metric(node):
                        found = True
                        return
                    _walk(v)
            elif isinstance(node, list):
                for item in node:
                    _walk(item)

        _walk(data)
        return found

    for label, aliases in (
        ("regime_filtered", ("regime_filtered",)),
        ("baseline_legacy", ("baseline_legacy",)),
        ("in_sample", ("in_sample",)),
        ("out_of_sample", ("out_of_sample",)),
        ("ranging", ("ranging",)),
        ("non_ranging", ("trending", "volatile_chop", "non_ranging", "non-ranging")),
    ):
        assert _has_structured_metrics_for(aliases), (
            f"Benchmark JSON missing structured dict with numeric metrics for {label!r}"
        )

    # Check >= 180 days or transparent Hyperliquid span documentation
    has_days = False

    def _find_days(node: Any) -> None:
        nonlocal has_days
        if isinstance(node, dict):
            for k, v in node.items():
                kl = str(k).lower()
                if (
                    kl in ("days", "evaluated_days", "target_days", "actual_days", "span_days", "eval_days_span")
                    and isinstance(v, (int, float))
                    and not isinstance(v, bool)
                ):
                    if v >= 180 or ("hyperliquid" in raw_text.lower() and v >= 150):
                        has_days = True
                _find_days(v)
        elif isinstance(node, list):
            for item in node:
                _find_days(item)

    _find_days(data)
    assert has_days, "Benchmark JSON must cover >= 180 days (or transparently record actual Hyperliquid span)"


def test_r1_t1_180d_indonesian_report_markdown_contract() -> None:
    md_path = REPORTS_DIR / "walk_forward_ranging_180d_report.md"
    json_path = REPORTS_DIR / "walk_forward_ranging_180d.json"
    assert md_path.exists(), f"Missing M1 Indonesian report: {md_path}"
    assert json_path.exists(), f"Missing M1 benchmark JSON: {json_path}"

    md_text = md_path.read_text(encoding="utf-8")
    assert len(md_text) > 1500
    assert not re.search(
        r"(?:\btbd\b|\btodo\b|\bplaceholder\b|\[isi nanti\])",
        md_text,
        re.IGNORECASE,
    ), "Report contains unfinished placeholder markers"

    pct_metrics = re.findall(r"[-+]?\d+(?:\.\d+)?\s*%", md_text)
    assert len(pct_metrics) >= 6, (
        f"Report must contain substantive numerical metrics/percentages (found {len(pct_metrics)})"
    )

    md_lower = md_text.lower()
    for term in ("btc", "eth", "sol", "1h", "4h", "ranging", "regime_filtered", "baseline_legacy"):
        assert term in md_lower, f"Report missing required term {term!r}"
    assert "in-sample" in md_lower or "in_sample" in md_lower
    assert "out-of-sample" in md_lower or "oos" in md_lower
    assert "buy & hold" in md_lower or "buy and hold" in md_lower or "buy-and-hold" in md_lower

    indonesian_markers = (
        r"\bperforma\b",
        r"\brezim\b",
        r"\bmetrik\b",
        r"\bperbandingan\b",
        r"\bpengujian\b",
        r"\bkesimpulan\b",
        r"\bjujur\b",
        r"\bkritis\b",
        r"\btidak\b",
        r"\bdengan\b",
        r"\buntuk\b",
        r"\bpada\b",
        r"\bdalam\b",
        r"\bselama\b",
    )
    matched_id = sum(1 for pat in indonesian_markers if re.search(pat, md_lower))
    assert matched_id >= 4, f"Report lacks Indonesian technical prose markers (matched={matched_id})"


# ===========================================================================
# R2: SQLite Whale & L2 Persistence via `--watch --ws` (7 tests)
# ===========================================================================


def test_r2_t1_l2_book_snapshot_record_contract() -> None:
    from custom.data.schemas import L2BookSnapshotRecord

    assert L2BookSnapshotRecord.model_config.get("allow_inf_nan") is False
    ob = OrderbookSummary(
        best_bid=60_000.0,
        best_ask=60_010.0,
        mid_price=60_005.0,
        spread_bps=1.666,
        bid_notional_top_n=250_000.0,
        ask_notional_top_n=200_000.0,
        imbalance_ratio=0.1111,
        levels=10,
    )
    naive_dt = datetime(2026, 6, 1, 12, 0, 0)
    ws_rec = L2BookSnapshotRecord(
        symbol="BTC",
        observed_at_utc=naive_dt,
        timestamp_ms=int(naive_dt.replace(tzinfo=timezone.utc).timestamp() * 1000),
        exchange_time_ms=1_780_315_200_123,
        source="ws_l2Book",
        orderbook=ob,
    )
    assert ws_rec.observed_at_utc.tzinfo == timezone.utc
    round_tripped = L2BookSnapshotRecord.model_validate_json(ws_rec.model_dump_json())
    assert round_tripped == ws_rec

    rest_rec = L2BookSnapshotRecord(
        symbol="ETH",
        observed_at_utc=datetime(2026, 6, 1, 12, 1, 0, tzinfo=timezone.utc),
        timestamp_ms=1_780_315_260_000,
        exchange_time_ms=None,
        source="rest_l2Book",
        orderbook=ob,
    )
    assert rest_rec.source == "rest_l2Book"
    assert rest_rec.exchange_time_ms is None


def test_r2_t1_ws_feed_drain_orderbook_snapshots() -> None:
    from custom.data.schemas import L2BookSnapshotRecord

    feed = HyperliquidWebSocketFeed(["BTC", "ETH"])
    t1 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 12, 0, 1, tzinfo=timezone.utc)

    feed.process_raw_message(
        {
            "channel": "l2Book",
            "data": {
                "coin": "BTC",
                "time": 1_780_315_200_500,
                "levels": [
                    [{"px": "60000.0", "sz": "2.0", "n": 1}],
                    [{"px": "60010.0", "sz": "1.5", "n": 1}],
                ],
            },
        },
        now_utc=t1,
    )
    feed.process_raw_message(
        {
            "channel": "l2Book",
            "data": {
                "coin": "ETH",
                "levels": [
                    [{"px": "2500.0", "sz": "5.0", "n": 1}],
                    [{"px": "2502.0", "sz": "5.0", "n": 1}],
                ],
            },
        },
        now_utc=t2,
    )

    drained = feed.drain_orderbook_snapshots()
    assert len(drained) == 2
    assert all(isinstance(r, L2BookSnapshotRecord) for r in drained)
    assert drained[0].symbol == "BTC"
    assert drained[0].source == "ws_l2Book"
    assert drained[0].exchange_time_ms == 1_780_315_200_500
    assert drained[1].symbol == "ETH"
    assert drained[1].exchange_time_ms is None

    assert feed.drain_orderbook_snapshots() == []
    latest = feed.tracker.latest_orderbooks()
    assert set(latest.keys()) == {"BTC", "ETH"}


def test_r2_t1_snapshot_store_wal_context_and_record_cycle(tmp_path: Path) -> None:
    from custom.data.schemas import L2BookSnapshotRecord
    from custom.data.snapshot_store import SnapshotStore

    db_file = tmp_path / "snap.db"
    snap = make_synthetic_snapshot("BTC", whales=[
        WhaleWalletSnapshot(
            wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
            label="Systemic L/S",
            wallet_type="directional_whale",
            account_value_usd=2_000_000.0,
            total_notional_usd=500_000.0,
            withdrawable_usd=1_500_000.0,
            positions=[
                WhalePosition(
                    wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
                    label="Systemic L/S",
                    symbol="BTC",
                    side="LONG",
                    size_coins=5.0,
                    notional_usd=500_000.0,
                    entry_price=100_000.0,
                    unrealized_pnl_usd=5_000.0,
                )
            ],
        )
    ])
    ob_rec = L2BookSnapshotRecord(
        symbol="BTC",
        observed_at_utc=snap.collected_at_utc,
        timestamp_ms=int(snap.collected_at_utc.timestamp() * 1000),
        exchange_time_ms=int(snap.collected_at_utc.timestamp() * 1000),
        source="ws_l2Book",
        orderbook=snap.markets["BTC"].orderbook,
    )
    win = TickPriceWindow(
        symbol="BTC",
        last_price=100.0,
        window_low=99.0,
        window_high=101.0,
        tick_count=3,
        last_update_utc=snap.collected_at_utc,
    )

    with SnapshotStore(db_file) as store:
        store_conn = getattr(store, "_conn", None) or getattr(store, "conn", None)
        if store_conn is not None:
            assert store_conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
            assert store_conn.execute("PRAGMA busy_timeout;").fetchone()[0] >= 5000
        cycle_id = store.record_cycle(snap, ws_orderbooks=[ob_rec], ws_windows=[win])
        assert isinstance(cycle_id, int) and cycle_id >= 1
        counts = store.get_counts()
        counts_dict = counts.model_dump() if hasattr(counts, "model_dump") else dict(counts)
        assert sum(v for k, v in counts_dict.items() if "cycle" in k.lower()) >= 1
        assert sum(v for k, v in counts_dict.items() if "l2" in k.lower() or "orderbook" in k.lower()) >= 2

    conn = sqlite3.connect(str(db_file))
    try:
        assert conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        assert conn.execute("PRAGMA integrity_check;").fetchall() == [("ok",)]
    finally:
        conn.close()

    with SnapshotStore(db_file) as reopened:
        counts2 = reopened.get_counts()
        counts2_dict = counts2.model_dump() if hasattr(counts2, "model_dump") else dict(counts2)
        assert counts2_dict == counts_dict


def test_r2_t1_snapshot_store_memory_and_indexes(tmp_path: Path) -> None:
    from custom.data.snapshot_store import SnapshotStore

    snap = make_synthetic_snapshot("ETH")
    with SnapshotStore(":memory:") as mem_store:
        cid = mem_store.record_cycle(snap)
        assert cid >= 1
        ts_ms = int(snap.collected_at_utc.timestamp() * 1000)
        l2_rows = call_with_supported_kwargs(
            mem_store.query_l2_snapshots, symbol="ETH", as_of_ms=ts_ms + 1000
        )
        assert len(l2_rows) >= 1

    disk_db = tmp_path / "indexed.db"
    with SnapshotStore(disk_db) as disk_store:
        disk_store.record_cycle(snap)

    conn = sqlite3.connect(str(disk_db))
    try:
        idx_names = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            ).fetchall()
        ]
        indexed_col_tuples: list[tuple[str, ...]] = []
        for idx_name in idx_names:
            cols = tuple(
                r[2] for r in conn.execute(f'PRAGMA index_info("{idx_name}")').fetchall()
            )
            indexed_col_tuples.append(cols)
        assert ("symbol", "timestamp_ms") in indexed_col_tuples, f"Missing (symbol, timestamp_ms) index: {indexed_col_tuples}"
        assert ("cycle_id", "symbol") in indexed_col_tuples, f"Missing (cycle_id, symbol) index: {indexed_col_tuples}"
        assert ("collected_at_ms",) in indexed_col_tuples, f"Missing (collected_at_ms) index: {indexed_col_tuples}"
    finally:
        conn.close()


def test_r2_t1_snapshot_store_point_in_time_queries(tmp_path: Path) -> None:
    from custom.data.schemas import L2BookSnapshotRecord
    from custom.data.snapshot_store import SnapshotStore

    t1 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 6, 1, 13, 0, 0, tzinfo=timezone.utc)
    t1_ms = int(t1.timestamp() * 1000)
    t2_ms = int(t2.timestamp() * 1000)

    w1 = WhaleWalletSnapshot(
        wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
        label="Systemic L/S",
        wallet_type="directional_whale",
        account_value_usd=2_000_000.0,
        total_notional_usd=500_000.0,
        withdrawable_usd=1_500_000.0,
        positions=[
            WhalePosition(
                wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
                label="Systemic L/S",
                symbol="BTC",
                side="LONG",
                size_coins=5.0,
                notional_usd=500_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=1_000.0,
            )
        ],
    )
    w2 = WhaleWalletSnapshot(
        wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
        label="Systemic L/S",
        wallet_type="directional_whale",
        account_value_usd=2_000_000.0,
        total_notional_usd=650_000.0,
        withdrawable_usd=1_350_000.0,
        positions=[
            WhalePosition(
                wallet="0x07fd993f0fa3a185f7207adccd29f7a87404689d",
                label="Systemic L/S",
                symbol="BTC",
                side="LONG",
                size_coins=6.5,
                notional_usd=650_000.0,
                entry_price=100_000.0,
                unrealized_pnl_usd=2_000.0,
            )
        ],
    )
    snap1 = make_synthetic_snapshot("BTC", whales=[w1], collected_at_utc=t1)
    snap2 = make_synthetic_snapshot("BTC", whales=[w2], collected_at_utc=t2)

    ws_l2_1 = L2BookSnapshotRecord(
        symbol="BTC",
        observed_at_utc=t1,
        timestamp_ms=t1_ms,
        exchange_time_ms=t1_ms,
        source="ws_l2Book",
        orderbook=snap1.markets["BTC"].orderbook,
    )
    ws_l2_2 = L2BookSnapshotRecord(
        symbol="BTC",
        observed_at_utc=t2,
        timestamp_ms=t2_ms,
        exchange_time_ms=t2_ms,
        source="ws_l2Book",
        orderbook=snap2.markets["BTC"].orderbook,
    )

    with SnapshotStore(tmp_path / "pit.db") as store:
        store.record_cycle(snap1, ws_orderbooks=[ws_l2_1])
        store.record_cycle(snap2, ws_orderbooks=[ws_l2_2])

        l2_at_t1 = call_with_supported_kwargs(store.query_l2_snapshots, symbol="BTC", as_of_ms=t1_ms)
        assert len(l2_at_t1) >= 1
        for rec in l2_at_t1:
            rec_ts = get_attr_or_key(rec, "timestamp_ms")
            assert rec_ts is not None and rec_ts <= t1_ms

        whales_at_t1 = call_with_supported_kwargs(store.query_whale_snapshots_at, as_of_ms=t1_ms)
        assert len(whales_at_t1) >= 1
        for w_rec in whales_at_t1:
            ntl = get_attr_or_key(w_rec, "total_notional_usd")
            assert ntl is not None and ntl == pytest.approx(500_000.0)


def test_r2_t1_cli_watch_persistence_flags_parsing(tmp_path: Path) -> None:
    parser = build_arg_parser()
    snap_path = str(tmp_path / "custom_snap.db")
    parsed = parser.parse_args(
        ["--watch", "2", "--ws", "--snapshot-db", snap_path, "--max-cycles", "3", "--max-seconds", "20"]
    )
    assert parsed.watch == 2.0
    assert parsed.ws is True
    assert parsed.snapshot_db == snap_path
    assert parsed.max_cycles == 3
    assert parsed.max_seconds == 20.0

    defaults = parser.parse_args(["--watch", "2"])
    assert defaults.snapshot_db == "custom/snapshots.db"


def test_r2_t1_cli_watch_ws_max_seconds_bounded_exit(
    tmp_path: Path,
    mock_hyperliquid_server: Any,
) -> None:
    from custom.data.snapshot_store import SnapshotStore

    snap_db = tmp_path / "bounded_snap.db"
    paper_db = tmp_path / "bounded_paper.db"
    start = time.monotonic()
    res = mock_hyperliquid_server.run_cli(
        [
            "--symbols",
            "BTC,ETH",
            "--mode",
            "deterministic",
            "--watch",
            "1",
            "--ws",
            "--max-seconds",
            "2.5",
            "--snapshot-db",
            str(snap_db),
            "--db",
            str(paper_db),
        ],
        timeout=15.0,
    )
    elapsed = time.monotonic() - start
    assert res.returncode == 0, f"stderr: {res.stderr}"
    assert elapsed <= 10.0
    assert snap_db.exists()
    assert find_lingering_processes(str(snap_db)) == []

    with SnapshotStore(snap_db) as store:
        counts = store.get_counts()
        counts_dict = counts.model_dump() if hasattr(counts, "model_dump") else dict(counts)
        assert sum(v for k, v in counts_dict.items() if "cycle" in k.lower()) >= 1
        assert sum(v for k, v in counts_dict.items() if "l2" in k.lower() or "orderbook" in k.lower()) >= 2


# ===========================================================================
# R3: Paper-Only, Deterministic `RiskGate`, AST & Repo Hygiene (7 tests)
# ===========================================================================


def test_r3_safety_constants_active_everywhere(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert PAPER_TRADING_ONLY is True
    assert PAPER_COPILOT_ONLY is True
    assert LIVE_EXECUTION_HARD_DISABLED is True

    dataset = make_synthetic_dataset(symbols=("SOL",), n_1h_bars=120, regime_pattern="mixed")
    bt_report = WalkForwardBacktester(strategy_profile="regime_filtered").run(dataset, symbols=("SOL",))
    gate_report = evaluate_graduation_gate(bt_report)
    assert gate_report.live_execution_unlocked is False

    monkeypatch.setattr("custom.cli.fetch_backtest_dataset", lambda **kwargs: dataset)
    rc = main(["--backtest", "--symbols", "SOL", "--days", "5", "--json"])
    assert rc == 0
    cli_payload = strict_json_loads(capsys.readouterr().out)
    assert cli_payload["paper_trading_only"] is True

    mcp_resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "futures_paper_portfolio", "arguments": {"db_path": ":memory:"}},
        }
    )
    assert mcp_resp is not None
    mcp_data = strict_json_loads(mcp_resp["result"]["content"][0]["text"])
    assert mcp_data["paper_trading_only"] is True
    assert mcp_data["live_execution_hard_disabled"] is True

    bridge_resp = dispatch_finagent_payload({"action": "discover"})
    assert bridge_resp["success"] is True
    assert bridge_resp["paper_trading_only"] is True


def test_r3_risk_gate_deterministic_invariants_and_no_llm_network_imports() -> None:
    risk_gate_path = CUSTOM_DIR / "engine" / "risk_gate.py"
    imported = extract_module_imports(risk_gate_path)
    forbidden = {
        "httpx",
        "requests",
        "urllib",
        "socket",
        "websockets",
        "asyncio",
        "random",
        "secrets",
        "openai",
        "google",
        "anthropic",
        "ollama",
    }
    assert imported.isdisjoint(forbidden), f"Forbidden imports in risk_gate.py: {imported & forbidden}"

    gate = RiskGate(RiskConfig())
    proposal = make_valid_proposal("BTC", "LONG")
    fixed_dt = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)

    d1 = gate.evaluate(proposal, 10_000.0, 10_000.0, [], eval_time_utc=fixed_dt)
    d2 = gate.evaluate(proposal, 10_000.0, 10_000.0, [], eval_time_utc=fixed_dt)
    assert d1.model_dump(exclude={"evaluated_at_utc"}) == d2.model_dump(exclude={"evaluated_at_utc"})
    assert d1.approved is True
    assert d1.rr_ratio is not None and d1.rr_ratio >= 2.0
    assert d1.liquidation_buffer_pct is not None and d1.liquidation_buffer_pct >= 0.25


def test_r3_ast_zero_bare_or_silent_excepts_across_custom() -> None:
    violations = find_bare_or_silent_excepts(iter_custom_python_files(include_tests=True))
    assert violations == [], f"Found bare or silent except handlers: {violations}"


def test_r3_ast_and_runtime_all_pydantic_models_forbid_inf_nan() -> None:
    violations, audited_count = audit_pydantic_allow_inf_nan(include_tests=False)
    assert audited_count >= 27
    assert violations == [], f"Found non-strict Pydantic BaseModels: {violations}"


def test_r3_copilot_blocks_non_paper_execution_with_permission_error() -> None:
    snap = make_synthetic_snapshot("BTC", direction="bullish", regime="trending", imbalance_ratio=0.35)
    desk = AITradingDesk(mode="deterministic", strategy_profile="regime_filtered")
    gate = RiskGate(RiskConfig())

    with PaperTrader(":memory:") as trader:
        copilot = CopilotManager(paper_trader=trader, risk_gate=gate, desk=desk)
        ticket = copilot.prepare_ticket(snap, "BTC", requested_leverage=3.0)
        assert ticket.status == "PENDING_CONFIRMATION"

        with pytest.raises(PermissionError, match="LIVE_EXECUTION_BLOCKED"):
            copilot.confirm_ticket(
                ticket_id=ticket.ticket_id,
                confirm_token=ticket.confirm_token,
                current_mark_price=snap.markets["BTC"].mark_price,
                execution_target="live",
            )
        assert trader.get_open_positions() == []


def test_r3_paper_trader_refuses_unapproved_risk_decision() -> None:
    gate = RiskGate(RiskConfig())
    pass_prop = make_valid_proposal("BTC", "PASS", entry_price=None, stop_loss=None, take_profit=None)
    decision = gate.evaluate(pass_prop, 10_000.0, 10_000.0, [])
    assert decision.approved is False

    with PaperTrader(":memory:") as trader:
        with pytest.raises(ValueError, match="unapproved"):
            trader.open_position(decision)
        assert trader.get_open_positions() == []


def test_r3_fincept_terminal_clean_git_and_no_cpp_qt_artifacts() -> None:
    assert_fincept_terminal_clean()
