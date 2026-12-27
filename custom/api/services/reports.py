"""Read the versioned research artifacts independently of the job queue."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from custom.engine.copilot import evaluate_graduation_gate
from custom.engine.models import BacktestReport
from custom.logging import get_logger

logger = get_logger(__name__)


_REPORTS_DIR = Path(__file__).resolve().parents[2] / "reports"


def load_real_research_report() -> dict[str, Any]:
    report_path = _REPORTS_DIR / "walk_forward_ranging_180d.json"
    if not report_path.exists():
        return {
            "report_id": "walk_forward_ranging_180d",
            "available": False,
            "note": "Laporan walk_forward_ranging_180d.json belum ditemukan di custom/reports/.",
            "graduation_gate": {
                "passed": 0,
                "total": 6,
                "live_execution_unlocked": False,
                "ready_for_controlled_auto": False,
                "verdict": "UNAVAILABLE — PAPER ONLY",
                "checks": [],
            },
            "summary": None,
        }

    raw = json.loads(report_path.read_text(encoding="utf-8"))
    primary = raw.get("primary_walk_forward_60_40") or {}
    profiles = primary.get("profiles") or {}
    rf = profiles.get("regime_filtered")
    bl = profiles.get("baseline_legacy") or {}
    if not isinstance(rf, dict):
        return {
            "report_id": "walk_forward_ranging_180d",
            "available": False,
            "note": "Struktur primary_walk_forward_60_40.profiles.regime_filtered tidak ditemukan.",
            "graduation_gate": {
                "passed": 0,
                "total": 6,
                "live_execution_unlocked": False,
                "ready_for_controlled_auto": False,
                "verdict": "UNAVAILABLE — PAPER ONLY",
                "checks": [],
            },
            "summary": None,
        }

    meta = raw.get("metadata") or {}
    prov = raw.get("dataset_provenance") or {}
    rf_oos_raw = rf.get("out_of_sample") or {}
    bl_oos_raw = bl.get("out_of_sample") or {}
    bt_report = BacktestReport.model_validate(rf)
    gate = evaluate_graduation_gate(bt_report)
    passed_count = sum(1 for c in gate.checks if c.passed)
    regime_pct = ((raw.get("regime_exposure_and_blocks") or {}).get("portfolio_overall") or {}).get(
        "bar_regime_pct"
    ) or {}

    rf_is_raw = rf.get("in_sample") or {}
    rf_all_raw = rf.get("overall") or {}
    bl_is_raw = bl.get("in_sample") or {}
    bl_all_raw = bl.get("overall") or {}
    trade_breakdown = raw.get("trade_regime_breakdown") or {}
    multi_fold = raw.get("multi_fold_walk_forward") or {}

    return {
        "report_id": "walk_forward_ranging_180d",
        "available": True,
        "generated_at_utc": meta.get("generated_at_utc"),
        "note": (
            "Sumber nyata: custom/reports/walk_forward_ranging_180d.json "
            "(benchmark jujur 1h+4h 202.71 hari, OOS negatif, sistem tetap PAPER ONLY)."
        ),
        "graduation_gate": {
            "passed": passed_count,
            "total": len(gate.checks),
            "live_execution_unlocked": False,
            "ready_for_controlled_auto": gate.ready_for_controlled_auto,
            "verdict": gate.verdict_summary,
            "checks": [c.model_dump(mode="json") for c in gate.checks],
        },
        "summary": {
            "symbols": meta.get("symbols", ["BTC", "ETH", "SOL"]),
            "evaluation_bars_1h": prov.get("eval_bars_common_aligned"),
            "evaluation_days": prov.get("eval_days_span"),
            "ranging_share_pct": regime_pct.get("ranging"),
            "trending_share_pct": regime_pct.get("trending"),
            "volatile_chop_share_pct": regime_pct.get("volatile_chop"),
            "regime_filtered_is": {
                "net_return_pct": rf_is_raw.get("net_return_pct"),
                "profit_factor": rf_is_raw.get("profit_factor"),
                "expectancy_usd": rf_is_raw.get("expectancy_usd"),
                "max_drawdown_pct": rf_is_raw.get("max_drawdown_pct"),
                "total_trades": rf_is_raw.get("total_trades"),
                "buy_and_hold_return_pct": rf_is_raw.get("buy_and_hold_return_pct"),
            },
            "regime_filtered_oos": {
                "net_return_pct": rf_oos_raw.get("net_return_pct"),
                "profit_factor": rf_oos_raw.get("profit_factor"),
                "expectancy_usd": rf_oos_raw.get("expectancy_usd"),
                "max_drawdown_pct": rf_oos_raw.get("max_drawdown_pct"),
                "total_trades": rf_oos_raw.get("total_trades"),
                "buy_and_hold_return_pct": rf_oos_raw.get("buy_and_hold_return_pct"),
            },
            "regime_filtered_overall": {
                "net_return_pct": rf_all_raw.get("net_return_pct"),
                "profit_factor": rf_all_raw.get("profit_factor"),
                "max_drawdown_pct": rf_all_raw.get("max_drawdown_pct"),
                "total_trades": rf_all_raw.get("total_trades"),
                "buy_and_hold_return_pct": rf_all_raw.get("buy_and_hold_return_pct"),
            },
            "baseline_legacy_is": {
                "net_return_pct": bl_is_raw.get("net_return_pct"),
                "profit_factor": bl_is_raw.get("profit_factor"),
                "max_drawdown_pct": bl_is_raw.get("max_drawdown_pct"),
                "total_trades": bl_is_raw.get("total_trades"),
            },
            "baseline_legacy_oos": {
                "net_return_pct": bl_oos_raw.get("net_return_pct"),
                "profit_factor": bl_oos_raw.get("profit_factor"),
                "max_drawdown_pct": bl_oos_raw.get("max_drawdown_pct"),
                "total_trades": bl_oos_raw.get("total_trades"),
            },
            "baseline_legacy_overall": {
                "net_return_pct": bl_all_raw.get("net_return_pct"),
                "profit_factor": bl_all_raw.get("profit_factor"),
                "max_drawdown_pct": bl_all_raw.get("max_drawdown_pct"),
                "total_trades": bl_all_raw.get("total_trades"),
            },
        },
        "trade_regime_breakdown": trade_breakdown,
        "multi_fold": multi_fold,
        "strategy_lab_v2": _load_strategy_lab_v2_summary(),
    }


def _load_strategy_lab_v2_summary() -> Optional[dict[str, Any]]:
    lab_path = _REPORTS_DIR / "strategy_research_v2_180d.json"
    if not lab_path.exists():
        return None
    try:
        raw = json.loads(lab_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to parse strategy_research_v2_180d.json: %s", exc)
        return None

    meta = raw.get("metadata") or {}
    prov = raw.get("dataset_provenance") or {}
    profiles_raw = raw.get("profiles") or {}
    multi_fold_raw = raw.get("multi_fold") or {}

    profiles_out: list[dict[str, Any]] = []
    for prof_name in meta.get("profiles_evaluated") or list(profiles_raw.keys()):
        card = profiles_raw.get(prof_name)
        if not isinstance(card, dict):
            continue
        bt = card.get("backtest_report") or {}
        gate = card.get("graduation_gate") or {}
        trb_overall = (card.get("trade_regime_breakdown") or {}).get("overall") or {}
        profiles_out.append(
            {
                "profile": prof_name,
                "trailing_stop_enabled": bool(card.get("trailing_stop_enabled", False)),
                "graduation_passed_count": int(card.get("graduation_passed_count", 0)),
                "graduation_total_checks": int(card.get("graduation_total_checks", 6)),
                "ready_for_controlled_auto": bool(gate.get("ready_for_controlled_auto", False)),
                "live_execution_unlocked": False,
                "graduation_verdict": gate.get("verdict_summary", ""),
                "graduation_checks": gate.get("checks") or [],
                "in_sample": bt.get("in_sample") or {},
                "out_of_sample": bt.get("out_of_sample") or {},
                "overall": bt.get("overall") or {},
                "trade_regime_overall": trb_overall,
            }
        )

    multi_fold_summaries: dict[str, Any] = {}
    for scheme in ("anchored_expanding", "rolling_window"):
        suite = multi_fold_raw.get(scheme)
        if isinstance(suite, dict):
            multi_fold_summaries[scheme] = {
                "total_folds": len(suite.get("folds") or []),
                "profile_summaries": suite.get("profile_summaries") or {},
            }

    return {
        "report_id": "strategy_research_v2_180d",
        "generated_at_utc": meta.get("generated_at_utc"),
        "symbols": meta.get("symbols") or ["BTC", "ETH", "SOL"],
        "evaluation_days": prov.get("eval_days_span"),
        "evaluation_bars_1h": prov.get("eval_bars_common_aligned"),
        "oos_parameter_tuning_performed": bool(meta.get("oos_parameter_tuning_performed", False)),
        "hypothesis_pre_commitment": meta.get("hypothesis_pre_commitment", ""),
        "buy_and_hold": raw.get("buy_and_hold") or {},
        "regime_distribution_overall": raw.get("regime_distribution_overall") or {},
        "verdict": raw.get("verdict") or {},
        "profiles": profiles_out,
        "multi_fold_summaries": multi_fold_summaries,
        "limitations_and_disclosures": raw.get("limitations_and_disclosures") or [],
    }
