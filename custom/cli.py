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
from rich import box
from rich.console import Console, Group
from rich.markup import escape as rich_escape
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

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
    PerpMarketData,
    TickPriceWindow,
    TimeframeIndicators,
    WhaleWalletSnapshot,
)
from custom.data.snapshot_store import SnapshotStore
from custom.data.ws_feed import (
    HyperliquidWebSocketError,
    HyperliquidWebSocketFeed,
    collect_ws_ticks,
)
from custom.engine.ai_desk import AITradingDesk, LLMProviderError
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import (
    LIVE_EXECUTION_HARD_DISABLED,
    PAPER_COPILOT_ONLY,
    CopilotManager,
    evaluate_graduation_gate,
)
from custom.engine.models import (
    AccountState,
    AccountStats,
    BacktestReport,
    BacktestSplitMetrics,
    ClosedTrade,
    CopilotTicket,
    DebateResult,
    FundingPayment,
    GraduationGateReport,
    RiskConfig,
    RiskDecision,
    StrategyProfileLiteral,
)
from custom.engine.paper_trader import PAPER_TRADING_ONLY, PaperTrader
from custom.engine.risk_gate import RiskGate

WIDE_LAYOUT_MIN_WIDTH = 115


# ---------------------------------------------------------------------------
# Console & Formatting Helpers
# ---------------------------------------------------------------------------


def _build_console() -> Console:
    """Create a Rich Console honoring explicit COLUMNS env var even on non-TTY or dumb terminals."""
    raw_cols = os.getenv("COLUMNS", "").strip()
    if raw_cols.isdigit():
        cols = int(raw_cols)
        if cols >= 40:
            raw_lines = os.getenv("LINES", "").strip()
            lines = int(raw_lines) if raw_lines.isdigit() and int(raw_lines) >= 10 else 40
            # Passing both width & height ensures Rich honors explicit COLUMNS even when TERM=dumb.
            return Console(width=cols, height=lines)
    return Console()


def _fmt_price(value: Optional[float]) -> str:
    if value is None:
        return "N/A"
    abs_v = abs(value)
    if abs_v >= 100.0:
        return f"${value:,.2f}"
    if abs_v >= 1.0:
        return f"${value:,.3f}"
    return f"${value:,.5f}"


def _fmt_compact_usd(value: float, *, signed: bool = False) -> str:
    abs_v = abs(value)
    sign = "+" if (signed and value > 0) else ("-" if value < 0 else "")
    if abs_v >= 1_000_000_000.0:
        return f"{sign}${abs_v / 1_000_000_000.0:.2f}B"
    if abs_v >= 1_000_000.0:
        return f"{sign}${abs_v / 1_000_000.0:.2f}M"
    if abs_v >= 1_000.0:
        return f"{sign}${abs_v / 1_000.0:.1f}K"
    return f"{sign}${abs_v:,.2f}"


def _fmt_signed_usd(value: float, *, compact: bool = False) -> str:
    color = "green" if value > 0 else ("red" if value < 0 else "dim")
    if compact:
        text = _fmt_compact_usd(value, signed=True)
    else:
        sign = "+" if value > 0 else ("-" if value < 0 else "")
        text = f"{sign}${abs(value):,.2f}"
    return f"[{color}]{text}[/{color}]"


def _fmt_signed_pct(value: Optional[float], decimals: int = 2) -> str:
    if value is None:
        return "[dim]N/A[/dim]"
    color = "green" if value > 0 else ("red" if value < 0 else "dim")
    return f"[{color}]{value:+.{decimals}f}%[/{color}]"


def _fmt_trend_tag(bias: Optional[str]) -> str:
    if bias == "bullish":
        return "[bold green]BULL[/bold green]"
    if bias == "bearish":
        return "[bold red]BEAR[/bold red]"
    if bias == "neutral":
        return "[yellow]NEUT[/yellow]"
    return "[dim]N/A[/dim]"


def _fmt_regime_tag(tf: Optional[TimeframeIndicators], *, compact: bool = False) -> str:
    if tf is None:
        return "[dim]UK[/dim]" if compact else "[dim]N/A[/dim]"
    regime = getattr(tf, "regime", "unknown")
    adx = getattr(tf, "adx_14", None)
    er = getattr(tf, "efficiency_ratio_20", None)

    if compact:
        if regime == "trending":
            return "[bold green]TR[/bold green]"
        if regime == "ranging":
            return "[yellow]RG[/yellow]"
        if regime == "volatile_chop":
            return "[magenta]CH[/magenta]"
        return "[dim]UK[/dim]"

    if regime == "trending":
        badge = "[bold green]TREND[/bold green]"
    elif regime == "ranging":
        badge = "[yellow]RANGE[/yellow]"
    elif regime == "volatile_chop":
        badge = "[magenta]CHOP[/magenta]"
    else:
        badge = "[dim]UNK[/dim]"

    if adx is not None and er is not None:
        return f"{badge} [dim]({adx:.0f}/{er:.2f})[/dim]"
    return badge


def _fmt_funding(hourly: float, ann_pct: float, *, compact: bool = False) -> str:
    hr_pct = hourly * 100.0
    if abs(hourly) >= 0.0005:
        style = "bold red"
    elif hourly > 0.0001:
        style = "yellow"
    elif hourly < -0.0001:
        style = "cyan"
    else:
        style = "white"
    if compact:
        return f"[{style}]{ann_pct:+.1f}% APR[/{style}]"
    return f"[{style}]{hr_pct:+.4f}%/h ({ann_pct:+.1f}%)[/{style}]"


def _fmt_imbalance(imbalance_ratio: float, spread_bps: float, *, compact: bool = False) -> str:
    pct = imbalance_ratio * 100.0
    if imbalance_ratio >= 0.20:
        style = "green"
    elif imbalance_ratio <= -0.20:
        style = "red"
    else:
        style = "white"
    if compact:
        return f"[{style}]OB {pct:+.0f}%[/{style}] [dim]{spread_bps:.1f}b[/dim]"
    return f"[{style}]{pct:+.1f}%[/{style}] [dim]({spread_bps:.2f}bps)[/dim]"


def _shorten_label(label: str, max_len: int) -> str:
    cleaned = label.strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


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
            raise ValueError(
                "--timeframes contains an empty entry; use comma-separated values like '1h,4h'."
            )
        if tf not in TIMEFRAME_INTERVAL_MS:
            raise ValueError(
                f"Unsupported timeframe '{tf}' in --timeframes; expected one of: {valid_str}."
            )
        if tf in seen:
            raise ValueError(f"Duplicate timeframe '{tf}' in --timeframes.")
        seen.add(tf)
        parsed.append(tf)  # type: ignore[arg-type]
    if "1h" not in seen:
        raise ValueError(
            "--timeframes must include '1h' because WalkForwardBacktester evaluates 1h bars."
        )
    return tuple(parsed)


# ---------------------------------------------------------------------------
# Dashboard Section Renderers
# ---------------------------------------------------------------------------


def _build_header_panel(
    snapshot: MarketWhaleSnapshot,
    debates: dict[str, DebateResult],
    risk_config: RiskConfig,
    account_state: AccountState,
    *,
    strategy_profile: StrategyProfileLiteral = "regime_filtered",
) -> Panel:
    ts_str = snapshot.collected_at_utc.strftime("%Y-%m-%d %H:%M:%S UTC")

    sample_debate = next(iter(debates.values()), None)
    if sample_debate is None:
        mode_badge = "[bold yellow]MODE: NO SYMBOLS[/bold yellow]"
    elif sample_debate.analysis_mode == "llm":
        mode_badge = f"[bold cyan]LLM ({sample_debate.provider_used})[/bold cyan]"
    else:
        mode_badge = f"[bold magenta]DETERMINISTIC FALLBACK ({strategy_profile})[/bold magenta]"

    flow = snapshot.onchain_flows
    if flow.status == "ok":
        net_eth = flow.net_inflow_eth if flow.net_inflow_eth is not None else 0.0
        eth_badge = f"[bold green]ETHERSCAN: OK ({net_eth:+.2f} ETH)[/bold green]"
    elif flow.status == "disabled_no_api_key":
        eth_badge = "[bold yellow]ETHERSCAN: DISABLED (no ETHERSCAN_API_KEY)[/bold yellow]"
    else:
        eth_badge = "[bold red]ETHERSCAN: ERROR[/bold red]"

    kill_triggered = account_state.daily_drawdown_pct >= risk_config.max_daily_drawdown_pct
    kill_badge = (
        "[bold white on red] KILL-SWITCH ACTIVE [/bold white on red]"
        if kill_triggered
        else "[bold green]RISK GATE: ARMED[/bold green]"
    )

    line1 = (
        f"[bold bright_white]ASTERIA AI & WHALE TERMINAL[/bold bright_white]  "
        f"[dim]|[/dim]  [cyan]{ts_str}[/cyan]  "
        f"[dim]|[/dim]  [bold black on yellow] PAPER ONLY (NO LIVE EXECUTION) [/bold black on yellow]"
    )
    line2 = (
        f"Analysis: {mode_badge}  [dim]|[/dim]  "
        f"{eth_badge}  [dim]|[/dim]  "
        f"{kill_badge}  [dim]|[/dim]  "
        f"[dim]Risk Cap: {risk_config.max_risk_per_trade_pct * 100:.1f}%/trade, "
        f"MaxLev {risk_config.max_leverage:.1f}x, MinR:R {risk_config.min_rr_ratio:.1f}, "
        f"DailyDD {risk_config.max_daily_drawdown_pct * 100:.1f}%[/dim]"
    )
    return Panel(
        f"{line1}\n{line2}",
        border_style="bright_blue",
        box=box.HEAVY,
        padding=(0, 1),
    )


