"""Backtest summaries, graduation gate and copilot ticket rendering."""

from __future__ import annotations

from typing import Optional, Sequence

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from custom.console.formatters import WIDE_LAYOUT_MIN_WIDTH, _fmt_price, _fmt_signed_pct, _fmt_signed_usd
from custom.engine.models import BacktestReport, BacktestSplitMetrics, CopilotTicket, GraduationGateReport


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
    console.print(
        Panel(f"{header_line1}\n{header_line2}", border_style="bright_blue", box=box.HEAVY, padding=(0, 1))
    )

    splits: list[tuple[str, BacktestSplitMetrics]] = [
        ("IN-SAMPLE", report.in_sample),
        ("OUT-OF-SMP" if compact else "OUT-OF-SAMPLE", report.out_of_sample),
        ("OVERALL", report.overall),
    ]

    if compact:
        tbl = Table(
            box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1)
        )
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
        tbl = Table(
            box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1)
        )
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
            t_tbl = Table(
                box=box.SIMPLE, expand=True, header_style="bold white", show_edge=False, padding=(0, 1)
            )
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
            t_tbl = Table(
                box=box.SIMPLE, expand=True, header_style="bold white", show_edge=False, padding=(0, 1)
            )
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
    console.print(
        Panel(f"{header_line1}\n{header_line2}", border_style="bright_blue", box=box.HEAVY, padding=(0, 1))
    )

    rows: list[tuple[str, BacktestSplitMetrics, BacktestSplitMetrics]] = [
        ("IN-SAMPLE", baseline.in_sample, regime.in_sample),
        ("OUT-OF-SMP" if compact else "OUT-OF-SAMPLE", baseline.out_of_sample, regime.out_of_sample),
        ("OVERALL", baseline.overall, regime.overall),
    ]

    if compact:
        tbl = Table(
            box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1)
        )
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
        tbl = Table(
            box=box.SIMPLE_HEAVY, expand=True, header_style="bold cyan", show_edge=False, padding=(0, 1)
        )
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
                    f"[dim]{prof_name}[/dim]"
                    if prof_name == "baseline_legacy"
                    else "[bold cyan]regime_filtered[/bold cyan]",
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


def render_copilot_ticket(
    console: Console, ticket: CopilotTicket, *, title: str = "1-CLICK COPILOT TICKET"
) -> None:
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
        lines.append(
            f"[bold red]Rejection Reasons:[/bold red] [red]{'; '.join(ticket.rejection_reasons)}[/red]"
        )
    if ticket.warnings:
        lines.append(f"[yellow]Warnings:[/yellow] {'; '.join(ticket.warnings)}")
    if ticket.status == "PENDING_CONFIRMATION":
        lines.append(
            f"[bold cyan]Confirm command:[/bold cyan] .venv/bin/python -m custom.cli "
            f"--copilot-confirm {ticket.ticket_id} --confirm-token {ticket.confirm_token}"
        )
    console.print(
        Panel(
            "\n".join(lines),
            title=f"[bold bright_cyan]{title}[/bold bright_cyan]",
            border_style="cyan",
            box=box.ROUNDED,
        )
    )


def render_copilot_ticket_list(console: Console, tickets: Sequence[CopilotTicket]) -> None:
    """Render recent SQLite Copilot tickets in responsive wide/compact tables."""
    compact = console.width < WIDE_LAYOUT_MIN_WIDTH
    if not tickets:
        console.print(
            Panel(
                "[dim]No Copilot tickets recorded in SQLite yet.[/dim]",
                title="Copilot Tickets",
                border_style="cyan",
            )
        )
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
    console.print(
        Panel(
            tbl,
            title="[bold bright_cyan]1-CLICK COPILOT TICKETS (PAPER ONLY)[/bold bright_cyan]",
            border_style="cyan",
        )
    )
