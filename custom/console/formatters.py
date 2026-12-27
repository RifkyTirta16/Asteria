"""Console settings and shared number, trend and signal formatting."""

from __future__ import annotations

import os
from typing import Optional

from rich.console import Console

from custom.data.schemas import TimeframeIndicators

WIDE_LAYOUT_MIN_WIDTH = 115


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
