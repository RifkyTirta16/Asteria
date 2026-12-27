"""Dashboard composition, AI and paper journal panels."""

from __future__ import annotations

from typing import Any, Optional, Sequence

from rich import box
from rich.console import Console, Group
from rich.markup import escape as rich_escape
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from custom.console.formatters import WIDE_LAYOUT_MIN_WIDTH, _fmt_price, _fmt_signed_pct, _fmt_signed_usd
from custom.console.markets import _build_header_panel, _build_markets_panel, _build_whales_panel
from custom.data.schemas import MarketWhaleSnapshot, TickPriceWindow
from custom.engine.models import (
    AccountState,
    AccountStats,
    ClosedTrade,
    DebateResult,
    FundingPayment,
    RiskConfig,
    RiskDecision,
    StrategyProfileLiteral,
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
        s_color = (
            "green" if skeptic.stance == "PROCEED" else ("bold red" if skeptic.stance == "VETO" else "yellow")
        )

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
            lines.append(
                "  [bold]Proposal:[/bold]       [yellow]PASS[/yellow] (no directional trade proposed)"
            )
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
            lines.append(
                f"  [yellow]Gate Warnings:[/yellow]  {' ; '.join(rich_escape(w) for w in decision.warnings)}"
            )
        if debate.notes:
            lines.append(
                f"  [dim]Desk Notes:[/dim]     [dim]{' ; '.join(rich_escape(n) for n in debate.notes)}[/dim]"
            )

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
        items.append(Text.from_markup(f"[bold cyan]WS Live Tick Ranges:[/bold cyan] {' | '.join(ws_parts)}"))

    # Profit factor display (strictly honest, never fake 0 or Inf)
    if stats.profit_factor is not None:
        pf_str = f"{stats.profit_factor:.2f}"
    elif stats.profit_factor_note == "no_losses_yet_unbounded":
        pf_str = "[green]Unbounded (0 losses)[/green]"
    else:
        pf_str = "[dim]N/A (no closed trades)[/dim]"

    dd_limit_pct = risk_config.max_daily_drawdown_pct * 100.0
    dd_color = (
        "bold red"
        if stats.daily_drawdown_pct >= dd_limit_pct
        else ("yellow" if stats.daily_drawdown_pct >= dd_limit_pct * 0.5 else "green")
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