def _build_markets_panel(
    snapshot: MarketWhaleSnapshot,
    display_symbols: Sequence[str],
    *,
    compact: bool = False,
) -> Panel:
    if compact:
        # Responsive 80-col stacked table: guarantees full Symbol, Mark, OI, Funding, ATR, TFs with zero `$…`
        table = Table(
            box=box.SIMPLE_HEAVY,
            expand=True,
            header_style="bold cyan",
            show_edge=False,
            padding=(0, 1),
        )
        table.add_column("Sym", style="bold bright_white", no_wrap=True, min_width=3)
        table.add_column("Mark / 24h", justify="right", no_wrap=True, min_width=10)
        table.add_column("OI / Vol", justify="right", no_wrap=True, min_width=10)
        table.add_column("Fund / OB", justify="right", no_wrap=True, min_width=12)
        table.add_column("1h ATR / TFs·R", justify="right", no_wrap=True, min_width=17)

        for sym in display_symbols:
            mkt: Optional[PerpMarketData] = snapshot.markets.get(sym)
            if mkt is None:
                table.add_row(sym, "[red]UNAVAIL[/red]", "-", "-", "-")
                continue

            tf_15m = mkt.timeframes.get("15m")
            tf_1h = mkt.timeframes.get("1h")
            tf_4h = mkt.timeframes.get("4h")

            if tf_1h and tf_1h.atr_14 is not None and tf_1h.atr_pct is not None:
                atr_str = f"{_fmt_price(tf_1h.atr_14)} ({tf_1h.atr_pct:.1f}%)"
            elif tf_4h and tf_4h.atr_14 is not None and tf_4h.atr_pct is not None:
                atr_str = f"{_fmt_price(tf_4h.atr_14)} ({tf_4h.atr_pct:.1f}%)"
            else:
                atr_str = "[dim]N/A[/dim]"

            trend_str = (
                f"{_fmt_trend_tag(tf_15m.trend_bias if tf_15m else None)}/"
                f"{_fmt_trend_tag(tf_1h.trend_bias if tf_1h else None)}/"
                f"{_fmt_trend_tag(tf_4h.trend_bias if tf_4h else None)} "
                f"{_fmt_regime_tag(tf_1h, compact=True)}"
            )

            table.add_row(
                mkt.symbol,
                f"[bold]{_fmt_price(mkt.mark_price)}[/bold]\n{_fmt_signed_pct(mkt.change_24h_pct)}",
                f"OI {_fmt_compact_usd(mkt.open_interest_usd)}\n[dim]V {_fmt_compact_usd(mkt.volume_24h_usd)}[/dim]",
                f"{_fmt_funding(mkt.funding_rate_hourly, mkt.funding_rate_annualized_pct, compact=True)}\n"
                f"{_fmt_imbalance(mkt.orderbook.imbalance_ratio, mkt.orderbook.spread_bps, compact=True)}",
                f"{atr_str}\n{trend_str}",
            )
    else:
        # Full wide Bloomberg multi-column table (width >= 115)
        table = Table(
            box=box.SIMPLE_HEAVY,
            expand=True,
            header_style="bold cyan",
            show_edge=False,
            padding=(0, 1),
        )
        table.add_column("Sym", style="bold bright_white", no_wrap=True, min_width=3)
        table.add_column("Mark", justify="right", no_wrap=True, min_width=10)
        table.add_column("24h%", justify="right", no_wrap=True, min_width=7)
        table.add_column("Funding (1h/Ann)", justify="right", no_wrap=True, min_width=18)
        table.add_column("OI", justify="right", no_wrap=True, min_width=8)
        table.add_column("24h Vol", justify="right", no_wrap=True, min_width=8)
        table.add_column("OB Imb (Sprd)", justify="right", no_wrap=True, min_width=15)
        table.add_column("1h ATR", justify="right", no_wrap=True, min_width=15)
        table.add_column("15m/1h/4h · Regime", justify="center", no_wrap=True, min_width=18)

        for sym in display_symbols:
            mkt = snapshot.markets.get(sym)
            if mkt is None:
                table.add_row(sym, "[red]UNAVAILABLE[/red]", "-", "-", "-", "-", "-", "-", "-")
                continue

            tf_15m = mkt.timeframes.get("15m")
            tf_1h = mkt.timeframes.get("1h")
            tf_4h = mkt.timeframes.get("4h")

            if tf_1h and tf_1h.atr_14 is not None and tf_1h.atr_pct is not None:
                atr_str = f"{_fmt_price(tf_1h.atr_14)} ({tf_1h.atr_pct:.2f}%)"
            elif tf_4h and tf_4h.atr_14 is not None and tf_4h.atr_pct is not None:
                atr_str = f"{_fmt_price(tf_4h.atr_14)} ({tf_4h.atr_pct:.2f}% 4h)"
            else:
                atr_str = "[dim]N/A[/dim]"

            trend_str = (
                f"{_fmt_trend_tag(tf_15m.trend_bias if tf_15m else None)} / "
                f"{_fmt_trend_tag(tf_1h.trend_bias if tf_1h else None)} / "
                f"{_fmt_trend_tag(tf_4h.trend_bias if tf_4h else None)}\n"
                f"{_fmt_regime_tag(tf_1h, compact=False)}"
            )

            table.add_row(
                mkt.symbol,
                f"[bold]{_fmt_price(mkt.mark_price)}[/bold]",
                _fmt_signed_pct(mkt.change_24h_pct),
                _fmt_funding(mkt.funding_rate_hourly, mkt.funding_rate_annualized_pct),
                _fmt_compact_usd(mkt.open_interest_usd),
                _fmt_compact_usd(mkt.volume_24h_usd),
                _fmt_imbalance(mkt.orderbook.imbalance_ratio, mkt.orderbook.spread_bps),
                atr_str,
                trend_str,
            )

    return Panel(
        table,
        title="[bold bright_cyan]1. LIVE CRYPTO PERPETUALS (Hyperliquid Public /info)[/bold bright_cyan]",
        border_style="cyan",
        box=box.ROUNDED,
        padding=(0, 1),
    )


def _fmt_whale_quality_badge(summary: dict[str, Any], *, compact: bool = False) -> str:
    """Format whale conviction quality badge distinguishing in-profit vs underwater bagholders."""
    signal_quality = summary.get("signal_quality")
    bagholder_warning = bool(summary.get("bagholder_warning", False))
    healthy_net = float(summary.get("healthy_net_notional_usd", summary.get("net_notional_usd", 0.0)))
    raw_net = float(summary.get("net_notional_usd", 0.0))
    uw_long_pct = float(summary.get("underwater_long_pct", 0.0)) * 100.0
    uw_short_pct = float(summary.get("underwater_short_pct", 0.0)) * 100.0

    if signal_quality == "underwater_bagholders" or bagholder_warning:
        stuck_side = "LONG" if raw_net >= 0 else "SHORT"
        stuck_pct = uw_long_pct if raw_net >= 0 else uw_short_pct
        if compact:
            return (
                f"[bold white on red] BAGHOLDERS [/bold white on red]\n"
                f"[red]{stuck_pct:.0f}% {stuck_side} underwater[/red]"
            )
        return (
            f"[bold white on red] BAGHOLDERS ({stuck_side} {stuck_pct:.0f}% UNDERWATER) [/bold white on red]"
        )
    if signal_quality == "aligned_in_profit":
        if healthy_net > 0:
            return "[bold green]IN-PROFIT LONG[/bold green]"
        if healthy_net < 0:
            return "[bold cyan]IN-PROFIT SHORT[/bold cyan]"
        return "[green]IN-PROFIT[/green]"
    if signal_quality == "mixed":
        if healthy_net > 50_000.0:
            return "[yellow]MIXED\n(IN-PROFIT LONG)[/yellow]" if compact else "[yellow]MIXED (IN-PROFIT LONG)[/yellow]"
        if healthy_net < -50_000.0:
            return "[yellow]MIXED\n(IN-PROFIT SHORT)[/yellow]" if compact else "[yellow]MIXED (IN-PROFIT SHORT)[/yellow]"
        return "[yellow]MIXED[/yellow]"
    if signal_quality == "neutral":
        return "[dim]NEUTRAL[/dim]"

    # Fallback when older summary dict without signal_quality is passed
    if raw_net > 50_000.0:
        return "[green]NET LONG[/green]"
    if raw_net < -50_000.0:
        return "[red]NET SHORT[/red]"
    return "[yellow]BALANCED[/yellow]"


