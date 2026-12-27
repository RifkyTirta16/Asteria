"""Rich market and whale panels."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from rich import box
from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from custom.console.formatters import (
    _fmt_compact_usd,
    _fmt_funding,
    _fmt_imbalance,
    _fmt_price,
    _fmt_regime_tag,
    _fmt_signed_pct,
    _fmt_signed_usd,
    _fmt_trend_tag,
    _shorten_label,
)
from custom.data.schemas import MarketWhaleSnapshot, PerpMarketData
from custom.engine.models import AccountState, DebateResult, RiskConfig, StrategyProfileLiteral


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
            return (
                "[yellow]MIXED\n(IN-PROFIT LONG)[/yellow]"
                if compact
                else "[yellow]MIXED (IN-PROFIT LONG)[/yellow]"
            )
        if healthy_net < -50_000.0:
            return (
                "[yellow]MIXED\n(IN-PROFIT SHORT)[/yellow]"
                if compact
                else "[yellow]MIXED (IN-PROFIT SHORT)[/yellow]"
            )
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
            prf_color = (
                "bold green" if dir_healthy_net > 0 else ("bold cyan" if dir_healthy_net < 0 else "dim")
            )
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
            prf_color = (
                "bold green" if dir_healthy_net > 0 else ("bold cyan" if dir_healthy_net < 0 else "dim")
            )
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
            liq_fmt = (
                _fmt_price(pos.liquidation_price) if pos.liquidation_price is not None else "[dim]None[/dim]"
            )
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
        notes_lines.append(
            "[bold bright_magenta]Whale Deltas:[/bold bright_magenta] " + " | ".join(delta_parts)
        )

    flow = snapshot.onchain_flows
    if flow.status == "disabled_no_api_key":
        flow_line = (
            "[bold yellow]Etherscan Exchange Flows:[/bold yellow] "
            "[yellow]DISABLED (no ETHERSCAN_API_KEY)[/yellow] "
            "[dim]— ETH & ERC-20 USDT/USDC disabled[/dim]"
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
