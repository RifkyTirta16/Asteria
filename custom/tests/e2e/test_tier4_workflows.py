"""Tier 4 E2E Real-World Application Workflow Scenarios (R1, R2, R3 — 6 scenarios total)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.models import BacktestReport
from custom.engine.paper_trader import PAPER_TRADING_ONLY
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
    make_synthetic_snapshot,
    run_cli_subprocess,
    strict_json_loads,
)


# ===========================================================================
# R1 Scenarios (#5 & #3 in TEST_INFRA.md)
# ===========================================================================


def test_r1_t4_cli_subprocess_backtest_1h_4h_compare_json_offline(
    mock_hyperliquid_server: Any,
) -> None:
    # 1. Verify raw `python -m custom.cli` rejects invalid --days cleanly with exit code 2
    err_proc = run_cli_subprocess(["--backtest", "--days", "0"], timeout=15.0)
    assert err_proc.returncode == 2
    assert err_proc.stderr.strip() != ""

    # 2. Verify full 190d 1h+4h compare backtest via isolated subprocess against local mock HTTP server
    ok_proc = mock_hyperliquid_server.run_cli(
        [
            "--backtest",
            "--symbols",
            "BTC,ETH,SOL",
            "--timeframes",
            "1h,4h",
            "--strategy",
            "compare",
            "--days",
            "190",
            "--json",
        ],
        timeout=60.0,
    )
    assert ok_proc.returncode == 0, f"stderr: {ok_proc.stderr}"
    assert "\x1b[" not in ok_proc.stdout

    payload = strict_json_loads(ok_proc.stdout)
    assert payload["paper_trading_only"] is True
    assert payload["mode"] == "walk_forward_backtest_compare"

    for profile_key in ("baseline_legacy", "regime_filtered"):
        rep = BacktestReport.model_validate(payload[profile_key])
        assert rep.days >= 180
        assert set(rep.per_symbol_buy_and_hold_pct.keys()) == {"BTC", "ETH", "SOL"}
        assert rep.in_sample.bars_evaluated >= 1
        assert rep.out_of_sample.bars_evaluated >= 1
        assert rep.overall.sharpe_ratio is None or isinstance(rep.overall.sharpe_ratio, float)
        assert rep.overall.sortino_ratio is None or isinstance(rep.overall.sortino_ratio, float)

    # Confirm zero 15m candleSnapshot requests were issued
    candle_reqs = [
        r for r in mock_hyperliquid_server.state.http_requests if r.get("type") == "candleSnapshot"
    ]
    assert len(candle_reqs) >= 6
    assert all((r.get("req") or {}).get("interval") != "15m" for r in candle_reqs)


def test_r1_t4_verify_completed_180d_report_and_json_parity() -> None:
    json_path = REPORTS_DIR / "walk_forward_ranging_180d.json"
    md_path = REPORTS_DIR / "walk_forward_ranging_180d_report.md"
    assert json_path.exists(), f"Missing M1 JSON artifact: {json_path}"
    assert md_path.exists(), f"Missing M1 Markdown report: {md_path}"

    data = strict_json_loads(json_path.read_text(encoding="utf-8"))
    assert_all_numbers_finite(data)
    md_text = md_path.read_text(encoding="utf-8")
    md_lower = md_text.lower()

    keys, strings = collect_keys_and_strings(data)
    tokens = keys | strings
    for sym in ("btc", "eth", "sol"):
        assert sym in tokens
    assert "regime_filtered" in tokens
    assert "baseline_legacy" in tokens
    assert "in_sample" in tokens and "out_of_sample" in tokens
    assert "ranging" in tokens
    assert any(r in tokens for r in ("trending", "volatile_chop", "non_ranging", "non-ranging"))

    # Collect primary strategy split (overall, in_sample, out_of_sample) metrics and verify strict parity
    primary_splits: list[tuple[str, float, int]] = []

    def _collect_primary_splits(node: Any, key_name: str = "") -> None:
        if isinstance(node, dict):
            ret = node.get("net_return_pct")
            trades = node.get("total_trades")
            if (
                key_name in ("overall", "in_sample", "out_of_sample")
                and isinstance(ret, (int, float))
                and not isinstance(ret, bool)
                and isinstance(trades, int)
                and not isinstance(trades, bool)
            ):
                primary_splits.append((key_name, float(ret), int(trades)))
            for k, v in node.items():
                _collect_primary_splits(v, str(k).lower())
        elif isinstance(node, list):
            for item in node:
                _collect_primary_splits(item, "")

    _collect_primary_splits(data)
    split_names = {s for s, _, _ in primary_splits}
    assert {"in_sample", "out_of_sample"}.issubset(split_names), (
        f"Expected both in_sample and out_of_sample primary split metrics in JSON; got {split_names}"
    )

    extracted_returns = [ret for _, ret, _ in primary_splits]
    extracted_trades = [tr for _, _, tr in primary_splits]
    assert extracted_returns, "Expected net_return_pct fields inside walk_forward_ranging_180d.json"
    assert extracted_trades, "Expected total_trades fields inside walk_forward_ranging_180d.json"

    for split_name, ret, trades in primary_splits:
        if ret < -0.01:
            ret_candidates = (f"{ret:.2f}", f"{ret:.1f}")
        else:
            ret_candidates = (f"{ret:.2f}", f"{ret:+.2f}", f"{ret:.1f}", f"{ret:+.1f}")
        assert any(
            re.search(rf"(?<![\d.]){re.escape(cand)}(?!\d)", md_text)
            for cand in ret_candidates
        ), f"Missing {split_name} net_return_pct={ret:.2f} (sign-preserved) in Markdown report"

        assert re.search(
            rf"(?<![\d][.,])\b{trades}\b(?![.,]\d)",
            md_text,
        ), f"Missing {split_name} total_trades={trades} in Markdown report"

    # Honest reporting check: if any negative return exists in JSON, Markdown must preserve negative sign
    if any(r < -0.01 for r in extracted_returns):
        assert re.search(r"-\d+\.\d+", md_text), "Negative metrics in JSON must not be smoothed over in report"

    assert any(tok in md_lower for tok in ("paper", "dry-run", "simulasi"))


# ===========================================================================
# R2 Scenarios (#1 & #2 in TEST_INFRA.md)
# ===========================================================================


def test_r2_t4_offline_watch_ws_max_cycles_2_subprocess_integrity(
    tmp_path: Path,
    mock_hyperliquid_server: Any,
) -> None:
    from custom.data.snapshot_store import SnapshotStore

    snap_db = tmp_path / "r2_cycle2_snap.db"
    paper_db = tmp_path / "r2_cycle2_paper.db"

    proc = mock_hyperliquid_server.popen_cli(
        [
            "--symbols",
            "BTC,ETH",
            "--mode",
            "deterministic",
            "--watch",
            "1",
            "--ws",
            "--max-cycles",
            "2",
            "--snapshot-db",
            str(snap_db),
            "--db",
            str(paper_db),
        ]
    )
    pgid = os.getpgid(proc.pid)
    stdout, stderr = proc.communicate(timeout=25.0)
    assert proc.returncode == 0, f"stdout:\n{stdout}\nstderr:\n{stderr}"

    assert_process_group_gone(pgid)
    assert find_lingering_processes(str(snap_db)) == []
    assert snap_db.exists()

    conn = sqlite3.connect(str(snap_db))
    try:
        assert conn.execute("PRAGMA integrity_check;").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        assert conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"
    finally:
        conn.close()

    with SnapshotStore(snap_db) as store:
        counts = store.get_counts()
        counts_dict = counts.model_dump() if hasattr(counts, "model_dump") else dict(counts)
        assert sum(v for k, v in counts_dict.items() if "cycle" in k.lower()) == 2
        assert sum(v for k, v in counts_dict.items() if "l2" in k.lower() or "orderbook" in k.lower()) >= 4
        assert sum(v for k, v in counts_dict.items() if "delta" in k.lower()) >= 1
        assert sum(v for k, v in counts_dict.items() if "whale" in k.lower()) >= 2


@pytest.mark.live
def test_r2_t4_live_hyperliquid_watch_ws_bounded_smoke(tmp_path: Path) -> None:
    from custom.data.snapshot_store import SnapshotStore

    snap_db = tmp_path / "live_smoke_snap.db"
    paper_db = tmp_path / "live_smoke_paper.db"

    res = run_cli_subprocess(
        [
            "--symbols",
            "BTC,ETH,SOL",
            "--mode",
            "deterministic",
            "--watch",
            "2",
            "--ws",
            "--max-cycles",
            "1",
            "--max-seconds",
            "15",
            "--snapshot-db",
            str(snap_db),
            "--db",
            str(paper_db),
        ],
        timeout=30.0,
    )
    assert res.returncode == 0, f"stderr: {res.stderr}"
    assert find_lingering_processes(str(snap_db)) == []
    assert snap_db.exists()

    conn = sqlite3.connect(str(snap_db))
    try:
        assert conn.execute("PRAGMA integrity_check;").fetchall() == [("ok",)]
    finally:
        conn.close()

    with SnapshotStore(snap_db) as store:
        counts = store.get_counts()
        counts_dict = counts.model_dump() if hasattr(counts, "model_dump") else dict(counts)
        assert sum(v for k, v in counts_dict.items() if "cycle" in k.lower()) == 1
        assert sum(v for k, v in counts_dict.items() if "l2" in k.lower() or "orderbook" in k.lower()) >= 3

        whales = call_with_supported_kwargs(
            store.query_whale_snapshots_at,
            as_of_ms=int(time.time() * 1000) + 60_000,
        )
        assert any(get_attr_or_key(w, "fetch_error") is None for w in whales)


# ===========================================================================
# R3 Scenarios (#4 & #6 in TEST_INFRA.md)
# ===========================================================================


def test_tier4_full_repo_safety_ast_and_hygiene_gate() -> None:
    # 1. Zero bare or silent except across entire custom/ tree
    except_violations = find_bare_or_silent_excepts(iter_custom_python_files(include_tests=True))
    assert except_violations == [], f"AST except violations: {except_violations}"

    # 2. All Pydantic BaseModel subclasses in custom/ enforce allow_inf_nan=False
    model_violations, audited_count = audit_pydantic_allow_inf_nan(include_tests=False)
    assert audited_count >= 27
    assert model_violations == [], f"Pydantic strictness violations: {model_violations}"

    # 3. Safety constants remain active
    assert PAPER_TRADING_ONLY is True
    assert PAPER_COPILOT_ONLY is True
    assert LIVE_EXECUTION_HARD_DISABLED is True

    # 4. RiskGate remains strictly free of LLM/network/random imports
    rg_imports = extract_module_imports(CUSTOM_DIR / "engine" / "risk_gate.py")
    forbidden_rg = {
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
    assert rg_imports.isdisjoint(forbidden_rg)

    # 5. FinceptTerminal upstream directory is 100% clean and has zero C++/Qt6 artifacts
    assert_fincept_terminal_clean()


def test_tier4_mcp_and_finagent_bridge_subprocess_safety_workflow() -> None:
    # 1. MCP JSON-RPC stdio subprocess workflow
    mcp_requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1.0"}},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "futures_paper_portfolio", "arguments": {"db_path": ":memory:"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "futures_copilot_ticket",
                "arguments": {
                    "operation": "confirm",
                    "ticket_id": "TKT-FAKE",
                    "confirm_token": "DEAD0000",
                    "execution_target": "live",
                    "db_path": ":memory:",
                },
            },
        },
    ]
    mcp_stdin = "\n".join(json.dumps(r) for r in mcp_requests) + "\n"
    mcp_proc = run_cli_subprocess([], stdin_text=mcp_stdin, module="custom.integration.mcp_server", timeout=20.0)
    assert mcp_proc.returncode == 0, f"MCP stderr: {mcp_proc.stderr}"
    mcp_lines = [line for line in mcp_proc.stdout.splitlines() if line.strip()]
    assert len(mcp_lines) == 4  # notifications/initialized emits zero stdout lines

    responses = [strict_json_loads(line) for line in mcp_lines]
    assert [r["id"] for r in responses] == [1, 2, 3, 4]
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert {"futures_paper_portfolio", "futures_copilot_ticket", "futures_backtest_walk_forward"}.issubset(tool_names)

    portfolio_json = strict_json_loads(responses[2]["result"]["content"][0]["text"])
    assert portfolio_json["paper_trading_only"] is True
    assert portfolio_json["live_execution_hard_disabled"] is True

    assert responses[3]["result"]["isError"] is True
    assert "LIVE_EXECUTION_BLOCKED" in responses[3]["result"]["content"][0]["text"]

    # 2. FinAgent Bridge --stdin --stream subprocess workflow
    snap = make_synthetic_snapshot("BTC", direction="bullish", regime="trending", imbalance_ratio=0.35)
    bridge_payload = {
        "action": "run",
        "api_keys": {"TEST_BRIDGE_KEY": "BRIDGE_SECRET_XYZ"},
        "params": {
            "symbols": ["BTC"],
            "mode": "deterministic",
            "equity_usd": 10_000.0,
            "snapshot": snap.to_json_dict(),
        },
    }
    bridge_proc = run_cli_subprocess(
        ["--stdin", "--stream"],
        stdin_text=json.dumps(bridge_payload),
        module="custom.integration.finagent_bridge",
        timeout=20.0,
    )
    assert bridge_proc.returncode == 0, f"Bridge stderr: {bridge_proc.stderr}"
    assert "BRIDGE_SECRET_XYZ" not in bridge_proc.stdout
    assert "BRIDGE_SECRET_XYZ" not in bridge_proc.stderr

    bridge_lines = [line for line in bridge_proc.stdout.splitlines() if line.strip()]
    assert any(line.startswith("THINKING:") for line in bridge_lines)
    assert any(line.startswith("TOKEN:") for line in bridge_lines)
    assert any(line.startswith("DONE:") for line in bridge_lines)
    final_json = strict_json_loads(bridge_lines[-1])
    assert final_json["success"] is True
    assert final_json["paper_trading_only"] is True
    assert "BTC" in final_json["debates"]
    assert "BTC" in final_json["risk_decisions"]