def _fmt_wallet_role_tag(wallet_type: str) -> str:
    """Format compact role badge for tracked whale/vault wallets."""
    if wallet_type == "directional_whale":
        return "[bold cyan]DIR[/bold cyan]"
    if wallet_type == "market_maker_vault":
        return "[yellow]MM[/yellow]"
    if wallet_type == "allocator_vault":
        return "[dim]ALLOC[/dim]"
    return "[dim]UNK[/dim]"


def _build_whales_panel(
    snapshot: MarketWhaleSnapshot,
    display_symbols: Sequence[str],
    *,
    compact: bool = False,
) -> Panel:
    # 1. Aggregate per-symbol Whale Summary (Raw Net vs Directional In-Profit Net, uPnL, Quality badge)
    if compact:
        agg_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold magenta",
            show_edge=False,
            padding=(0, 1),
        )
        agg_table.add_column("Sym", style="bold white", no_wrap=True, min_width=3)
        agg_table.add_column("Raw / DirPrf Net", justify="right", no_wrap=True, min_width=14)
        agg_table.add_column("Agg uPnL", justify="right", no_wrap=True, min_width=10)
        agg_table.add_column("Whale Quality", justify="left", min_width=16)

        for sym in display_symbols:
            summary = snapshot.whale_summary_for_symbol(sym)
            raw_net = float(summary["net_notional_usd"])
            dir_healthy_net = float(
                summary.get(
                    "directional_healthy_net_notional_usd",
                    summary.get("healthy_net_notional_usd", raw_net),
                )
            )
            net_upnl = float(summary.get("net_upnl_usd", 0.0))
            count = int(summary["position_count"])

            raw_color = "green" if raw_net > 0 else ("red" if raw_net < 0 else "dim")
            prf_color = "bold green" if dir_healthy_net > 0 else ("bold cyan" if dir_healthy_net < 0 else "dim")
            agg_table.add_row(
                sym,
                f"[dim]Raw[/dim] [{raw_color}]{_fmt_compact_usd(raw_net, signed=True)}[/{raw_color}]\n"
                f"[dim]Dir[/dim] [{prf_color}]{_fmt_compact_usd(dir_healthy_net, signed=True)}[/{prf_color}]",
                f"{_fmt_signed_usd(net_upnl, compact=True)}\n[dim]({count} pos)[/dim]",
                _fmt_whale_quality_badge(summary, compact=True),
            )
    else:
        agg_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold magenta",
            show_edge=False,
            padding=(0, 1),
        )
        agg_table.add_column("Sym", style="bold white", no_wrap=True, min_width=3)
        agg_table.add_column("Raw Net", justify="right", no_wrap=True, min_width=10)
        agg_table.add_column("Dir In-Profit", justify="right", no_wrap=True, min_width=12)
        agg_table.add_column("MM Net", justify="right", no_wrap=True, min_width=10)
        agg_table.add_column("Agg uPnL", justify="right", no_wrap=True, min_width=10)
        agg_table.add_column("Whale Quality / Status", justify="left", no_wrap=True, min_width=24)
        agg_table.add_column("Pos", justify="right", no_wrap=True, min_width=3)

        for sym in display_symbols:
            summary = snapshot.whale_summary_for_symbol(sym)
            raw_net = float(summary["net_notional_usd"])
            dir_healthy_net = float(
                summary.get(
                    "directional_healthy_net_notional_usd",
                    summary.get("healthy_net_notional_usd", raw_net),
                )
            )
            mm_net = float(summary.get("market_maker_net_notional_usd", 0.0))
            net_upnl = float(summary.get("net_upnl_usd", 0.0))
            count = int(summary["position_count"])

            raw_color = "green" if raw_net > 0 else ("red" if raw_net < 0 else "dim")
            prf_color = "bold green" if dir_healthy_net > 0 else ("bold cyan" if dir_healthy_net < 0 else "dim")
            mm_color = "yellow" if mm_net != 0.0 else "dim"

            agg_table.add_row(
                sym,
                f"[{raw_color}]{_fmt_compact_usd(raw_net, signed=True)}[/{raw_color}]",
                f"[{prf_color}]{_fmt_compact_usd(dir_healthy_net, signed=True)}[/{prf_color}]",
                f"[{mm_color}]{_fmt_compact_usd(mm_net, signed=True)}[/{mm_color}]",
                _fmt_signed_usd(net_upnl, compact=True),
                _fmt_whale_quality_badge(summary),
                str(count),
            )

    # 2. Individual Open Hyperliquid Whale Positions (with wallet role tags)
    symbol_set = {s.upper() for s in display_symbols}
    matched_positions: list[tuple[Any, str]] = []
    other_positions: list[tuple[Any, str]] = []
    errored_wallets: list[str] = []
    empty_wallets: list[str] = []

    for whale in snapshot.whales:
        if whale.fetch_error:
            errored_wallets.append(f"{whale.label}: {whale.fetch_error}")
            continue
        if not whale.positions:
            role_txt = _fmt_wallet_role_tag(whale.wallet_type)
            empty_wallets.append(f"{whale.label} ({role_txt})")
            continue
        for pos in whale.positions:
            if pos.symbol.upper() in symbol_set:
                matched_positions.append((pos, whale.wallet_type))
            else:
                other_positions.append((pos, whale.wallet_type))

    matched_positions.sort(key=lambda item: item[0].notional_usd, reverse=True)
    display_positions = matched_positions[:12]
    if not display_positions:
        other_positions.sort(key=lambda item: item[0].notional_usd, reverse=True)
        display_positions = other_positions[:8]

    pos_renderable: Any
    if not display_positions:
        pos_renderable = Text("  No open whale perp positions on tracked wallets.", style="dim")
    elif compact:
        # Compact 5-column layout fits comfortably inside 76 chars with full Sym, Side, Role, Notional, Entry, uPnL
        pos_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold white",
            show_edge=False,
            padding=(0, 1),
        )
        pos_table.add_column("Vault / Role", style="white", no_wrap=True, min_width=10, max_width=15)
        pos_table.add_column("Sym", style="bold", no_wrap=True, min_width=3)
        pos_table.add_column("Side", justify="center", no_wrap=True, min_width=5)
        pos_table.add_column("Notional / Entry", justify="right", no_wrap=True, min_width=12)
        pos_table.add_column("uPnL / Liq", justify="right", no_wrap=True, min_width=11)

        for pos, wtype in display_positions:
            side_fmt = "[bold green]LONG[/bold green]" if pos.side == "LONG" else "[bold red]SHORT[/bold red]"
            liq_str = _fmt_price(pos.liquidation_price) if pos.liquidation_price is not None else "None"
            pos_table.add_row(
                f"{_shorten_label(pos.label, 14)}\n[{_fmt_wallet_role_tag(wtype)}]",
                pos.symbol,
                side_fmt,
                f"{_fmt_compact_usd(pos.notional_usd)}\n[dim]@{_fmt_price(pos.entry_price)}[/dim]",
                f"{_fmt_signed_usd(pos.unrealized_pnl_usd, compact=True)}\n[dim]Liq {liq_str}[/dim]",
            )
        pos_renderable = pos_table
    else:
        pos_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold white",
            show_edge=False,
            padding=(0, 1),
        )
        pos_table.add_column("Whale / Vault", style="white", no_wrap=True, min_width=16)
        pos_table.add_column("Role", justify="center", no_wrap=True, min_width=5)
        pos_table.add_column("Sym", style="bold", no_wrap=True, min_width=3)
        pos_table.add_column("Side", justify="center", no_wrap=True, min_width=5)
        pos_table.add_column("Notional $", justify="right", no_wrap=True, min_width=10)
        pos_table.add_column("Entry", justify="right", no_wrap=True, min_width=10)
        pos_table.add_column("Liq Price", justify="right", no_wrap=True, min_width=10)
        pos_table.add_column("Unrealized PnL", justify="right", no_wrap=True, min_width=14)

        for pos, wtype in display_positions:
            side_fmt = "[bold green]LONG[/bold green]" if pos.side == "LONG" else "[bold red]SHORT[/bold red]"
            liq_fmt = _fmt_price(pos.liquidation_price) if pos.liquidation_price is not None else "[dim]None[/dim]"
            pos_table.add_row(
                _shorten_label(pos.label, 22),
                _fmt_wallet_role_tag(wtype),
                pos.symbol,
                side_fmt,
                _fmt_compact_usd(pos.notional_usd),
                _fmt_price(pos.entry_price),
                liq_fmt,
                _fmt_signed_usd(pos.unrealized_pnl_usd),
            )
        pos_renderable = pos_table

    # 3. Whale Deltas + On-chain Etherscan status (ETH + ERC-20 stablecoins, strictly honest)
    notes_lines: list[str] = []
    if snapshot.whale_deltas:
        delta_parts: list[str] = []
        for ev in snapshot.whale_deltas[:5]:
            ev_color = (
                "bold green"
                if ev.event_type in ("NEW_OPEN", "INCREASED")
                else ("bold yellow" if ev.event_type == "FLIPPED" else "red")
            )
            delta_parts.append(
                f"[{ev_color}]{ev.event_type}[/{ev_color}] {_shorten_label(ev.label, 16)} "
                f"({_fmt_wallet_role_tag(ev.wallet_type)}) {ev.symbol} {ev.side} "
                f"{_fmt_compact_usd(ev.prev_notional_usd)}->{_fmt_compact_usd(ev.curr_notional_usd)} "
                f"({_fmt_compact_usd(ev.delta_notional_usd, signed=True)})"
            )
        notes_lines.append("[bold bright_magenta]Whale Deltas:[/bold bright_magenta] " + " | ".join(delta_parts))

    flow = snapshot.onchain_flows
    if flow.status == "disabled_no_api_key":
        flow_line = (
            f"[bold yellow]Etherscan Exchange Flows:[/bold yellow] "
            f"[yellow]DISABLED (no ETHERSCAN_API_KEY)[/yellow] "
            f"[dim]— ETH & ERC-20 USDT/USDC disabled[/dim]"
        )
    elif flow.status == "error":
        flow_line = (
            f"[bold red]Etherscan Exchange Flows:[/bold red] "
            f"[red]ERROR[/red] — {flow.reason or 'unknown upstream error'}"
        )
    else:
        net_val = flow.net_inflow_eth if flow.net_inflow_eth is not None else 0.0
        net_color = "red" if net_val > 0 else ("green" if net_val < 0 else "white")
        stable_part = ""
        if flow.net_inflow_usd_stablecoins is not None:
            st_val = flow.net_inflow_usd_stablecoins
            st_color = "green" if st_val > 0 else ("red" if st_val < 0 else "white")
            stable_part = (
                f" | Stablecoins (USDT/USDC): [{st_color}]"
                f"{_fmt_compact_usd(st_val, signed=True)}[/{st_color}]"
            )
        flow_line = (
            f"[bold green]Etherscan Exchange Flows ({flow.lookback_hours}h):[/bold green] "
            f"[{net_color}]Net ETH {net_val:+.4f}[/{net_color}]{stable_part} "
            f"({flow.monitored_wallets} wallets, {len(flow.events)} tx)."
        )
    notes_lines.append(flow_line)

    if empty_wallets:
        notes_lines.append(
            f"[dim]Wallets reporting 0 direct open perp positions: {', '.join(empty_wallets)}[/dim]"
        )
    if errored_wallets:
        notes_lines.append(f"[red]Whale fetch errors: {'; '.join(errored_wallets)}[/red]")

    return Panel(
        Group(agg_table, pos_renderable, Text.from_markup("\n".join(notes_lines))),
        title="[bold bright_magenta]2. WHALE RADAR & ON-CHAIN EXCHANGE FLOWS[/bold bright_magenta]",
        border_style="magenta",
        box=box.ROUNDED,
        padding=(0, 1),
    )


