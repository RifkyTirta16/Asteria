"""Bloomberg-style Rich Terminal UI for Asteria AI & Whale Terminal.

Run with ONE command:
    .venv/bin/python -m custom.cli

STRICTLY PAPER TRADING ONLY:
- Live read-only market & whale data from Hyperliquid public `/info` API
  (plus optional Etherscan V2 exchange flows if ETHERSCAN_API_KEY is set).
- Deterministic RiskGate enforces every capital-preservation rule before any
  simulated paper position can be opened in SQLite.
- Responsive layout adapts cleanly between compact terminals (`width < 115`,
  including 80-col split panes with zero `$…` truncation) and full wide
  Bloomberg terminals (`width >= 115`).
- Zero live real-money execution paths.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import sys
import time
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel

from custom.console.dashboard import render_dashboard
from custom.console.formatters import WIDE_LAYOUT_MIN_WIDTH as WIDE_LAYOUT_MIN_WIDTH
from custom.console.formatters import _build_console, _fmt_price, _fmt_signed_usd
from custom.console.reports import (
    render_backtest_comparison,
    render_backtest_report,
    render_copilot_ticket,
    render_copilot_ticket_list,
    render_graduation_gate_report,
)
from custom.data.collector import DEFAULT_SYMBOLS, collect_market_whale_snapshot
from custom.data.historical import fetch_backtest_dataset
from custom.data.hyperliquid import (
    DEFAULT_TIMEFRAMES,
    TIMEFRAME_INTERVAL_MS,
    HyperliquidAPIError,
    TimeframeLiteral,
)
from custom.data.schemas import (
    L2BookSnapshotRecord,
    MarketWhaleSnapshot,
    TickPriceWindow,
    WhaleWalletSnapshot,
)
from custom.data.snapshot_store import SnapshotStore
from custom.data.ws_feed import HyperliquidWebSocketError, HyperliquidWebSocketFeed, collect_ws_ticks
from custom.engine.ai_desk import AITradingDesk, LLMProviderError
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import (
    LIVE_EXECUTION_HARD_DISABLED,
    PAPER_COPILOT_ONLY,
    CopilotManager,
    evaluate_graduation_gate,
)
from custom.engine.models import DebateResult, RiskConfig, RiskDecision, StrategyProfileLiteral
from custom.engine.paper_trader import PAPER_TRADING_ONLY, PaperTrader
from custom.engine.risk_gate import RiskGate


def _dedupe_symbols(raw_symbols: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in raw_symbols.split(","):
        sym = part.strip().upper()
        if sym and sym not in seen:
            seen.add(sym)
            out.append(sym)
    return out


def parse_timeframes(raw_timeframes: str) -> tuple[TimeframeLiteral, ...]:
    """Parse and validate comma-separated timeframes (non-empty, unique, valid, includes '1h')."""
    if not isinstance(raw_timeframes, str) or not raw_timeframes.strip():
        raise ValueError(
            "--timeframes must be a non-empty comma-separated list (e.g. '1h,4h' or '15m,1h,4h')."
        )
    parsed: list[TimeframeLiteral] = []
    seen: set[str] = set()
    valid_str = ", ".join(TIMEFRAME_INTERVAL_MS.keys())
    for raw_part in raw_timeframes.split(","):
        tf = raw_part.strip().lower()
        if not tf:
            raise ValueError("--timeframes contains an empty entry; use comma-separated values like '1h,4h'.")
        if tf not in TIMEFRAME_INTERVAL_MS:
            raise ValueError(f"Unsupported timeframe '{tf}' in --timeframes; expected one of: {valid_str}.")
        if tf in seen:
            raise ValueError(f"Duplicate timeframe '{tf}' in --timeframes.")
        seen.add(tf)
        parsed.append(tf)  # type: ignore[arg-type]
    if "1h" not in seen:
        raise ValueError("--timeframes must include '1h' because WalkForwardBacktester evaluates 1h bars.")
    return tuple(parsed)


def run_backtest(
    *,
    symbols: Sequence[str],
    days: int,
    train_ratio: float,
    leverage: float,
    initial_balance_usd: float,
    strategy: str = "regime_filtered",
    trailing_stop: Optional[bool] = None,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_TIMEFRAMES,
    as_json: bool = False,
    console: Optional[Console] = None,
) -> int:
    """Fetch real Hyperliquid historical dataset and run WalkForwardBacktester."""
    out_console = console if console is not None else _build_console()
    risk_config = RiskConfig.from_env()
    resolved_timeframes = parse_timeframes(
        timeframes if isinstance(timeframes, str) else ",".join(str(tf) for tf in timeframes)
    )
    dataset = fetch_backtest_dataset(
        symbols=symbols,
        days=days,
        timeframes=resolved_timeframes,
    )

    if strategy == "compare":
        base_bt = WalkForwardBacktester(
            risk_config=risk_config,
            initial_balance_usd=initial_balance_usd,
            requested_leverage=leverage,
            train_ratio=train_ratio,
            strategy_profile="baseline_legacy",
            enable_trailing_stop=trailing_stop,
        )
        reg_bt = WalkForwardBacktester(
            risk_config=risk_config,
            initial_balance_usd=initial_balance_usd,
            requested_leverage=leverage,
            train_ratio=train_ratio,
            strategy_profile="regime_filtered",
            enable_trailing_stop=trailing_stop,
        )
        baseline_report = base_bt.run(dataset, symbols=symbols)
        regime_report = reg_bt.run(dataset, symbols=symbols)

        if as_json:
            payload = {
                "paper_trading_only": PAPER_TRADING_ONLY,
                "mode": "walk_forward_backtest_compare",
                "timeframes": list(resolved_timeframes),
                "baseline_legacy": baseline_report.model_dump(mode="json"),
                "regime_filtered": regime_report.model_dump(mode="json"),
            }
            sys.stdout.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
            return 0

        render_backtest_comparison(out_console, baseline_report, regime_report)
        return 0

    backtester = WalkForwardBacktester(
        risk_config=risk_config,
        initial_balance_usd=initial_balance_usd,
        requested_leverage=leverage,
        train_ratio=train_ratio,
        strategy_profile=strategy,  # type: ignore[arg-type]
        enable_trailing_stop=trailing_stop,
    )
    report = backtester.run(dataset, symbols=symbols)

    if as_json:
        payload = {
            "paper_trading_only": PAPER_TRADING_ONLY,
            "mode": "walk_forward_backtest",
            "timeframes": list(resolved_timeframes),
            "report": report.model_dump(mode="json"),
        }
        sys.stdout.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
        return 0

    render_backtest_report(out_console, report)
    return 0


def run_graduation_check(
    *,
    symbols: Sequence[str],
    days: int,
    train_ratio: float,
    leverage: float,
    initial_balance_usd: float,
    db_path: str,
    strategy_profile: StrategyProfileLiteral = "regime_filtered",
    trailing_stop: Optional[bool] = None,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_TIMEFRAMES,
    as_json: bool = False,
    console: Optional[Console] = None,
) -> int:
    """Evaluate Fase 4 Graduation Gate against live historical walk-forward backtest + paper stats."""
    out_console = console if console is not None else _build_console()
    risk_config = RiskConfig.from_env()
    resolved_timeframes = parse_timeframes(
        timeframes if isinstance(timeframes, str) else ",".join(str(tf) for tf in timeframes)
    )
    dataset = fetch_backtest_dataset(
        symbols=symbols,
        days=days,
        timeframes=resolved_timeframes,
    )
    bt = WalkForwardBacktester(
        risk_config=risk_config,
        initial_balance_usd=initial_balance_usd,
        requested_leverage=leverage,
        train_ratio=train_ratio,
        strategy_profile=strategy_profile,
        enable_trailing_stop=trailing_stop,
    )
    report = bt.run(dataset, symbols=symbols)
    with PaperTrader(db_path=db_path, initial_balance_usd=initial_balance_usd) as trader:
        stats = trader.get_stats()

    gate_report = evaluate_graduation_gate(report, stats)

    if as_json:
        payload = {
            "paper_copilot_only": PAPER_COPILOT_ONLY,
            "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
            "graduation_gate": gate_report.model_dump(mode="json"),
            "backtest_report": report.model_dump(mode="json"),
        }
        sys.stdout.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
        return 0

    render_graduation_gate_report(out_console, gate_report, report)
    return 0


def run_copilot_cli(
    *,
    symbols: Sequence[str],
    mode: str,
    strategy_profile: StrategyProfileLiteral,
    leverage: float,
    llm_timeout: Optional[float],
    db_path: str,
    initial_balance_usd: float,
    prepare_symbol: Optional[str] = None,
    confirm_ticket_id: Optional[str] = None,
    confirm_token: Optional[str] = None,
    cancel_ticket_id: Optional[str] = None,
    list_tickets: bool = False,
    as_json: bool = False,
    console: Optional[Console] = None,
) -> int:
    """Execute 1-click Copilot ticket CLI action (strictly paper-only)."""
    assert PAPER_COPILOT_ONLY is True and LIVE_EXECUTION_HARD_DISABLED is True
    out_console = console if console is not None else _build_console()
    risk_config = RiskConfig.from_env()
    risk_gate = RiskGate(config=risk_config)
    desk = AITradingDesk(
        mode=mode,
        risk_config=risk_config,
        http_timeout_seconds=llm_timeout,
        strategy_profile=strategy_profile,
    )

    with PaperTrader(
        db_path=db_path,
        initial_balance_usd=initial_balance_usd,
        maintenance_margin_rate=risk_config.maintenance_margin_rate,
    ) as trader:
        copilot = CopilotManager(paper_trader=trader, risk_gate=risk_gate, desk=desk)

        if list_tickets:
            tickets = copilot.list_tickets(limit=20)
            if as_json:
                sys.stdout.write(
                    json.dumps(
                        {
                            "paper_copilot_only": PAPER_COPILOT_ONLY,
                            "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
                            "tickets": [t.model_dump(mode="json") for t in tickets],
                        },
                        indent=2,
                        allow_nan=False,
                    )
                    + "\n"
                )
            else:
                render_copilot_ticket_list(out_console, tickets)
            return 0

        if prepare_symbol:
            target = prepare_symbol.strip().upper()
            fetch_syms = list(dict.fromkeys([*symbols, target]))
            snapshot = collect_market_whale_snapshot(symbols=fetch_syms)
            ticket = copilot.prepare_ticket(snapshot, target, requested_leverage=leverage)
            if as_json:
                sys.stdout.write(
                    json.dumps(
                        {
                            "paper_copilot_only": PAPER_COPILOT_ONLY,
                            "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
                            "ticket": ticket.model_dump(mode="json"),
                        },
                        indent=2,
                        allow_nan=False,
                    )
                    + "\n"
                )
            else:
                render_copilot_ticket(out_console, ticket)
            return 0

        if cancel_ticket_id:
            ticket = copilot.cancel_ticket(cancel_ticket_id.strip())
            if as_json:
                sys.stdout.write(
                    json.dumps({"ticket": ticket.model_dump(mode="json")}, indent=2, allow_nan=False) + "\n"
                )
            else:
                render_copilot_ticket(out_console, ticket, title="COPILOT TICKET CANCELLED")
            return 0

        if confirm_ticket_id:
            if not confirm_token:
                raise ValueError("--confirm-token is required when using --copilot-confirm.")
            tid = confirm_ticket_id.strip()
            row = copilot._get_ticket_row(tid)
            existing = copilot._row_to_ticket(row)
            snapshot = collect_market_whale_snapshot(symbols=[existing.symbol], include_etherscan=False)
            live_mark = snapshot.markets[existing.symbol].mark_price
            updated_ticket, position = copilot.confirm_ticket(
                ticket_id=tid,
                confirm_token=confirm_token,
                current_mark_price=live_mark,
                execution_target="paper",
            )
            if as_json:
                sys.stdout.write(
                    json.dumps(
                        {
                            "paper_copilot_only": PAPER_COPILOT_ONLY,
                            "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
                            "ticket": updated_ticket.model_dump(mode="json"),
                            "paper_position": position.model_dump(mode="json") if position else None,
                        },
                        indent=2,
                        allow_nan=False,
                    )
                    + "\n"
                )
            else:
                render_copilot_ticket(out_console, updated_ticket, title="COPILOT TICKET CONFIRMED (PAPER)")
            return 0

    return 0


# ---------------------------------------------------------------------------
# Cycle Execution & CLI Entrypoint
# ---------------------------------------------------------------------------


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m custom.cli",
        description=(
            "Asteria — Bloomberg-style Crypto Perpetuals "
            "CLI Dashboard, Live WebSocket Stream, & Walk-Forward Backtester (PAPER ONLY)."
        ),
    )
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
        help="Comma-separated perpetual symbols (default: BTC,ETH,SOL).",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "deterministic", "gemini", "openai", "deepseek", "ollama"],
        default="auto",
        help="AI Trading Desk mode (default: auto; falls back cleanly to deterministic if no API key).",
    )
    parser.add_argument(
        "--llm-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help=(
            "Override per-request LLM HTTP timeout in seconds (must be > 0). "
            "Defaults to LLM_TIMEOUT_SECONDS env, or 180s for ollama / 30s for cloud providers."
        ),
    )
    parser.add_argument(
        "--leverage",
        type=float,
        default=3.0,
        help="Requested isolated leverage passed to AI Desk & RiskGate (default: 3.0).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Render a single snapshot and exit (default behavior).",
    )
    parser.add_argument(
        "--watch",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Optional live refresh interval in seconds (Ctrl+C to stop).",
    )
    parser.add_argument(
        "--ws",
        action="store_true",
        help=(
            "Enable real-time Hyperliquid WebSocket feed (allMids + l2Book) for intra-interval "
            "(low, high) wick-aware MTM. Use with --watch SECONDS or standalone (5s default)."
        ),
    )
    parser.add_argument(
        "--ws-seconds",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Capture real-time Hyperliquid WebSocket ticks for N seconds before rendering (implies --ws).",
    )
    parser.add_argument(
        "--backtest",
        action="store_true",
        help="Run zero-lookahead walk-forward backtest on real Hyperliquid historical candles & funding.",
    )
    parser.add_argument(
        "--strategy",
        choices=["regime_filtered", "baseline_legacy", "compare"],
        default="regime_filtered",
        help=(
            "Strategy profile (default: regime_filtered). Use 'compare' with --backtest to run "
            "baseline_legacy vs regime_filtered side-by-side."
        ),
    )
    parser.add_argument(
        "--trailing-stop",
        dest="trailing_stop",
        action="store_true",
        default=None,
        help="Force-enable breakeven/trailing stop ratcheting in MTM & backtest.",
    )
    parser.add_argument(
        "--no-trailing-stop",
        dest="trailing_stop",
        action="store_false",
        help="Force-disable breakeven/trailing stop ratcheting in MTM & backtest.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Historical lookback days for --backtest / --graduation-check (default: 14 for backtest, 45 for graduation).",
    )
    parser.add_argument(
        "--train-ratio",
        type=float,
        default=0.6,
        help="In-sample train split ratio for --backtest in [0.1, 0.9] (default: 0.6).",
    )
    parser.add_argument(
        "--timeframes",
        type=str,
        default=",".join(DEFAULT_TIMEFRAMES),
        help=(
            "Comma-separated candle timeframes for --backtest / --graduation-check "
            f"(default: {','.join(DEFAULT_TIMEFRAMES)}; valid: {','.join(TIMEFRAME_INTERVAL_MS)}; must include 1h)."
        ),
    )
    parser.add_argument(
        "--graduation-check",
        action="store_true",
        help="Run Fase 4 Graduation Gate readiness evaluation on historical walk-forward OOS performance.",
    )
    parser.add_argument(
        "--copilot-prepare",
        type=str,
        default=None,
        metavar="SYMBOL",
        help="Prepare a 1-click paper Copilot ticket in SQLite without opening the position yet.",
    )
    parser.add_argument(
        "--copilot-confirm",
        type=str,
        default=None,
        metavar="TICKET_ID",
        help="Confirm a pending paper Copilot ticket (requires --confirm-token).",
    )
    parser.add_argument(
        "--confirm-token",
        type=str,
        default=None,
        metavar="TOKEN",
        help="Confirmation token printed by --copilot-prepare.",
    )
    parser.add_argument(
        "--copilot-cancel",
        type=str,
        default=None,
        metavar="TICKET_ID",
        help="Cancel a pending paper Copilot ticket.",
    )
    parser.add_argument(
        "--copilot-list",
        action="store_true",
        help="List recent 1-click Copilot tickets stored in SQLite.",
    )
    parser.add_argument(
        "--paper-execute",
        type=str,
        default=None,
        metavar="SYMBOL",
        help="Evaluate SYMBOL via AI Desk + RiskGate and open a PAPER trade ONLY if approved.",
    )
    parser.add_argument(
        "--paper-close",
        type=str,
        default=None,
        metavar="POSITION_ID",
        help="Close an open paper position at its current live Hyperliquid mark price.",
    )
    parser.add_argument(
        "--db",
        type=str,
        default=None,
        metavar="PATH",
        help="Override SQLite paper trading DB path (default: PAPER_DB_PATH env or custom/paper_trading.db).",
    )
    parser.add_argument(
        "--snapshot-db",
        type=str,
        default="custom/snapshots.db",
        metavar="PATH",
        help="SQLite snapshot store path for --watch --ws recording (default: custom/snapshots.db).",
    )
    parser.add_argument(
        "--no-record-snapshots",
        action="store_true",
        default=False,
        help="Disable automatic snapshot recording to --snapshot-db during --watch --ws.",
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        metavar="N",
        help="Exit watch mode after N cycles (smoke-run safety bound).",
    )
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Exit watch mode after N seconds (smoke-run safety bound).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Dump MarketWhaleSnapshot + debate/risk/paper (or --backtest) JSON to stdout (strict JSON, no ANSI).",
    )
    return parser


def _resolve_db_path(cli_db: Optional[str]) -> str:
    if cli_db:
        return cli_db
    env_path = os.getenv("PAPER_DB_PATH", "").strip()
    return env_path or "custom/paper_trading.db"


def _resolve_initial_balance() -> float:
    raw = os.getenv("PAPER_INITIAL_BALANCE_USD", "").strip()
    if not raw:
        return 10_000.0
    try:
        val = float(raw)
    except ValueError as exc:
        raise ValueError(
            f"Invalid PAPER_INITIAL_BALANCE_USD={raw!r}: must be a finite positive number."
        ) from exc
    if not (val > 0.0) or val == float("inf"):
        raise ValueError(f"Invalid PAPER_INITIAL_BALANCE_USD={raw!r}: must be a finite positive number.")
    return val


def run_once(
    *,
    symbols: Sequence[str],
    mode: str,
    leverage: float,
    db_path: str,
    initial_balance_usd: float,
    llm_timeout: Optional[float] = None,
    paper_execute: Optional[str] = None,
    paper_close: Optional[str] = None,
    as_json: bool = False,
    console: Optional[Console] = None,
    ws_windows: Optional[dict[str, TickPriceWindow]] = None,
    previous_whales: Optional[Sequence[WhaleWalletSnapshot]] = None,
    whales_out: Optional[list[WhaleWalletSnapshot]] = None,
    snapshot_out: Optional[list[MarketWhaleSnapshot]] = None,
    strategy_profile: StrategyProfileLiteral = "regime_filtered",
    trailing_stop: Optional[bool] = None,
) -> int:
    """Execute one complete data -> wick-aware MTM -> funding -> AI Desk -> RiskGate -> render cycle."""
    assert PAPER_TRADING_ONLY is True, "Safety invariant: PAPER_TRADING_ONLY must be True."
    out_console = console if console is not None else _build_console()

    display_symbols = [s.strip().upper() for s in symbols if s.strip()]
    if paper_execute:
        exec_sym = paper_execute.strip().upper()
        if exec_sym and exec_sym not in display_symbols:
            display_symbols.append(exec_sym)
    if not display_symbols:
        display_symbols = list(DEFAULT_SYMBOLS)

    risk_config = RiskConfig.from_env()
    risk_gate = RiskGate(config=risk_config)
    desk = AITradingDesk(
        mode=mode,
        risk_config=risk_config,
        http_timeout_seconds=llm_timeout,
        strategy_profile=strategy_profile,
    )
    use_trailing = (strategy_profile == "regime_filtered") if trailing_stop is None else bool(trailing_stop)

    with PaperTrader(
        db_path=db_path,
        initial_balance_usd=initial_balance_usd,
        maintenance_margin_rate=risk_config.maintenance_margin_rate,
    ) as trader:
        # Ensure live marks are fetched for both requested symbols AND any currently open positions
        existing_open = trader.get_open_positions()
        fetch_symbols = list(display_symbols)
        for pos in existing_open:
            if pos.symbol.upper() not in fetch_symbols:
                fetch_symbols.append(pos.symbol.upper())

        collect_kwargs: dict[str, Any] = {"symbols": fetch_symbols, "include_etherscan": True}
        if previous_whales is not None:
            collect_kwargs["previous_whales"] = previous_whales
        snapshot = collect_market_whale_snapshot(**collect_kwargs)
        if snapshot_out is not None:
            snapshot_out.clear()
            snapshot_out.append(snapshot)
        if whales_out is not None:
            whales_out.clear()
            whales_out.extend(snapshot.whales)

        mark_prices = {sym: mkt.mark_price for sym, mkt in snapshot.markets.items()}
        price_ranges: Optional[dict[str, tuple[float, float]]] = None
        if ws_windows:
            price_ranges = {}
            for sym, win in ws_windows.items():
                s_up = sym.upper()
                low_px = min(win.window_low, mark_prices.get(s_up, win.window_low))
                high_px = max(win.window_high, mark_prices.get(s_up, win.window_high))
                price_ranges[s_up] = (low_px, high_px)
                mark_prices[s_up] = win.last_price

        # 1. Wick-aware mark-to-market & auto-close checks (LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT)
        auto_closed = trader.update_mark_to_market(
            mark_prices,
            price_ranges=price_ranges,
            enable_trailing_stop=use_trailing,
        )

        # 1b. Hourly perpetual funding settlement (idempotent per UTC hour boundary)
        funding_rates = {sym: mkt.funding_rate_hourly for sym, mkt in snapshot.markets.items()}
        funding_payments = trader.apply_funding_rates(funding_rates, mark_prices)

        paper_action_result: Optional[dict[str, Any]] = None
        paper_action_banner: Optional[str] = None
        action_exit_code = 0

        # 2. Optional manual paper close
        if paper_close:
            target_id = paper_close.strip()
            open_by_id = {p.position_id: p for p in trader.get_open_positions()}
            pos_to_close = open_by_id.get(target_id)
            if pos_to_close is None:
                msg = f"Open paper position '{target_id}' not found."
                paper_action_result = {"action": "paper_close", "success": False, "error": msg}
                paper_action_banner = (
                    f"[bold white on red] PAPER CLOSE FAILED [/bold white on red] [red]{msg}[/red]"
                )
                action_exit_code = 1
            elif pos_to_close.symbol.upper() not in mark_prices:
                msg = f"Live mark price unavailable for {pos_to_close.symbol}; cannot close '{target_id}'."
                paper_action_result = {"action": "paper_close", "success": False, "error": msg}
                paper_action_banner = (
                    f"[bold white on red] PAPER CLOSE FAILED [/bold white on red] [red]{msg}[/red]"
                )
                action_exit_code = 1
            else:
                live_px = mark_prices[pos_to_close.symbol.upper()]
                closed = trader.close_position(target_id, live_px, reason="MANUAL")
                paper_action_result = {
                    "action": "paper_close",
                    "success": True,
                    "closed_trade": closed.model_dump(mode="json"),
                }
                paper_action_banner = (
                    f"[bold black on green] PAPER POSITION CLOSED [/bold black on green]  "
                    f"{closed.symbol} {closed.side} ({closed.position_id}) at fill {_fmt_price(closed.exit_fill_price)} "
                    f"| Fees ${closed.total_fee_usd:,.2f} | Funding {_fmt_signed_usd(closed.total_funding_usd)} "
                    f"| Net PnL {_fmt_signed_usd(closed.realized_pnl_usd)}"
                )

        # 3. AI Trading Desk + Hardcoded Risk Gate evaluation for all display symbols
        account_state = trader.get_account_state(mark_prices=mark_prices)
        recent_closed_for_gate = trader.get_closed_trades(limit=25)
        debates: dict[str, DebateResult] = {}
        decisions: dict[str, RiskDecision] = {}

        for sym in display_symbols:
            if sym not in snapshot.markets:
                continue
            debate = desk.analyze_symbol(snapshot, sym, requested_leverage=leverage)
            debates[sym] = debate
            mkt = snapshot.markets[sym]
            decision = risk_gate.evaluate(
                proposal=debate.proposal,
                equity_usd=account_state.equity_usd,
                daily_start_equity_usd=account_state.daily_start_equity_usd,
                open_positions=account_state.open_positions,
                current_funding_hourly=mkt.funding_rate_hourly,
                recent_closed_trades=recent_closed_for_gate,
            )
            decisions[sym] = decision

        # 4. Optional paper trade execution (ONLY if RiskGate approved)
        if paper_execute:
            exec_sym = paper_execute.strip().upper()
            exec_debate = debates.get(exec_sym)
            exec_decision = decisions.get(exec_sym)
            if exec_debate is None or exec_decision is None:
                msg = f"Symbol '{exec_sym}' unavailable in live snapshot."
                paper_action_result = {
                    "action": "paper_execute",
                    "symbol": exec_sym,
                    "executed": False,
                    "error": msg,
                }
                paper_action_banner = (
                    f"[bold white on red] PAPER EXECUTE FAILED [/bold white on red] [red]{msg}[/red]"
                )
                action_exit_code = 1
            elif not exec_decision.approved:
                reasons = "; ".join(exec_decision.rejection_reasons)
                paper_action_result = {
                    "action": "paper_execute",
                    "symbol": exec_sym,
                    "executed": False,
                    "vetoed_by_skeptic": exec_debate.vetoed_by_skeptic,
                    "kill_switch_triggered": exec_decision.kill_switch_triggered,
                    "rejection_reasons": list(exec_decision.rejection_reasons),
                }
                paper_action_banner = (
                    f"[bold white on red] PAPER EXECUTE BLOCKED BY RISK GATE ({exec_sym}) [/bold white on red]  "
                    f"[red]{reasons}[/red]"
                )
            else:
                try:
                    opened = trader.open_position(exec_decision, thesis=exec_debate.proposal.thesis)
                    paper_action_result = {
                        "action": "paper_execute",
                        "symbol": exec_sym,
                        "executed": True,
                        "position": opened.model_dump(mode="json"),
                    }
                    paper_action_banner = (
                        f"[bold black on green] PAPER TRADE OPENED (SIMULATED) [/bold black on green]  "
                        f"{opened.position_id} | {opened.symbol} {opened.side} "
                        f"{opened.size_coins:.5f} @ fill {_fmt_price(opened.entry_fill_price)} "
                        f"| SL {_fmt_price(opened.stop_loss)} | TP {_fmt_price(opened.take_profit)} "
                        f"| Margin ${opened.margin_locked_usd:,.2f} | Fee ${opened.entry_fee_usd:,.2f}"
                    )
                except ValueError as exc:
                    paper_action_result = {
                        "action": "paper_execute",
                        "symbol": exec_sym,
                        "executed": False,
                        "error": str(exc),
                    }
                    paper_action_banner = (
                        f"[bold white on red] PAPER EXECUTE REFUSED ({exec_sym}) [/bold white on red]  "
                        f"[red]{exc}[/red]"
                    )
                    action_exit_code = 1

        # Refresh final account state & stats after any paper action
        account_state = trader.get_account_state(mark_prices=mark_prices)
        stats = trader.get_stats(mark_prices=mark_prices)
        closed_trades = trader.get_closed_trades(limit=20)

    if as_json:
        payload = {
            "paper_trading_only": PAPER_TRADING_ONLY,
            "rendered_at_utc": datetime.now(timezone.utc).isoformat(),
            "snapshot": snapshot.to_json_dict(),
            "debates": {sym: d.model_dump(mode="json") for sym, d in debates.items()},
            "risk_decisions": {sym: r.model_dump(mode="json") for sym, r in decisions.items()},
            "account_state": account_state.model_dump(mode="json"),
            "account_stats": stats.model_dump(mode="json"),
            "auto_closed_trades": [t.model_dump(mode="json") for t in auto_closed],
            "funding_payments": [f.model_dump(mode="json") for f in funding_payments],
            "ws_windows": (
                {sym: w.model_dump(mode="json") for sym, w in ws_windows.items()} if ws_windows else {}
            ),
            "recent_closed_trades": [t.model_dump(mode="json") for t in closed_trades],
            "paper_action": paper_action_result,
        }
        sys.stdout.write(json.dumps(payload, indent=2, allow_nan=False) + "\n")
        return action_exit_code

    render_dashboard(
        out_console,
        snapshot=snapshot,
        display_symbols=display_symbols,
        debates=debates,
        decisions=decisions,
        risk_config=risk_config,
        account_state=account_state,
        stats=stats,
        closed_trades=closed_trades,
        auto_closed=auto_closed,
        paper_action_banner=paper_action_banner,
        funding_payments=funding_payments,
        ws_windows=ws_windows,
        strategy_profile=strategy_profile,
    )
    return action_exit_code


def main(argv: Optional[Sequence[str]] = None) -> int:
    load_dotenv(override=False)
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    symbols = _dedupe_symbols(args.symbols)
    if not symbols:
        sys.stderr.write("Error: --symbols must contain at least one symbol (e.g. BTC,ETH,SOL).\n")
        return 2

    if args.watch is not None and args.watch < 1.0:
        sys.stderr.write("Error: --watch interval must be >= 1 second.\n")
        return 2

    if args.llm_timeout is not None and (not math.isfinite(args.llm_timeout) or args.llm_timeout <= 0.0):
        sys.stderr.write("Error: --llm-timeout must be a finite number > 0.\n")
        return 2

    if args.ws_seconds is not None and (not math.isfinite(args.ws_seconds) or args.ws_seconds <= 0.0):
        sys.stderr.write("Error: --ws-seconds must be a finite number > 0.\n")
        return 2

    if args.max_cycles is not None and (not isinstance(args.max_cycles, int) or args.max_cycles < 1):
        sys.stderr.write("Error: --max-cycles must be an integer >= 1.\n")
        return 2

    if args.max_seconds is not None and (not math.isfinite(args.max_seconds) or args.max_seconds <= 0.0):
        sys.stderr.write("Error: --max-seconds must be a finite number > 0.\n")
        return 2

    resolved_days = args.days if args.days is not None else (45 if args.graduation_check else 14)
    if resolved_days < 1:
        sys.stderr.write("Error: --days must be >= 1.\n")
        return 2

    if not math.isfinite(args.train_ratio) or not (0.1 <= args.train_ratio <= 0.9):
        sys.stderr.write("Error: --train-ratio must be in [0.1, 0.9].\n")
        return 2

    try:
        timeframes = parse_timeframes(args.timeframes)
    except ValueError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    if args.strategy == "compare" and not args.backtest:
        sys.stderr.write("Error: --strategy compare is only valid together with --backtest.\n")
        return 2

    db_path = _resolve_db_path(args.db)
    initial_balance = _resolve_initial_balance()
    console = _build_console()

    try:
        if args.graduation_check:
            grad_profile: StrategyProfileLiteral = (
                "regime_filtered" if args.strategy == "compare" else args.strategy
            )
            return run_graduation_check(
                symbols=symbols,
                days=resolved_days,
                train_ratio=args.train_ratio,
                leverage=args.leverage,
                initial_balance_usd=initial_balance,
                db_path=db_path,
                strategy_profile=grad_profile,
                trailing_stop=args.trailing_stop,
                timeframes=timeframes,
                as_json=args.as_json,
                console=console,
            )

        if args.backtest:
            return run_backtest(
                symbols=symbols,
                days=resolved_days,
                train_ratio=args.train_ratio,
                leverage=args.leverage,
                initial_balance_usd=initial_balance,
                strategy=args.strategy,
                trailing_stop=args.trailing_stop,
                timeframes=timeframes,
                as_json=args.as_json,
                console=console,
            )

        if any((args.copilot_prepare, args.copilot_confirm, args.copilot_cancel, args.copilot_list)):
            return run_copilot_cli(
                symbols=symbols,
                mode=args.mode,
                strategy_profile=args.strategy,
                leverage=args.leverage,
                llm_timeout=args.llm_timeout,
                db_path=db_path,
                initial_balance_usd=initial_balance,
                prepare_symbol=args.copilot_prepare,
                confirm_ticket_id=args.copilot_confirm,
                confirm_token=args.confirm_token,
                cancel_ticket_id=args.copilot_cancel,
                list_tickets=bool(args.copilot_list),
                as_json=args.as_json,
                console=console,
            )

        use_ws = bool(args.ws or args.ws_seconds is not None)

        if args.watch is None or args.once:
            ws_windows: Optional[dict[str, TickPriceWindow]] = None
            if use_ws:
                capture_secs = args.ws_seconds if args.ws_seconds is not None else 5.0
                ws_windows = collect_ws_ticks(symbols, duration_seconds=capture_secs)
            return run_once(
                symbols=symbols,
                mode=args.mode,
                leverage=args.leverage,
                db_path=db_path,
                initial_balance_usd=initial_balance,
                llm_timeout=args.llm_timeout,
                paper_execute=args.paper_execute,
                paper_close=args.paper_close,
                as_json=args.as_json,
                console=console,
                ws_windows=ws_windows,
                strategy_profile=args.strategy,
                trailing_stop=args.trailing_stop,
            )

        # Watch mode: execute one-off paper action only on the first tick, track whale deltas across ticks
        # and (optionally) record every cycle to the persistent snapshot store.
        first_tick = True
        prev_whales: Optional[list[WhaleWalletSnapshot]] = None
        curr_whales_buf: list[WhaleWalletSnapshot] = []
        snap_buf: list[MarketWhaleSnapshot] = []
        record_snapshots = not args.no_record_snapshots
        store: Optional[SnapshotStore] = None
        if record_snapshots:
            store = SnapshotStore(args.snapshot_db)
        ws_feed: Optional[HyperliquidWebSocketFeed] = (
            HyperliquidWebSocketFeed(symbols).start() if use_ws else None
        )
        start_mono = time.monotonic()
        cycle_count = 0

        def _term_handler(signum: int, frame: Any) -> None:
            # Terjemah SIGTERM/SIGINT menjadi KeyboardInterrupt sehingga loop watch
            # dapat ditutup bersih (finally menutup store & WS feed) dan mengembalikan 0.
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, _term_handler)
        signal.signal(signal.SIGINT, _term_handler)

        try:
            if ws_feed is not None:
                # Brief warmup so initial WebSocket allMids frames arrive before tick 1
                time.sleep(min(2.0, args.watch))
            while True:
                # Honour hard time budget before doing any work in this cycle.
                if args.max_seconds is not None and (time.monotonic() - start_mono) >= args.max_seconds:
                    break
                if not args.as_json:
                    console.clear()
                ws_tick_windows = ws_feed.snapshot_and_reset_windows() if ws_feed is not None else None
                run_once(
                    symbols=symbols,
                    mode=args.mode,
                    leverage=args.leverage,
                    db_path=db_path,
                    initial_balance_usd=initial_balance,
                    llm_timeout=args.llm_timeout,
                    paper_execute=args.paper_execute if first_tick else None,
                    paper_close=args.paper_close if first_tick else None,
                    as_json=args.as_json,
                    console=console,
                    ws_windows=ws_tick_windows,
                    previous_whales=prev_whales,
                    whales_out=curr_whales_buf,
                    snapshot_out=snap_buf,
                    strategy_profile=args.strategy,
                    trailing_stop=args.trailing_stop,
                )
                prev_whales = list(curr_whales_buf)
                first_tick = False

                # Record this cycle's market + whale + L2 snapshot (zero fake data).
                if store is not None and snap_buf:
                    ws_orderbooks: list[L2BookSnapshotRecord] = []
                    if ws_feed is not None:
                        ws_orderbooks = ws_feed.drain_orderbook_snapshots()
                    store.record_cycle(
                        snap_buf[0],
                        ws_orderbooks=ws_orderbooks,
                        ws_windows=list(ws_tick_windows.values()) if ws_tick_windows else None,
                    )
                cycle_count += 1
                if args.max_cycles is not None and cycle_count >= args.max_cycles:
                    break
                if not args.as_json:
                    ws_tag = " + LIVE WS" if ws_feed is not None else ""
                    console.print(
                        f"[dim]Watching every {args.watch:.0f}s (PAPER ONLY{ws_tag}). "
                        f"Cycle {cycle_count}"
                        + (f" / {args.max_cycles}" if args.max_cycles else "")
                        + ". Press Ctrl+C to stop.[/dim]"
                    )
                time.sleep(args.watch)
        finally:
            if store is not None:
                store.close()
            if ws_feed is not None:
                ws_feed.stop()
    except KeyboardInterrupt:
        if not args.as_json:
            console.print("\n[yellow]Stopped by user.[/yellow]")
        return 0
    except (
        HyperliquidAPIError,
        HyperliquidWebSocketError,
        LLMProviderError,
        ValueError,
        KeyError,
        PermissionError,
    ) as exc:
        if args.as_json:
            sys.stdout.write(json.dumps({"error": str(exc)}, allow_nan=False) + "\n")
        else:
            console.print(Panel(f"[bold red]{exc}[/bold red]", title="Error", border_style="red"))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
