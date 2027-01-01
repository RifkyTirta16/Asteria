"""M10.5 · Offline attribution of completed paper trades from a frozen M10 v2 replay."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from math import fsum, isclose
from pathlib import Path
from typing import Any

from custom.engine.models import BacktestTradeEntryMeta, ClosedTrade
from custom.research import m10_benchmark as benchmark
from custom.research.m10_dataset import load_and_verify_versioned_dataset

SCHEMA = "m10_trade_diagnostics_v1"
_MONEY = ("price_usd", "slippage_usd", "fees_usd", "funding_usd", "floor_usd", "net_usd")
Row = dict[str, Any]


def _reconcile(actual: float, expected: float, field: str) -> None:
    if not isclose(actual, expected, rel_tol=0, abs_tol=0.000001):
        raise ValueError(f"Unreconciled {field}")


def explain_trade(trade: ClosedTrade, meta: BacktestTradeEntryMeta) -> Row:
    """Decompose the actual fills. Never re-price the strategy or infer a counterfactual entry."""
    if (trade.position_id, trade.symbol, trade.side, trade.opened_at_utc) != (
        meta.position_id,
        meta.symbol,
        meta.side,
        meta.entry_bar_close_utc,
    ) or trade.closed_at_utc < trade.opened_at_utc:
        raise ValueError("Inconsistent trade and entry context")

    direction = 1 if trade.side == "LONG" else -1
    units = direction * trade.size_coins
    price = units * (trade.exit_price - trade.entry_price)
    slippage = units * (trade.entry_fill_price - trade.entry_price + trade.exit_price - trade.exit_fill_price)
    _reconcile(price - slippage, trade.gross_pnl_usd, "fills")
    _reconcile(trade.entry_fee_usd + trade.exit_fee_usd, trade.total_fee_usd, "fees")
    floor = max(0.0, -(trade.margin_locked_usd + trade.gross_pnl_usd - trade.exit_fee_usd))
    if trade.bankruptcy_capped != (floor > 0):
        raise ValueError("Inconsistent isolated margin floor")
    net = price - slippage - trade.total_fee_usd + trade.total_funding_usd + floor
    _reconcile(net, trade.realized_pnl_usd, "realized PnL")

    alignment = "neutral"
    if meta.entry_trend_bias_4h != "neutral":
        bullish = meta.entry_trend_bias_4h == "bullish"
        alignment = "aligned" if bullish == (direction == 1) else "opposed"
    loss_type = None
    if trade.realized_pnl_usd < 0:
        if price < 0:
            loss_type = "price_loss"
        elif price - slippage - trade.total_fee_usd + floor < 0:
            loss_type = "execution_flip"
        else:
            loss_type = "funding_flip"

    return {
        "symbol": trade.symbol,
        "side": trade.side,
        "opened_utc": trade.opened_at_utc.isoformat(),
        "closed_utc": trade.closed_at_utc.isoformat(),
        "hours": (trade.closed_at_utc - trade.opened_at_utc).total_seconds() / 3600,
        "regime_1h": meta.entry_regime_1h,
        "regime_4h": meta.entry_regime_4h,
        "bias_4h": meta.entry_trend_bias_4h,
        "alignment_4h": alignment,
        "entry_score": meta.entry_score,
        "entry_price": trade.entry_price,
        "exit_price": trade.exit_price,
        "entry_fill": trade.entry_fill_price,
        "exit_fill": trade.exit_fill_price,
        "quantity": trade.size_coins,
        "exit": trade.close_reason,
        "price_usd": price,
        "slippage_usd": slippage,
        "fees_usd": trade.total_fee_usd,
        "funding_usd": trade.total_funding_usd,
        "floor_usd": floor,
        "net_usd": trade.realized_pnl_usd,
        "loss_type": loss_type,
    }


def summarize(rows: list[Row]) -> Row:
    totals = {field: fsum(t[field] for t in rows) for field in _MONEY}
    return {
        **totals,
        "trades": len(rows),
        "losses": sum(t["net_usd"] < 0 for t in rows),
        "wins": sum(t["net_usd"] > 0 for t in rows),
        "negative_price_losses": sum(t["loss_type"] == "price_loss" for t in rows),
        "execution_flips": sum(t["loss_type"] == "execution_flip" for t in rows),
        "funding_flips": sum(t["loss_type"] == "funding_flip" for t in rows),
        "expectancy_usd": totals["net_usd"] / len(rows) if rows else None,
        "below_20_trades": len(rows) < 20,
    }


def _group(rows: list[Row], key: str) -> dict[str, Row]:
    groups = defaultdict(list)
    for row in rows:
        groups[row[key]].append(row)
    return {name: summarize(items) for name, items in sorted(groups.items())}


def _replay(dataset, symbols, profile, start, split, reference, prefix) -> Row:
    engine, window = benchmark.prepare_window(dataset, symbols, profile, start, split["end_ms"])
    report, trace = engine.run_detailed(window, symbols=symbols)
    metrics = report.overall
    benchmark.check_window(metrics, split)
    if reference is not None:
        actual = {
            prefix + "_trades": metrics.total_trades,
            prefix + "_return_pct": round(metrics.net_return_pct, 4),
        }
        if prefix == "oos":
            actual.update(
                oos_fees_usd=round(metrics.total_fees_usd, 4),
                oos_funding_usd=round(metrics.total_funding_usd, 4),
                oos_max_drawdown_pct=round(metrics.max_drawdown_pct, 4),
            )
        if any(reference.get(k) != v for k, v in actual.items()):
            raise ValueError(f"Replay differs from baseline for {profile} ({prefix})")

    rows = []
    seen = set()
    for trade in trace.all_trades:
        meta = trace.entry_meta_by_position_id.get(trade.position_id)
        if meta is None or trade.position_id in seen:
            raise ValueError("Missing or duplicate entry context")
        if not metrics.start_utc < trade.opened_at_utc <= trade.closed_at_utc <= metrics.end_utc:
            raise ValueError("Trade outside evaluation window")
        seen.add(trade.position_id)
        rows.append(explain_trade(trade, meta))
    if len(rows) != metrics.total_trades or len(rows) != len(trace.entry_meta_by_position_id):
        raise ValueError("Incomplete trade ledger")
    # Paper position IDs are random. Time and symbol order are stable across replays.
    rows.sort(key=lambda r: (r["opened_utc"], r["symbol"], r["side"], r["closed_utc"]))
    totals = summarize(rows)
    _reconcile(totals["net_usd"], report.final_equity_usd - report.initial_balance_usd, "equity")
    _reconcile(totals["fees_usd"], metrics.total_fees_usd, "total fees")
    _reconcile(totals["funding_usd"], metrics.total_funding_usd, "total funding")
    return {
        "return_pct": metrics.net_return_pct,
        "summary": totals,
        "by": {k: _group(rows, k) for k in ("side", "symbol", "regime_1h", "alignment_4h", "exit")},
        "trades": rows,
    }


def diagnose(dataset: Row, manifest: Row, baseline: Row) -> Row:
    validation, test = benchmark._checked_windows(dataset, manifest, None)
    symbols = manifest["symbols"]
    protocol = benchmark.evaluation_protocol(manifest)
    if (
        baseline.get("schema_version") != benchmark.M10_BASELINE_SCHEMA_VERSION
        or baseline.get("dataset_hash") != manifest["dataset_hash"]
        or baseline.get("dataset_id") != manifest["dataset_id"]
        or baseline.get("dataset_complete") is not True
        or baseline.get("paper_only") is not True
        or baseline.get("worker_activation_allowed") is not False
        or baseline.get("no_auto_promotion") is not True
        or baseline.get("symbols") != symbols
        or baseline.get("evaluation") != protocol
        or not benchmark._has_full_baseline(baseline)
    ):
        raise ValueError("Expected matching M10 v2 baseline, symbols, windows and costs")

    cases = []
    for row in baseline["profiles"]:
        cases.append((symbols, row["profile"], row))
    if len(symbols) > 1 and "BTC" in symbols:
        cases.append((["BTC"], "regime_filtered", None))

    results = []
    for scope, profile, reference in cases:
        case = {"symbols": scope, "profile": profile, "matches_baseline_scope": reference is not None}
        for name, start, prefix in (("validation", validation, "validation"), ("test", test, "oos")):
            case[name] = _replay(dataset, scope, profile, start, protocol[name], reference, prefix)
        results.append(case)
    return {
        "schema_version": SCHEMA,
        "dataset_id": manifest["dataset_id"],
        "dataset_hash": manifest["dataset_hash"],
        "evaluation": protocol,
        "cost_multiplier": 1,
        "cases": results,
        "paper_only": True,
        "no_auto_promotion": True,
        "worker_activation_allowed": False,
    }


def render_markdown(report: Row) -> str:
    def utc(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")

    lines = [
        "# M10.5 · Dari pergerakan harga ke hasil bersih",
        "",
        f"Dataset `{report['dataset_id']}` · simulasi historis · biaya standar M10 v2 · USD",
        "",
        "Setiap profil dan periode memakai portofolio tersendiri. Simulasi BTC saja dapat "
        "mengulang sinyal portofolio gabungan. Jangan menjumlahkan hasil antarsimulasi.",
        "Harga mengukur hasil pada harga acuan untuk transaksi yang benar-benar disimulasikan. "
        "Kurangi slippage dan biaya, lalu tambahkan funding bertanda serta koreksi batas margin. "
        "Perhitungan memakai presisi penuh sebelum pembulatan.",
        "",
    ]
    for name, label in (("test", "Uji akhir"), ("validation", "Validasi")):
        split = report["evaluation"][name]
        lines.extend(
            [
                f"## {label}",
                "",
                f"{utc(split['start_ms'])} hingga {utc(split['end_ms'] + 3_600_000)} UTC "
                f"({split['bars']} jam, batas akhir eksklusif).",
                "",
                "| Portofolio | Profil | Rugi / total | Harga | Slippage | Biaya | Funding | Koreksi | Bersih | Return |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for case in report["cases"]:
            row = case[name]["summary"]
            figures = " | ".join(f"{row[k]:.2f}" for k in _MONEY)
            lines.append(
                f"| {', '.join(case['symbols'])} | `{case['profile']}` | {row['losses']} / "
                f"{row['trades']} | {figures} | {case[name]['return_pct']:+.2f}% |"
            )
        lines.append("")

    lines.extend(
        [
            "## Rincian transaksi uji akhir",
            "",
            "Kolom rugi menunjukkan tahap pertama ketika hasil menjadi negatif untuk transaksi yang berakhir rugi. "
            "Eksekusi mencakup slippage dan biaya. Stop yang bergerak bisa mengunci laba. "
            "Keluar manual berarti posisi ditutup saat periode berakhir.",
            "",
            "Waktu masuk ditulis dalam UTC. Kondisi pasar dan arah tren memakai informasi saat masuk. "
            "Arah 4 jam yang sama di semua transaksi tidak dapat dipakai untuk menguji perbedaan antarkelompok.",
            "",
        ]
    )
    labels = {"price_loss": "Harga", "execution_flip": "Eksekusi", "funding_flip": "Funding", None: "—"}
    for case in report["cases"]:
        test = case["test"]
        s = test["summary"]
        lines.extend([f"### {', '.join(case['symbols'])} · `{case['profile']}`", ""])
        if not s["trades"]:
            lines.extend(["Tidak ada transaksi tertutup pada periode ini.", ""])
            continue
        lines.extend(
            [
                f"Dari {s['losses']} transaksi rugi, {s['negative_price_losses']} sudah rugi pada harga acuan, "
                f"{s['execution_flips']} berbalik rugi setelah eksekusi dan {s['funding_flips']} setelah funding.",
                "",
                "| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |",
                "| --- | ---: | ---: |",
            ]
        )
        for side in ("LONG", "SHORT"):
            cells = []
            for name in ("validation", "test"):
                group = case[name]["by"]["side"].get(side)
                cells.append(f"{group['trades']} / {group['net_usd']:+.2f}" if group else "—")
            lines.append(f"| {side} | {' | '.join(cells)} |")
        lines.extend(
            [
                "",
                "| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |",
                "| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |",
            ]
        )
        for t in test["trades"]:
            stamp = t["opened_utc"][:16].replace("T", " ")
            lines.append(
                f"| {stamp} | {t['symbol']} | {t['side']} | {t['regime_1h']} | {t['bias_4h']} | "
                f"{t['hours']:g} | {t['exit']} | {t['price_usd']:+.2f} | {t['net_usd']:+.2f} | "
                f"{labels[t['loss_type']]} |"
            )
        lines.append("")
    lines.extend(
        [
            "## Batas interpretasi",
            "",
            "Kelompok di bawah 20 transaksi belum memenuhi jumlah minimum M10. "
            "Rincian ini menjelaskan komponen laba rugi pada data yang sudah diperiksa. "
            "Uji hipotesis pada periode baru sebelum menarik kesimpulan tentang strategi. "
            "Tidak ada promosi ke worker atau pengiriman order.",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--out-md", type=Path, required=True)
    args = parser.parse_args(argv)
    paths = [args.dataset, args.baseline, args.out_json, args.out_md]
    if len({p.resolve() for p in paths}) != len(paths):
        parser.error("Input and output files must be distinct")
    manifest, dataset = load_and_verify_versioned_dataset(args.dataset)
    result = diagnose(dataset, manifest, json.loads(args.baseline.read_text(encoding="utf-8")))
    encoded = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
    markdown = render_markdown(result)
    for path, content in ((args.out_json, encoded), (args.out_md, markdown)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    print(f"M10_DIAGNOSTICS_OK dataset={result['dataset_id']} cases={len(result['cases'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