def _build_ai_risk_panel(
    display_symbols: Sequence[str],
    debates: dict[str, DebateResult],
    decisions: dict[str, RiskDecision],
) -> Panel:
    blocks: list[Any] = []

    for sym in display_symbols:
        debate = debates.get(sym)
        decision = decisions.get(sym)
        if debate is None or decision is None:
            blocks.append(Text.from_markup(f"[bold]{sym}[/bold]: [red]No debate/risk data[/red]"))
            continue

        analyst = debate.analyst_opinion
        skeptic = debate.skeptic_opinion
        prop = debate.proposal

        a_color = "green" if analyst.stance == "LONG" else ("red" if analyst.stance == "SHORT" else "yellow")
        s_color = "green" if skeptic.stance == "PROCEED" else ("bold red" if skeptic.stance == "VETO" else "yellow")

        lines: list[str] = []
        mode_tag = (
            f"[cyan]LLM:{debate.provider_used}[/cyan]"
            if debate.analysis_mode == "llm"
            else "[magenta]DETERMINISTIC[/magenta]"
        )
        lines.append(
            f"[bold bright_white]{sym}[/bold bright_white] [{mode_tag}]  "
            f"Analyst: [{a_color}]{analyst.stance}[/{a_color}]  |  "
            f"Bear Skeptic: [{s_color}]{skeptic.stance}[/{s_color}]"
            + (" [bold white on red] VETOED -> PASS [/bold white on red]" if debate.vetoed_by_skeptic else "")
        )
        lines.append(f"  [bold]Analyst Thesis:[/bold] {rich_escape(analyst.thesis)}")
        lines.append(f"  [bold]Skeptic Audit:[/bold]  {rich_escape(skeptic.thesis)}")
        if skeptic.risk_flags:
            flags_str = " | ".join(rich_escape(f) for f in skeptic.risk_flags[:3])
            lines.append(f"  [yellow]Risk Flags:[/yellow]     {flags_str}")

        # Proposal geometry
        if prop.side == "PASS":
            lines.append("  [bold]Proposal:[/bold]       [yellow]PASS[/yellow] (no directional trade proposed)")
        else:
            rr_str = f"{decision.rr_ratio:.2f}R" if decision.rr_ratio is not None else "N/A"
            lines.append(
                f"  [bold]Proposal:[/bold]       [{a_color}]{prop.side}[/{a_color}] "
                f"Entry={_fmt_price(prop.entry_price)}  "
                f"SL={_fmt_price(prop.stop_loss)}  "
                f"TP={_fmt_price(prop.take_profit)}  "
                f"R:R={rr_str}"
            )

        # Hardcoded Risk Gate Verdict
        if decision.approved:
            buf_str = (
                f"{decision.liquidation_buffer_pct * 100:.1f}%"
                if decision.liquidation_buffer_pct is not None
                else "N/A"
            )
            lines.append(
                f"  [bold white on green] RISK GATE: APPROVED [/bold white on green]  "
                f"Size={decision.position_size_coins:.5f} {sym}  "
                f"Notional=${decision.notional_usd:,.2f}  "
                f"Margin=${decision.margin_required_usd:,.2f}  "
                f"Lev={decision.effective_leverage:.2f}x  "
                f"Risk=${decision.actual_risk_usd:,.2f} ({decision.actual_risk_pct * 100:.2f}%)  "
                f"EstLiq={_fmt_price(decision.estimated_liquidation_price)} (Buf {buf_str})"
            )
        else:
            ks_tag = (
                " [bold white on red]KILL-SWITCH[/bold white on red]"
                if decision.kill_switch_triggered
                else ""
            )
            reasons_joined = " ; ".join(decision.rejection_reasons)
            lines.append(
                f"  [bold white on red] RISK GATE: REJECTED [/bold white on red]{ks_tag}  "
                f"[red]{reasons_joined}[/red]"
            )

        if decision.warnings:
            lines.append(f"  [yellow]Gate Warnings:[/yellow]  {' ; '.join(rich_escape(w) for w in decision.warnings)}")
        if debate.notes:
            lines.append(f"  [dim]Desk Notes:[/dim]     [dim]{' ; '.join(rich_escape(n) for n in debate.notes)}[/dim]")

        blocks.append(Text.from_markup("\n".join(lines)))

    rendered_blocks: list[Any] = []
    for idx, block in enumerate(blocks):
        rendered_blocks.append(block)
        if idx < len(blocks) - 1:
            rendered_blocks.append(Rule(style="dim"))

    return Panel(
        Group(*rendered_blocks) if rendered_blocks else Text("No symbols evaluated.", style="dim"),
        title="[bold bright_yellow]3. AI TRADING DESK DEBATE & HARDCODED RISK GATE[/bold bright_yellow]",
        border_style="yellow",
        box=box.ROUNDED,
        padding=(0, 1),
    )


