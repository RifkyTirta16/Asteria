"""Reconcile all M11 votes with a fresh M10 replay. This stage never calls a model."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from math import fsum
from statistics import median

from custom.research import m11_local as local

CONTROL = "no_ai"


def replay(window, approvals, multiplier=1):
    """Keep the same scheduled entries. Recompute cash, risk, sizes, fees and exits on each path."""
    schedule = {s.close_utc: s for s in window.setups}
    if not approvals <= schedule.keys():
        raise ValueError("Review outside control cohort")

    def review(setup):
        if setup.close_utc in approvals and schedule[setup.close_utc] == setup:
            return "APPROVE"
        return "HOLD"

    metrics, trace = window.run(review, multiplier)
    executed = {t.opened_at_utc.isoformat(): t for t in trace.all_trades}
    if not executed.keys() <= approvals or len(executed) != metrics["trades"]:
        raise ValueError("Unexpected paper trade")
    if multiplier == 1 and approvals == schedule.keys() and metrics != window.control:
        raise ValueError("Unfiltered replay drifted from control")
    return metrics, executed


def journal_summary(rows):
    """After-close attribution only. Held outcomes are from the no-AI ledger."""
    losses = [r for r in rows if r["baseline_net_usd"] < 0]
    winners = [r for r in rows if r["baseline_net_usd"] > 0]

    def held(group):
        return [r for r in group if r["decision"] == "HOLD"]

    groups = defaultdict(list)
    for r in rows:
        groups[(r["side"], r["regime_1h"])].append(r)
    return {
        "avoided_losses": len(held(losses)),
        "missed_winners": len(held(winners)),
        "avoided_loss_usd_at_control_size": round(-fsum(r["baseline_net_usd"] for r in held(losses)), 2),
        "missed_profit_usd_at_control_size": round(fsum(r["baseline_net_usd"] for r in held(winners)), 2),
        "blocked_after_approval": sum(r["decision"] == "APPROVE" and not r["executed"] for r in rows),
        "by_context": [
            {
                "side": key[0],
                "regime_1h": key[1],
                "opportunities": len(group),
                "held": len(held(group)),
                "trades": sum(r["executed"] for r in group),
                "losses": sum((r["executed_net_usd"] or 0) < 0 for r in group),
                "net_usd": round(fsum(r["executed_net_usd"] or 0 for r in group), 2),
            }
            for key, group in sorted(groups.items())
        ],
    }


def evaluate(windows, votes=None):
    # A missing answer can never silently become an approval.
    periods = []
    journal = []
    for w in windows:
        decisions = [None if votes is None else votes[s["id"]] for s in w.signals]
        mask = {
            setup.close_utc
            for setup, vote in zip(w.setups, decisions, strict=True)
            if votes is None or local.action(vote["answer"]) == "APPROVE"
        }
        metrics, executed = replay(w, mask)
        stress, _ = replay(w, mask, 2)
        periods.append(
            {
                "dataset": w.manifest["dataset_id"],
                "standard": metrics,
                "stress_2x": stress,
            }
        )
        for s, outcome, vote in zip(w.signals, w.outcomes, decisions, strict=True):
            trade = executed.get(outcome["opened_utc"])
            journal.append(
                {
                    "id": s["id"],
                    "side": outcome["side"],
                    "regime_1h": outcome["regime_1h"],
                    "review": vote["answer"] if vote else None,
                    "decision": local.action(vote["answer"]) if vote else "CONTROL",
                    "baseline_net_usd": outcome["net_usd"],
                    "baseline_exit": outcome["exit"],
                    "baseline_loss_type": outcome["loss_type"],
                    "executed": trade is not None,
                    "executed_net_usd": trade.realized_pnl_usd if trade else None,
                    "executed_exit": trade.close_reason if trade else None,
                }
            )
    return {
        "periods": periods,
        "trades": sum(p["standard"]["trades"] for p in periods),
        "wins": sum(p["standard"]["wins"] for p in periods),
        "losses": sum(p["standard"]["losses"] for p in periods),
        "net_usd": round(fsum(p["standard"]["net_usd"] for p in periods), 2),
        "mean_return_pct": round(fsum(p["standard"]["return_pct"] for p in periods) / len(periods), 4),
        "stress_net_usd": round(fsum(p["stress_2x"]["net_usd"] for p in periods), 2),
        "worst_window_dd_pct": round(max(p["standard"]["max_drawdown_pct"] for p in periods), 4),
        "learning": journal_summary(journal),
        "journal": journal,
    }


def _utc(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def compare(windows, signals, reviews):
    if [s for w in windows for s in w.signals] != signals:
        raise ValueError("Signal cohort mismatch")
    results = {CONTROL: evaluate(windows)}
    results[CONTROL]["status"] = "CONTROL"
    observations = {}
    all_votes = {}
    for model in local.MODELS:
        path = reviews / local.filename(model)
        if not path.is_file():
            results[model] = {"status": "MISSING"}
            continue
        record = local.read_json(path.read_text(encoding="utf-8"))
        complete = local.validate(record, model, signals)
        valid = [v for v in record["votes"] if "error" not in v["answer"]]
        all_votes[model] = {v["id"]: v for v in valid}
        observations[model] = {
            "digest": record["digest"],
            "ollama": record["ollama"],
            "runtime_options": record.get("runtime_options", {}),
            "text_gguf": record.get("text_gguf"),
            "valid": len(valid),
            "errors": len(record["votes"]) - len(valid),
            "skipped": len(signals) - len(record["votes"]),
            "preload_seconds": record.get("load_seconds"),
            "first_seconds": record["votes"][0]["seconds"],
            "steady_median_seconds": round(median(v["seconds"] for v in valid[1:]), 3)
            if len(valid) > 1
            else None,
            "median_seconds": round(median(v["seconds"] for v in valid), 3) if valid else None,
            "total_seconds": round(fsum(v["seconds"] for v in record["votes"]), 3),
        }
        if not complete:
            results[model] = {"status": "INCOMPLETE"}
            continue
        score = evaluate(windows, all_votes[model])
        score["status"] = "NO_TRADES" if not score["trades"] else "EXPERIMENT"
        score["delta_usd"] = round(
            fsum(
                p["standard"]["net_usd"] - w.control["net_usd"]
                for p, w in zip(score["periods"], windows, strict=True)
            ),
            2,
        )
        score["better_windows"] = sum(
            p["standard"]["net_usd"] > w.control["net_usd"]
            for p, w in zip(score["periods"], windows, strict=True)
        )
        results[model] = score
    # A timeout is not a trading decision. In a separate paired analysis include
    # only entire periods with a valid vote on every signal from every model.
    common = [
        w
        for w in windows
        if w.signals and all(s["id"] in all_votes.get(model, {}) for model in local.MODELS for s in w.signals)
    ]
    paired = None
    if common and len(common) < len(windows):
        paired = {
            "datasets": [w.manifest["dataset_id"] for w in common],
            "signals": sum(len(w.signals) for w in common),
            "results": {
                CONTROL: evaluate(common),
                **{model: evaluate(common, all_votes[model]) for model in local.MODELS},
            },
        }
    return {
        "schema": "m11_local_ai_v1",
        "common_complete_windows": paired,
        "paper_only": True,
        "no_auto_promotion": True,
        "worker_activation_allowed": False,
        "profile": windows[0].profile,
        "protocol": local.protocol(),
        "signals_hash": local.fingerprint(signals),
        "signals": len(signals),
        "windows": [
            {
                "dataset": w.manifest["dataset_id"],
                "hash": w.manifest["dataset_hash"],
                "start": _utc(w.split["start_ms"]),
                "end_exclusive": _utc(w.split["end_ms"] + 3600000),
                "bars": w.split["bars"],
                "signals": len(w.signals),
            }
            for w in windows
        ],
        "observations": observations,
        "results": results,
    }


def render(data):
    scores = data["results"]
    lines = [
        "# M11 · Uji AI lokal pada sinyal BTC 1 jam",
        "",
        f"Sebanyak {data['signals']} usulan pada {len(data['windows'])} periode terpisah. "
        "Modal simulasi diulang dari USD 10.000 per periode. Hasil bersih dijumlahkan dalam USD. "
        "Penurunan maksimum diambil dari periode terburuk tiap baris.",
        "",
        "| Model | Transaksi | Untung | Rugi | Bersih USD | Selisih USD | Imbal hasil rata-rata | Penurunan maksimum | Biaya 2× USD |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for model, row in scores.items():
        if "periods" not in row:
            lines.append(f"| {model} | {row['status']} | — | — | — | — | — | — | — |")
            continue
        name = "Tanpa AI" if model == CONTROL else model
        delta = f"{row['delta_usd']:+.2f}" if model != CONTROL else "—"
        lines.append(
            f"| {name} | {row['trades']} | {row['wins']} | {row['losses']} | {row['net_usd']:+.2f} | "
            f"{delta} | {row['mean_return_pct']:+.2f}% | {row['worst_window_dd_pct']:.2f}% | "
            f"{row['stress_net_usd']:+.2f} |"
        )
    lines += [
        "",
        "## Hasil tiap periode",
        "",
        "| Mulai UTC | Sinyal | " + " | ".join("Tanpa AI" if m == CONTROL else m for m in scores) + " |",
        "| --- | ---: |" + " ---: |" * len(scores),
    ]
    for i, window in enumerate(data["windows"]):
        cells = [
            f"{s['periods'][i]['standard']['net_usd']:+.2f}" if "periods" in s else "—"
            for s in scores.values()
        ]
        lines.append(f"| {window['start'][:10]} | {window['signals']} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Jurnal penyaringan",
        "",
        "| Model | Jawaban valid | Median detik | Rugi dihindari | Untung terlewat | Periode di atas acuan |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for model, obs in data["observations"].items():
        row = scores[model]
        stats = row.get("learning", {})
        lines.append(
            f"| {model} | {obs['valid']}/{data['signals']} | {obs['median_seconds'] or '—'} | "
            f"{stats.get('avoided_losses', '—')} | {stats.get('missed_winners', '—')} | "
            f"{row.get('better_windows', '—')} |"
        )
    paired = data["common_complete_windows"]
    if paired:
        lines += [
            "",
            "## Periode yang diselesaikan semua model",
            "",
            f"Hanya periode utuh dengan jawaban lengkap dari ketiga model. "
            f"Jumlah sinyal {paired['signals']} pada " + ", ".join(paired["datasets"]) + ". "
            "Sampel ini merupakan bagian dari data di atas. Jangan menjumlahkannya lagi.",
            "",
            "| Model | Transaksi | Untung | Rugi | Bersih USD | Biaya 2× USD |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for model, row in paired["results"].items():
            name = "Tanpa AI" if model == CONTROL else model
            lines.append(
                f"| {name} | {row['trades']} | {row['wins']} | {row['losses']} | "
                f"{row['net_usd']:+.2f} | {row['stress_net_usd']:+.2f} |"
            )
    lines += [
        "",
        "Rugi yang dihindari dan untung yang terlewat dihitung dari transaksi acuan yang ditahan AI. "
        "Setiap portofolio menghitung ulang kas, batas risiko, ukuran posisi dan biaya. "
        "Skenario biaya 2× menggandakan fee dan slippage pada jadwal sinyal dan jawaban yang sama.",
        "",
        "Periode historis ini sudah pernah dianalisis. Hasilnya bersifat eksploratif. "
        "Baris tanpa transaksi berarti seluruh peluang dilewati. Tidak ada promosi otomatis atau order riil.",
    ]
    return "\n".join(lines) + "\n"


def report(windows, signals, reviews, out):
    result = compare(windows, signals, reviews)
    local.save(out.with_suffix(".json"), result)
    out.with_suffix(".md").write_text(render(result), encoding="utf-8")
    return 0 if all("periods" in r for r in result["results"].values()) else 2