def _build_paper_journal_panel(
    account_state: AccountState,
    stats: AccountStats,
    risk_config: RiskConfig,
    closed_trades: Sequence[ClosedTrade],
    auto_closed: Sequence[ClosedTrade],
    paper_action_banner: Optional[str] = None,
    funding_payments: Sequence[FundingPayment] = (),
    ws_windows: Optional[dict[str, TickPriceWindow]] = None,
    *,
    compact: bool = False,
) -> Panel:
    items: list[Any] = []

    if paper_action_banner:
        items.append(Text.from_markup(paper_action_banner))

    if auto_closed:
        auto_msgs = [
            f"[bold yellow]AUTO-CLOSED ({t.close_reason}):[/bold yellow] {t.symbol} {t.side} "
            f"@{_fmt_price(t.exit_fill_price)} | Net PnL {_fmt_signed_usd(t.realized_pnl_usd)}"
            for t in auto_closed
        ]
        items.append(Text.from_markup("\n".join(auto_msgs)))

    if funding_payments:
        f_msgs = [
            f"[cyan]FUNDING SETTLED ({fp.funding_hour_utc.strftime('%H:%M')}Z):[/cyan] "
            f"{fp.symbol} {fp.side} {_fmt_signed_usd(fp.payment_usd)} "
            f"(rate {fp.funding_rate_hourly * 100:+.4f}%/h)"
            for fp in funding_payments
        ]
        items.append(Text.from_markup(" | ".join(f_msgs)))

    if ws_windows:
        ws_parts = [
            f"{sym} [{_fmt_price(w.window_low)}..{_fmt_price(w.window_high)}] ({w.tick_count} ticks)"
            for sym, w in sorted(ws_windows.items())
        ]
        items.append(
            Text.from_markup(f"[bold cyan]WS Live Tick Ranges:[/bold cyan] {' | '.join(ws_parts)}")
        )

    # Profit factor display (strictly honest, never fake 0 or Inf)
    if stats.profit_factor is not None:
        pf_str = f"{stats.profit_factor:.2f}"
    elif stats.profit_factor_note == "no_losses_yet_unbounded":
        pf_str = "[green]Unbounded (0 losses)[/green]"
    else:
        pf_str = "[dim]N/A (no closed trades)[/dim]"

    dd_limit_pct = risk_config.max_daily_drawdown_pct * 100.0
    dd_color = "bold red" if stats.daily_drawdown_pct >= dd_limit_pct else (
        "yellow" if stats.daily_drawdown_pct >= dd_limit_pct * 0.5 else "green"
    )

    summary_line1 = (
        f"[bold]Equity:[/bold] [bold bright_white]${stats.current_equity_usd:,.2f}[/bold bright_white] "
        f"({_fmt_signed_pct(stats.return_pct)})  |  "
        f"[bold]Free Cash:[/bold] ${stats.cash_balance_usd:,.2f}  |  "
        f"[bold]Margin Locked:[/bold] ${stats.margin_locked_usd:,.2f}  |  "
        f"[bold]uPnL:[/bold] {_fmt_signed_usd(stats.unrealized_pnl_usd)}  |  "
        f"[bold]Realized PnL:[/bold] {_fmt_signed_usd(stats.net_realized_pnl_usd)}"
    )
    summary_line2 = (
        f"[bold]Daily DD:[/bold] [{dd_color}]{stats.daily_drawdown_pct:.2f}%[/{dd_color}] "
        f"/ {dd_limit_pct:.2f}% limit  |  "
        f"[bold]Max DD:[/bold] {stats.max_drawdown_pct:.2f}%  |  "
        f"[bold]Trades:[/bold] {stats.total_trades} ({stats.wins}W/{stats.losses}L/{stats.breakeven}BE)  |  "
        f"[bold]Win Rate:[/bold] {stats.win_rate_pct:.1f}%  |  "
        f"[bold]Profit Factor:[/bold] {pf_str}  |  "
        f"[bold]Fees Paid:[/bold] ${stats.total_fees_usd:,.2f}  |  "
        f"[bold]Funding Paid/Recvd:[/bold] {_fmt_signed_usd(stats.total_funding_usd)}"
    )
    items.append(Text.from_markup(f"{summary_line1}\n{summary_line2}"))

    # Open Positions section
    if not account_state.open_positions:
        items.append(Text.from_markup("[bold]Open Paper Positions:[/bold] [dim]None[/dim]"))
    elif compact:
        open_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold green",
            show_edge=False,
            padding=(0, 1),
            title="[bold]Open Paper Positions[/bold]",
            title_justify="left",
        )
        open_table.add_column("Position / Side", no_wrap=True, min_width=16)
        open_table.add_column("Size", justify="right", no_wrap=True, min_width=8)
        open_table.add_column("Fill / Mark", justify="right", no_wrap=True, min_width=11)
        open_table.add_column("SL / TP", justify="right", no_wrap=True, min_width=11)
        open_table.add_column("uPnL / Liq", justify="right", no_wrap=True, min_width=10)

        for pos in account_state.open_positions:
            side_fmt = "[bold green]LONG[/bold green]" if pos.side == "LONG" else "[bold red]SHORT[/bold red]"
            ts_tag = " [cyan]*TS[/cyan]" if getattr(pos, "trailing_active", False) else ""
            open_table.add_row(
                f"[cyan]{pos.position_id}[/cyan]\n[bold]{pos.symbol}[/bold] {side_fmt} {pos.leverage:.1f}x{ts_tag}",
                f"{pos.size_coins:.4f}",
                f"{_fmt_price(pos.entry_fill_price)}\n[dim]M {_fmt_price(pos.mark_price)}[/dim]",
                f"[red]{_fmt_price(pos.stop_loss)}[/red]\n[green]{_fmt_price(pos.take_profit)}[/green]",
                f"{_fmt_signed_usd(pos.unrealized_pnl_usd)}\n[dim]L {_fmt_price(pos.liquidation_price)}[/dim]",
            )
        items.append(open_table)
    else:
        open_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold green",
            show_edge=False,
            padding=(0, 1),
            title="[bold]Open Paper Positions[/bold]",
            title_justify="left",
        )
        open_table.add_column("Pos ID", style="cyan", no_wrap=True, min_width=16)
        open_table.add_column("Sym", style="bold", no_wrap=True, min_width=3)
        open_table.add_column("Side", justify="center", no_wrap=True, min_width=5)
        open_table.add_column("Size", justify="right", no_wrap=True, min_width=9)
        open_table.add_column("Entry Fill", justify="right", no_wrap=True, min_width=10)
        open_table.add_column("Mark", justify="right", no_wrap=True, min_width=10)
        open_table.add_column("SL / TP", justify="right", no_wrap=True, min_width=18)
        open_table.add_column("Liq", justify="right", no_wrap=True, min_width=10)
        open_table.add_column("Lev", justify="right", no_wrap=True, min_width=4)
        open_table.add_column("uPnL", justify="right", no_wrap=True, min_width=10)

        for pos in account_state.open_positions:
            side_fmt = "[green]LONG[/green]" if pos.side == "LONG" else "[red]SHORT[/red]"
            ts_tag = " [cyan](TS)[/cyan]" if getattr(pos, "trailing_active", False) else ""
            open_table.add_row(
                pos.position_id,
                pos.symbol,
                side_fmt,
                f"{pos.size_coins:.5f}",
                _fmt_price(pos.entry_fill_price),
                _fmt_price(pos.mark_price),
                f"{_fmt_price(pos.stop_loss)}{ts_tag} / {_fmt_price(pos.take_profit)}",
                _fmt_price(pos.liquidation_price),
                f"{pos.leverage:.1f}x",
                _fmt_signed_usd(pos.unrealized_pnl_usd),
            )
        items.append(open_table)

    # Recent Closed Trades section
    if not closed_trades:
        items.append(Text.from_markup("[bold]Recent Closed Paper Trades:[/bold] [dim]None yet[/dim]"))
    elif compact:
        closed_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold white",
            show_edge=False,
            padding=(0, 1),
            title="[bold]Recent Closed Paper Trades[/bold]",
            title_justify="left",
        )
        closed_table.add_column("Trade / Reason", no_wrap=True, min_width=16)
        closed_table.add_column("Entry -> Exit", justify="right", no_wrap=True, min_width=12)
        closed_table.add_column("Fees", justify="right", no_wrap=True, min_width=7)
        closed_table.add_column("Net PnL / ROM", justify="right", no_wrap=True, min_width=11)

        for trade in closed_trades[:8]:
            side_fmt = "[green]LONG[/green]" if trade.side == "LONG" else "[red]SHORT[/red]"
            closed_table.add_row(
                f"[dim]{trade.trade_id}[/dim]\n[bold]{trade.symbol}[/bold] {side_fmt} {trade.close_reason}",
                f"{_fmt_price(trade.entry_fill_price)}\n-> {_fmt_price(trade.exit_fill_price)}",
                f"${trade.total_fee_usd:,.2f}",
                f"{_fmt_signed_usd(trade.realized_pnl_usd)}\n{_fmt_signed_pct(trade.return_on_margin_pct)}",
            )
        items.append(closed_table)
    else:
        closed_table = Table(
            box=box.SIMPLE,
            expand=True,
            header_style="bold white",
            show_edge=False,
            padding=(0, 1),
            title="[bold]Recent Closed Paper Trades[/bold]",
            title_justify="left",
        )
        closed_table.add_column("Trade ID", style="dim", no_wrap=True, min_width=16)
        closed_table.add_column("Sym", style="bold", no_wrap=True, min_width=3)
        closed_table.add_column("Side", justify="center", no_wrap=True, min_width=5)
        closed_table.add_column("Entry -> Exit Fill", justify="right", no_wrap=True, min_width=22)
        closed_table.add_column("Reason", justify="center", no_wrap=True, min_width=11)
        closed_table.add_column("Fees", justify="right", no_wrap=True, min_width=8)
        closed_table.add_column("Net PnL", justify="right", no_wrap=True, min_width=10)
        closed_table.add_column("ROM %", justify="right", no_wrap=True, min_width=8)

        for trade in closed_trades[:8]:
            side_fmt = "[green]LONG[/green]" if trade.side == "LONG" else "[red]SHORT[/red]"
            closed_table.add_row(
                trade.trade_id,
                trade.symbol,
                side_fmt,
                f"{_fmt_price(trade.entry_fill_price)} -> {_fmt_price(trade.exit_fill_price)}",
                trade.close_reason,
                f"${trade.total_fee_usd:,.2f}",
                _fmt_signed_usd(trade.realized_pnl_usd),
                _fmt_signed_pct(trade.return_on_margin_pct),
            )
        items.append(closed_table)

    return Panel(
        Group(*items),
        title="[bold bright_green]4. PAPER TRADING JOURNAL & HONEST PERFORMANCE STATS[/bold bright_green]",
        border_style="green",
        box=box.ROUNDED,
        padding=(0, 1),
    )


def render_dashboard(
    console: Console,
    *,
    snapshot: MarketWhaleSnapshot,
    display_symbols: Sequence[str],
    debates: dict[str, DebateResult],
    decisions: dict[str, RiskDecision],
    risk_config: RiskConfig,
    account_state: AccountState,
    stats: AccountStats,
    closed_trades: Sequence[ClosedTrade],
    auto_closed: Sequence[ClosedTrade],
    paper_action_banner: Optional[str] = None,
    funding_payments: Sequence[FundingPayment] = (),
    ws_windows: Optional[dict[str, TickPriceWindow]] = None,
    strategy_profile: StrategyProfileLiteral = "regime_filtered",
) -> None:
    """Render the responsive Bloomberg-style terminal dashboard to `console`."""
    compact = console.width < WIDE_LAYOUT_MIN_WIDTH
    console.print(
        _build_header_panel(
            snapshot,
            debates,
            risk_config,
            account_state,
            strategy_profile=strategy_profile,
        )
    )
    console.print(_build_markets_panel(snapshot, display_symbols, compact=compact))
    console.print(_build_whales_panel(snapshot, display_symbols, compact=compact))
    console.print(_build_ai_risk_panel(display_symbols, debates, decisions))
    console.print(
        _build_paper_journal_panel(
            account_state=account_state,
            stats=stats,
            risk_config=risk_config,
            closed_trades=closed_trades,
            auto_closed=auto_closed,
            paper_action_banner=paper_action_banner,
            funding_payments=funding_payments,
            ws_windows=ws_windows,
            compact=compact,
        )
    )
    if snapshot.warnings:
        warn_text = "\n".join(f"• {w}" for w in snapshot.warnings)
        console.print(
            Panel(
                warn_text,
                title="[bold yellow]Snapshot Warnings[/bold yellow]",
                border_style="yellow",
                box=box.ROUNDED,
                padding=(0, 1),
            )
        )


# ---------------------------------------------------------------------------
# Walk-Forward Out-of-Sample Backtest Renderer & Runner
# ---------------------------------------------------------------------------


def _fmt_pf(pf: Optional[float], note: str) -> str:
    if pf is not None:
        return f"{pf:.2f}"
    if note == "no_losses_yet_unbounded":
        return "Unb(0L)"
    return "N/A"


def render_backtest_report(console: Console, report: BacktestReport) -> None:
    """Render a responsive Bloomberg-style Walk-Forward Backtest Report to `console`."""
    compact = console.width < WIDE_LAYOUT_MIN_WIDTH
    overall = report.overall
    ret_color = "bold green" if overall.net_return_pct >= 0.0 else "bold red"

    header_line1 = (
        f"[bold bright_white]ASTERIA WALK-FORWARD BACKTEST[/bold bright_white]  "
        f"[dim]|[/dim]  [cyan]{','.join(report.symbols)}[/cyan]  "
        f"[dim]|[/dim]  [bold magenta]{report.strategy_profile}[/bold magenta] (trail={report.trailing_stop_enabled})  "
        f"[dim]|[/dim]  [bold black on yellow] ZERO-LOOKAHEAD ({report.days}d, "
        f"IS {report.train_ratio * 100:.0f}% / OOS {(1.0 - report.train_ratio) * 100:.0f}%) [/bold black on yellow]"
    )
    header_line2 = (
        f"Capital: ${report.initial_balance_usd:,.2f} -> "
        f"[bold bright_white]${report.final_equity_usd:,.2f}[/bold bright_white] "
        f"([{ret_color}]{overall.net_return_pct:+.2f}%[/{ret_color}])  [dim]|[/dim]  "
        f"Buy&Hold: {_fmt_signed_pct(overall.buy_and_hold_return_pct)}  [dim]|[/dim]  "
        f"Excess vs B&H: {_fmt_signed_pct(overall.excess_return_vs_bh_pct)}"
    )
    console.print(Panel(f"{header_line1}\n{header_line2}", border_style="bright_blue", box=box.HEAVY, padding=(0, 1)))

    splits: list[tuple[str, BacktestSplitMetrics]] = [
        ("IN-SAMPLE", report.in_sample),
        ("OUT-OF-SMP" if compact else "OUT-OF-SAMPLE", report.out_of_sample),
        ("OVERALL", report.overall),
    ]

    if compact:
        tbl = Table(box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1))
        tbl.add_column("Window", style="bold white", no_wrap=True, min_width=10)
        tbl.add_column("Trades / WR", justify="right", no_wrap=True, min_width=11)
        tbl.add_column("PF / Exp", justify="right", no_wrap=True, min_width=11)
        tbl.add_column("Ret / B&H", justify="right", no_wrap=True, min_width=11)
        tbl.add_column("DD / Costs", justify="right", no_wrap=True, min_width=12)

        for label, m in splits:
            tbl.add_row(
                f"{label}\n[dim]{m.bars_evaluated} bars[/dim]",
                f"{m.total_trades} ({m.wins}W/{m.losses}L)\n[dim]WR {m.win_rate_pct:.1f}%[/dim]",
                f"PF {_fmt_pf(m.profit_factor, m.profit_factor_note)}\n{_fmt_signed_usd(m.expectancy_usd)}",
                f"{_fmt_signed_pct(m.net_return_pct)}\n[dim]BH {m.buy_and_hold_return_pct:+.2f}%[/dim]",
                f"[red]DD {m.max_drawdown_pct:.1f}%[/red]\n[dim]F${m.total_fees_usd:.0f} Fn{m.total_funding_usd:+.0f}[/dim]",
            )
    else:
        tbl = Table(box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1))
        tbl.add_column("Window", style="bold white", no_wrap=True, min_width=13)
        tbl.add_column("Bars", justify="right", no_wrap=True, min_width=4)
        tbl.add_column("Trades (W/L)", justify="right", no_wrap=True, min_width=12)
        tbl.add_column("Win%", justify="right", no_wrap=True, min_width=6)
        tbl.add_column("PF", justify="right", no_wrap=True, min_width=7)
        tbl.add_column("Expectancy", justify="right", no_wrap=True, min_width=10)
        tbl.add_column("Net Ret", justify="right", no_wrap=True, min_width=8)
        tbl.add_column("Buy&Hold", justify="right", no_wrap=True, min_width=8)
        tbl.add_column("Excess", justify="right", no_wrap=True, min_width=8)
        tbl.add_column("MaxDD", justify="right", no_wrap=True, min_width=7)
        tbl.add_column("Fees / Funding", justify="right", no_wrap=True, min_width=15)

        for label, m in splits:
            tbl.add_row(
                label,
                str(m.bars_evaluated),
                f"{m.total_trades} ({m.wins}W/{m.losses}L)",
                f"{m.win_rate_pct:.1f}%",
                _fmt_pf(m.profit_factor, m.profit_factor_note),
                _fmt_signed_usd(m.expectancy_usd),
                _fmt_signed_pct(m.net_return_pct),
                _fmt_signed_pct(m.buy_and_hold_return_pct),
                _fmt_signed_pct(m.excess_return_vs_bh_pct),
                f"[red]{m.max_drawdown_pct:.2f}%[/red]",
                f"${m.total_fees_usd:,.2f} / {_fmt_signed_usd(m.total_funding_usd)}",
            )

    bh_parts = [
        f"[bold]{sym}[/bold]: {_fmt_signed_pct(ret)}"
        for sym, ret in report.per_symbol_buy_and_hold_pct.items()
    ]
    bh_line = Text.from_markup(
        "[bold]Per-Symbol Buy & Hold:[/bold] " + ("  |  ".join(bh_parts) if bh_parts else "[dim]N/A[/dim]")
    )

    console.print(
        Panel(
            Group(tbl, bh_line),
            title="[bold bright_cyan]1. IN-SAMPLE vs OUT-OF-SAMPLE PERFORMANCE[/bold bright_cyan]",
            border_style="cyan",
            box=box.ROUNDED,
            padding=(0, 1),
        )
    )

    # Recent trades sample
    if report.trades_sample:
        if compact:
            t_tbl = Table(box=box.SIMPLE, expand=True, header_style="bold white", show_edge=False, padding=(0, 1))
            t_tbl.add_column("Sym / Side", no_wrap=True, min_width=11)
            t_tbl.add_column("Entry -> Exit", justify="right", no_wrap=True, min_width=12)
            t_tbl.add_column("Reason", justify="center", no_wrap=True, min_width=10)
            t_tbl.add_column("Net PnL / Cost", justify="right", no_wrap=True, min_width=12)
            for tr in report.trades_sample[-8:]:
                side_fmt = "[green]LONG[/green]" if tr.side == "LONG" else "[red]SHORT[/red]"
                t_tbl.add_row(
                    f"[bold]{tr.symbol}[/bold] {side_fmt}\n[dim]{tr.closed_at_utc.strftime('%m-%d %H:%M')}[/dim]",
                    f"{_fmt_price(tr.entry_fill_price)}\n-> {_fmt_price(tr.exit_fill_price)}",
                    tr.close_reason,
                    f"{_fmt_signed_usd(tr.realized_pnl_usd)}\n[dim]F${tr.total_fee_usd:.1f} Fn{tr.total_funding_usd:+.1f}[/dim]",
                )
        else:
            t_tbl = Table(box=box.SIMPLE, expand=True, header_style="bold white", show_edge=False, padding=(0, 1))
            t_tbl.add_column("Closed UTC", style="dim", no_wrap=True, min_width=16)
            t_tbl.add_column("Sym", style="bold", no_wrap=True, min_width=3)
            t_tbl.add_column("Side", justify="center", no_wrap=True, min_width=5)
            t_tbl.add_column("Entry -> Exit Fill", justify="right", no_wrap=True, min_width=22)
            t_tbl.add_column("Reason", justify="center", no_wrap=True, min_width=11)
            t_tbl.add_column("Fees", justify="right", no_wrap=True, min_width=8)
            t_tbl.add_column("Funding", justify="right", no_wrap=True, min_width=9)
            t_tbl.add_column("Net PnL", justify="right", no_wrap=True, min_width=10)
            for tr in report.trades_sample[-10:]:
                side_fmt = "[green]LONG[/green]" if tr.side == "LONG" else "[red]SHORT[/red]"
                t_tbl.add_row(
                    tr.closed_at_utc.strftime("%Y-%m-%d %H:%M"),
                    tr.symbol,
                    side_fmt,
                    f"{_fmt_price(tr.entry_fill_price)} -> {_fmt_price(tr.exit_fill_price)}",
                    tr.close_reason,
                    f"${tr.total_fee_usd:,.2f}",
                    _fmt_signed_usd(tr.total_funding_usd),
                    _fmt_signed_usd(tr.realized_pnl_usd),
                )
        console.print(
            Panel(
                t_tbl,
                title="[bold bright_green]2. RECENT SIMULATED TRADES (SAMPLE)[/bold bright_green]",
                border_style="green",
                box=box.ROUNDED,
                padding=(0, 1),
            )
        )

    all_warnings = list(
        dict.fromkeys([*report.in_sample.warnings, *report.out_of_sample.warnings, *report.overall.warnings])
    )
    info_lines: list[str] = []
    for w in all_warnings:
        info_lines.append(f"[bold yellow]WARNING:[/bold yellow] {w}")
    for note in report.notes:
        info_lines.append(f"[dim]• {note}[/dim]")
    if info_lines:
        console.print(
            Panel(
                Text.from_markup("\n".join(info_lines)),
                title="[bold yellow]3. HONEST METHODOLOGY NOTES & SAMPLE-SIZE WARNINGS[/bold yellow]",
                border_style="yellow",
                box=box.ROUNDED,
                padding=(0, 1),
            )
        )


def render_backtest_comparison(
    console: Console,
    baseline: BacktestReport,
    regime: BacktestReport,
) -> None:
    """Render side-by-side comparison of baseline_legacy vs regime_filtered backtest reports."""
    compact = console.width < WIDE_LAYOUT_MIN_WIDTH
    header_line1 = (
        f"[bold bright_white]ASTERIA STRATEGY COMPARISON[/bold bright_white]  "
        f"[dim]|[/dim]  [cyan]{','.join(regime.symbols)}[/cyan]  "
        f"[dim]|[/dim]  [bold black on yellow] {regime.days}d WALK-FORWARD (ZERO LOOKAHEAD) [/bold black on yellow]"
    )
    header_line2 = (
        f"Baseline End: [bold]${baseline.final_equity_usd:,.2f}[/bold] ({_fmt_signed_pct(baseline.overall.net_return_pct)})  "
        f"[dim]|[/dim]  Regime End: [bold]${regime.final_equity_usd:,.2f}[/bold] ({_fmt_signed_pct(regime.overall.net_return_pct)})  "
        f"[dim]|[/dim]  B&H: {_fmt_signed_pct(regime.overall.buy_and_hold_return_pct)}"
    )
    console.print(Panel(f"{header_line1}\n{header_line2}", border_style="bright_blue", box=box.HEAVY, padding=(0, 1)))

    rows: list[tuple[str, BacktestSplitMetrics, BacktestSplitMetrics]] = [
        ("IN-SAMPLE", baseline.in_sample, regime.in_sample),
        ("OUT-OF-SMP" if compact else "OUT-OF-SAMPLE", baseline.out_of_sample, regime.out_of_sample),
        ("OVERALL", baseline.overall, regime.overall),
    ]

    if compact:
        tbl = Table(box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1))
        tbl.add_column("Window", style="bold white", no_wrap=True, min_width=10)
        tbl.add_column("Base Trd/Ret", justify="right", no_wrap=True, min_width=13)
        tbl.add_column("Regm Trd/Ret", justify="right", no_wrap=True, min_width=13)
        tbl.add_column("Base PF/DD", justify="right", no_wrap=True, min_width=11)
        tbl.add_column("Regm PF/DD", justify="right", no_wrap=True, min_width=11)

        for label, b, r in rows:
            tbl.add_row(
                f"{label}\n[dim]{r.bars_evaluated}b[/dim]",
                f"{b.total_trades} ({b.win_rate_pct:.0f}%)\n{_fmt_signed_pct(b.net_return_pct)}",
                f"{r.total_trades} ({r.win_rate_pct:.0f}%)\n{_fmt_signed_pct(r.net_return_pct)}",
                f"PF {_fmt_pf(b.profit_factor, b.profit_factor_note)}\n[red]DD {b.max_drawdown_pct:.1f}%[/red]",
                f"PF {_fmt_pf(r.profit_factor, r.profit_factor_note)}\n[red]DD {r.max_drawdown_pct:.1f}%[/red]",
            )
    else:
        tbl = Table(box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1))
        tbl.add_column("Window", style="bold white", no_wrap=True, min_width=13)
        tbl.add_column("Profile", style="bold", no_wrap=True, min_width=15)
        tbl.add_column("Trades (W/L)", justify="right", no_wrap=True, min_width=12)
        tbl.add_column("Win%", justify="right", no_wrap=True, min_width=6)
        tbl.add_column("PF", justify="right", no_wrap=True, min_width=7)
        tbl.add_column("Exp $", justify="right", no_wrap=True, min_width=9)
        tbl.add_column("Net Ret", justify="right", no_wrap=True, min_width=8)
        tbl.add_column("B&H", justify="right", no_wrap=True, min_width=8)
        tbl.add_column("MaxDD", justify="right", no_wrap=True, min_width=7)
        tbl.add_column("Fees", justify="right", no_wrap=True, min_width=9)
        tbl.add_column("Funding", justify="right", no_wrap=True, min_width=9)

        for label, b, r in rows:
            for prof_name, m in (("baseline_legacy", b), ("regime_filtered", r)):
                tbl.add_row(
                    label if prof_name == "baseline_legacy" else "",
                    f"[dim]{prof_name}[/dim]" if prof_name == "baseline_legacy" else "[bold cyan]regime_filtered[/bold cyan]",
                    f"{m.total_trades} ({m.wins}W/{m.losses}L)",
                    f"{m.win_rate_pct:.1f}%",
                    _fmt_pf(m.profit_factor, m.profit_factor_note),
                    _fmt_signed_usd(m.expectancy_usd),
                    _fmt_signed_pct(m.net_return_pct),
                    _fmt_signed_pct(m.buy_and_hold_return_pct),
                    f"[red]{m.max_drawdown_pct:.2f}%[/red]",
                    f"${m.total_fees_usd:,.2f}",
                    _fmt_signed_usd(m.total_funding_usd),
                )

    delta_oos = regime.out_of_sample.net_return_pct - baseline.out_of_sample.net_return_pct
    delta_fees = regime.overall.total_fees_usd - baseline.overall.total_fees_usd
    delta_line = Text.from_markup(
        f"[bold]OOS Return Delta (Regime - Baseline):[/bold] {_fmt_signed_pct(delta_oos)}  |  "
        f"[bold]Overall Fee Delta:[/bold] {_fmt_signed_usd(delta_fees)}"
    )
    console.print(
        Panel(
            Group(tbl, delta_line),
            title="[bold bright_cyan]1. BEFORE vs AFTER WALK-FORWARD COMPARISON[/bold bright_cyan]",
            border_style="cyan",
            box=box.ROUNDED,
            padding=(0, 1),
        )
    )
    render_backtest_report(console, regime)


def render_graduation_gate_report(
    console: Console,
    gate_report: GraduationGateReport,
    backtest_report: BacktestReport,
) -> None:
    """Render objective Fase 4 Graduation Gate readiness checklist to `console`."""
    compact = console.width < WIDE_LAYOUT_MIN_WIDTH
    badge = (
        "[bold white on green] AUTO CANDIDATE READY [/bold white on green]"
        if gate_report.ready_for_controlled_auto
        else "[bold white on red] NOT READY FOR AUTO-EXECUTION [/bold white on red]"
    )
    live_badge = "[bold black on yellow] LIVE EXECUTION HARD-DISABLED [/bold black on yellow]"
    header = (
        f"[bold bright_white]FASE 4 GRADUATION GATE[/bold bright_white]  [dim]|[/dim]  "
        f"[cyan]{','.join(backtest_report.symbols)}[/cyan] ({gate_report.days_evaluated}d, {gate_report.strategy_profile})\n"
        f"{badge}  {live_badge}\n"
        f"[dim]{gate_report.verdict_summary}[/dim]"
    )
    console.print(Panel(header, border_style="bright_blue", box=box.HEAVY, padding=(0, 1)))

    tbl = Table(box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1))
    tbl.add_column("Gate Check", style="bold white", no_wrap=compact, min_width=18)
    tbl.add_column("Status", justify="center", no_wrap=True, min_width=6)
    tbl.add_column("Actual", justify="right", no_wrap=True, min_width=14)
    tbl.add_column("Threshold", justify="right", no_wrap=True, min_width=14)
    if not compact:
        tbl.add_column("Detail", style="dim", min_width=24)

    for chk in gate_report.checks:
        st = "[bold green]PASS[/bold green]" if chk.passed else "[bold red]FAIL[/bold red]"
        if compact:
            tbl.add_row(chk.name, st, chk.actual, chk.threshold)
        else:
            tbl.add_row(chk.name, st, chk.actual, chk.threshold, chk.detail)

    console.print(
        Panel(
            tbl,
            title="[bold bright_yellow]OBJECTIVE OOS & RISK READINESS CRITERIA[/bold bright_yellow]",
            border_style="yellow",
            box=box.ROUNDED,
            padding=(0, 1),
        )
    )


def render_copilot_ticket(console: Console, ticket: CopilotTicket, *, title: str = "1-CLICK COPILOT TICKET") -> None:
    """Render a CopilotTicket panel cleanly at any terminal width."""
    st_color = (
        "bold green"
        if ticket.status in ("PENDING_CONFIRMATION", "CONFIRMED_PAPER")
        else ("bold red" if ticket.status == "REJECTED_BY_RISK_GATE" else "yellow")
    )
    lines = [
        f"[bold]Ticket ID:[/bold] [cyan]{ticket.ticket_id}[/cyan]  |  "
        f"[bold]Status:[/bold] [{st_color}]{ticket.status}[/{st_color}]  |  "
        f"[bold black on yellow] PAPER COPILOT ONLY [/bold black on yellow]",
        f"[bold]Symbol:[/bold] {ticket.symbol} {ticket.side} ({ticket.strategy_profile})  |  "
        f"[bold]Confirm Token:[/bold] [bold bright_white]{ticket.confirm_token}[/bold bright_white]",
        f"[bold]Entry:[/bold] {_fmt_price(ticket.entry_price)}  |  "
        f"[bold]SL:[/bold] {_fmt_price(ticket.stop_loss)}  |  "
        f"[bold]TP:[/bold] {_fmt_price(ticket.take_profit)}  |  "
        f"[bold]R:R:[/bold] {f'{ticket.rr_ratio:.2f}R' if ticket.rr_ratio is not None else 'N/A'}",
        f"[bold]Size:[/bold] {ticket.size_coins:.5f}  |  "
        f"[bold]Notional:[/bold] ${ticket.notional_usd:,.2f}  |  "
        f"[bold]Margin:[/bold] ${ticket.margin_required_usd:,.2f} ({ticket.effective_leverage:.2f}x)  |  "
        f"[bold]Risk:[/bold] ${ticket.risk_usd:,.2f}",
        f"[bold]Expires UTC:[/bold] {ticket.expires_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')} "
        f"(max drift {ticket.max_entry_drift_bps:.0f} bps)",
    ]
    if ticket.paper_position_id:
        lines.append(f"[bold green]Opened Paper Position ID:[/bold green] {ticket.paper_position_id}")
    if ticket.fincept_prepare_cli_preview:
        lines.append(f"[bold]Fincept Prepare Preview:[/bold] [dim]{ticket.fincept_prepare_cli_preview}[/dim]")
    if ticket.rejection_reasons:
        lines.append(f"[bold red]Rejection Reasons:[/bold red] [red]{'; '.join(ticket.rejection_reasons)}[/red]")
    if ticket.warnings:
        lines.append(f"[yellow]Warnings:[/yellow] {'; '.join(ticket.warnings)}")
    if ticket.status == "PENDING_CONFIRMATION":
        lines.append(
            f"[bold cyan]Confirm command:[/bold cyan] .venv/bin/python -m custom.cli "
            f"--copilot-confirm {ticket.ticket_id} --confirm-token {ticket.confirm_token}"
        )
    console.print(Panel("\n".join(lines), title=f"[bold bright_cyan]{title}[/bold bright_cyan]", border_style="cyan", box=box.ROUNDED))


def render_copilot_ticket_list(console: Console, tickets: Sequence[CopilotTicket]) -> None:
    """Render recent SQLite Copilot tickets in responsive wide/compact tables."""
    compact = console.width < WIDE_LAYOUT_MIN_WIDTH
    if not tickets:
        console.print(Panel("[dim]No Copilot tickets recorded in SQLite yet.[/dim]", title="Copilot Tickets", border_style="cyan"))
        return

    tbl = Table(box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1))
    tbl.add_column("Ticket ID", style="cyan", no_wrap=True, min_width=14)
    tbl.add_column("Sym/Side", style="bold", no_wrap=True, min_width=9)
    tbl.add_column("Status", no_wrap=True, min_width=14)
    if compact:
        tbl.add_column("Entry / Token", justify="right", no_wrap=True, min_width=12)
    else:
        tbl.add_column("Entry", justify="right", no_wrap=True, min_width=10)
        tbl.add_column("Token", justify="center", no_wrap=True, min_width=8)
        tbl.add_column("Pos ID", style="dim", no_wrap=True, min_width=14)
        tbl.add_column("Created UTC", style="dim", no_wrap=True, min_width=16)

    for t in tickets:
        if compact:
            tbl.add_row(
                t.ticket_id,
                f"{t.symbol} {t.side}",
                t.status,
                f"{_fmt_price(t.entry_price)}\n[dim]{t.confirm_token}[/dim]",
            )
        else:
            tbl.add_row(
                t.ticket_id,
                f"{t.symbol} {t.side}",
                t.status,
                _fmt_price(t.entry_price),
                t.confirm_token,
                t.paper_position_id or "-",
                t.created_at_utc.strftime("%Y-%m-%d %H:%M"),
            )
    console.print(Panel(tbl, title="[bold bright_cyan]1-CLICK COPILOT TICKETS (PAPER ONLY)[/bold bright_cyan]", border_style="cyan"))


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
        raise ValueError(
            f"Invalid PAPER_INITIAL_BALANCE_USD={raw!r}: must be a finite positive number."
        )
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
    use_trailing = (
        (strategy_profile == "regime_filtered")
        if trailing_stop is None
        else bool(trailing_stop)
    )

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
                paper_action_banner = f"[bold white on red] PAPER CLOSE FAILED [/bold white on red] [red]{msg}[/red]"
                action_exit_code = 1
            elif pos_to_close.symbol.upper() not in mark_prices:
                msg = f"Live mark price unavailable for {pos_to_close.symbol}; cannot close '{target_id}'."
                paper_action_result = {"action": "paper_close", "success": False, "error": msg}
                paper_action_banner = f"[bold white on red] PAPER CLOSE FAILED [/bold white on red] [red]{msg}[/red]"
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
                paper_action_result = {"action": "paper_execute", "symbol": exec_sym, "executed": False, "error": msg}
                paper_action_banner = f"[bold white on red] PAPER EXECUTE FAILED [/bold white on red] [red]{msg}[/red]"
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
                {sym: w.model_dump(mode="json") for sym, w in ws_windows.items()}
                if ws_windows
                else {}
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
                        f"Cycle {cycle_count}" + (f" / {args.max_cycles}" if args.max_cycles else "") +
                        ". Press Ctrl+C to stop.[/dim]"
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
