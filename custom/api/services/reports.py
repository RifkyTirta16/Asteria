"""Read the versioned research artifacts independently of the job queue."""

from __future__ import annotations

import json
from pathlib import Path
import re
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
        "m10_suite": _load_m10_suite_summary(),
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


_M10_WINDOWS: tuple[dict[str, str], ...] = (
    {
        "window_id": "recent_90d",
        "label": "Window A · 90 Hari Terbaru",
        "audit_file": "m10_audit_90d.json",
        "hypotheses_file": "m10_hypotheses_recent90d.json",
        "diagnostics_file": "m10_diagnostics_90d.md",
    },
    {
        "window_id": "prior_90d",
        "label": "Window B · 90 Hari Sebelumnya (Unseen)",
        "audit_file": "m10_audit_prior90d.json",
        "hypotheses_file": "m10_hypotheses_prior90d.json",
        "diagnostics_file": "m10_diagnostics_prior90d.md",
    },
)

_M10_LOSS_STAGE_MAP: dict[str, str] = {
    "Harga": "price_loss",
    "Eksekusi": "execution_flip",
    "Funding": "funding_flip",
}

_M10_SIDE_CELL_RE = re.compile(r"^(\d+)\s*/\s*([+-]?\d+(?:\.\d+)?)$")
_M10_LOSS_SUMMARY_RE = re.compile(
    r"^Dari\s+(\d+)\s+transaksi rugi,\s+(\d+)\s+sudah rugi pada harga acuan,\s+"
    r"(\d+)\s+berbalik rugi setelah eksekusi dan\s+(\d+)\s+setelah funding\.$"
)
_M10_CASE_HEADING_RE = re.compile(r"^###\s+(.+?)\s+·\s+`([^`]+)`$")
_M10_DATASET_RE = re.compile(r"^Dataset\s+`([^`]+)`")


def _parse_side_cell(cell: str) -> Optional[dict[str, Any]]:
    cleaned = cell.strip()
    if cleaned in {"", "—", "-"}:
        return None
    match = _M10_SIDE_CELL_RE.match(cleaned)
    if not match:
        raise ValueError(f"Unrecognized M10.5 side metric cell: {cell!r}")
    return {"trades": int(match.group(1)), "net_usd": float(match.group(2))}


def _parse_summary_table_row(line: str) -> dict[str, Any]:
    cols = [part.strip() for part in line.strip().strip("|").split("|")]
    if len(cols) != 10:
        raise ValueError(f"Expected 10 columns in M10.5 summary row, got {len(cols)}")
    ratio_match = re.match(r"^(\d+)\s*/\s*(\d+)$", cols[2])
    if not ratio_match:
        raise ValueError(f"Unrecognized M10.5 losses/trades cell: {cols[2]!r}")
    return {
        "portfolio": cols[0],
        "profile": cols[1].strip("`"),
        "losses": int(ratio_match.group(1)),
        "trades": int(ratio_match.group(2)),
        "price_usd": float(cols[3]),
        "slippage_usd": float(cols[4]),
        "fees_usd": float(cols[5]),
        "funding_usd": float(cols[6]),
        "floor_usd": float(cols[7]),
        "net_usd": float(cols[8]),
        "return_pct": float(cols[9].rstrip("%")),
    }


def _parse_trade_row(line: str) -> dict[str, Any]:
    cols = [part.strip() for part in line.strip().strip("|").split("|")]
    if len(cols) != 10:
        raise ValueError(f"Expected 10 columns in M10.5 trade row, got {len(cols)}")
    raw_stage = cols[9]
    if raw_stage in {"—", "-", ""}:
        loss_stage = None
    else:
        loss_stage = _M10_LOSS_STAGE_MAP.get(raw_stage, raw_stage)
    return {
        "opened_utc": cols[0],
        "symbol": cols[1],
        "side": cols[2],
        "regime_1h": cols[3],
        "bias_4h": cols[4],
        "hours": float(cols[5]),
        "exit": cols[6],
        "price_usd": float(cols[7]),
        "net_usd": float(cols[8]),
        "loss_stage": loss_stage,
    }


def _parse_m10_diagnostics_markdown(path: Path) -> Optional[dict[str, Any]]:
    if not path.exists():
        return None
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
        dataset_id: Optional[str] = None
        section = ""
        table_kind = ""
        test_window_label: Optional[str] = None
        validation_window_label: Optional[str] = None
        test_summary: list[dict[str, Any]] = []
        validation_summary: list[dict[str, Any]] = []
        cases: list[dict[str, Any]] = []
        current_case: Optional[dict[str, Any]] = None

        for line in lines:
            if not line:
                continue
            if dataset_id is None:
                ds_match = _M10_DATASET_RE.match(line)
                if ds_match:
                    dataset_id = ds_match.group(1)
                    continue

            if line == "## Uji akhir":
                section = "test"
                table_kind = "summary"
                current_case = None
                continue
            if line == "## Validasi":
                section = "validation"
                table_kind = "summary"
                current_case = None
                continue
            if line == "## Rincian transaksi uji akhir":
                section = "details"
                table_kind = ""
                current_case = None
                continue
            if line.startswith("## "):
                section = "other"
                table_kind = ""
                current_case = None
                continue

            if section in {"test", "validation"}:
                if line.startswith("|"):
                    if line.startswith("| Portofolio") or line.startswith("| ---"):
                        continue
                    row = _parse_summary_table_row(line)
                    if section == "test":
                        test_summary.append(row)
                    else:
                        validation_summary.append(row)
                elif section == "test" and test_window_label is None and "UTC" in line:
                    test_window_label = line
                elif section == "validation" and validation_window_label is None and "UTC" in line:
                    validation_window_label = line
                continue

            if section == "details":
                case_match = _M10_CASE_HEADING_RE.match(line)
                if case_match:
                    current_case = {
                        "portfolio": case_match.group(1),
                        "profile": case_match.group(2),
                        "losses": 0,
                        "negative_price_losses": 0,
                        "execution_flips": 0,
                        "funding_flips": 0,
                        "sides": {},
                        "trades": [],
                    }
                    cases.append(current_case)
                    table_kind = ""
                    continue
                if current_case is None:
                    continue
                if line == "Tidak ada transaksi tertutup pada periode ini.":
                    table_kind = ""
                    continue
                summary_match = _M10_LOSS_SUMMARY_RE.match(line)
                if summary_match:
                    current_case["losses"] = int(summary_match.group(1))
                    current_case["negative_price_losses"] = int(summary_match.group(2))
                    current_case["execution_flips"] = int(summary_match.group(3))
                    current_case["funding_flips"] = int(summary_match.group(4))
                    continue
                if line.startswith("| Arah |"):
                    table_kind = "sides"
                    continue
                if line.startswith("| Masuk UTC |"):
                    table_kind = "trades"
                    continue
                if line.startswith("| ---"):
                    continue
                if line.startswith("|"):
                    if table_kind == "sides":
                        cols = [part.strip() for part in line.strip().strip("|").split("|")]
                        if len(cols) != 3:
                            raise ValueError(f"Expected 3 columns in M10.5 side row, got {len(cols)}")
                        side_key = cols[0].upper()
                        current_case["sides"][side_key] = {
                            "validation": _parse_side_cell(cols[1]),
                            "test": _parse_side_cell(cols[2]),
                        }
                    elif table_kind == "trades":
                        current_case["trades"].append(_parse_trade_row(line))

        if not dataset_id:
            logger.warning("Missing dataset_id header in %s", path.name)
            return None

        return {
            "dataset_id": dataset_id,
            "test_window_label": test_window_label,
            "validation_window_label": validation_window_label,
            "test_summary": test_summary,
            "validation_summary": validation_summary,
            "cases": cases,
        }
    except (OSError, ValueError) as exc:
        logger.warning("Failed to parse M10.5 diagnostics report %s: %s", path.name, exc)
        return None


def _load_m10_suite_summary() -> Optional[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    for desc in _M10_WINDOWS:
        audit_path = _REPORTS_DIR / desc["audit_file"]
        if not audit_path.exists():
            continue
        try:
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to parse %s: %s", desc["audit_file"], exc)
            continue
        if not isinstance(audit, dict) or not audit.get("dataset_id") or not audit.get("dataset_hash"):
            continue

        hypotheses_block: Optional[dict[str, Any]] = None
        hyp_path = _REPORTS_DIR / desc["hypotheses_file"]
        if hyp_path.exists():
            try:
                raw_hyp = json.loads(hyp_path.read_text(encoding="utf-8"))
                if (
                    isinstance(raw_hyp, dict)
                    and raw_hyp.get("dataset_hash") == audit.get("dataset_hash")
                ):
                    hypotheses_block = {
                        "schema_version": raw_hyp.get("schema_version"),
                        "baseline_best_oos_profile": raw_hyp.get("baseline_best_oos_profile"),
                        "baseline_best_oos_return_pct": raw_hyp.get("baseline_best_oos_return_pct"),
                        "best_hypothesis": raw_hyp.get("best_hypothesis"),
                        "best_hypothesis_oos_return_pct": raw_hyp.get("best_hypothesis_oos_return_pct"),
                        "hypotheses": raw_hyp.get("hypotheses") or [],
                        "paper_only": True,
                        "no_auto_promotion": True,
                        "worker_activation_allowed": False,
                    }
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("Failed to parse %s: %s", desc["hypotheses_file"], exc)

        diagnostics_block = _parse_m10_diagnostics_markdown(_REPORTS_DIR / desc["diagnostics_file"])
        if diagnostics_block and diagnostics_block.get("dataset_id") != audit.get("dataset_id"):
            logger.warning(
                "Dataset mismatch in %s (%s != %s)",
                desc["diagnostics_file"],
                diagnostics_block.get("dataset_id"),
                audit.get("dataset_id"),
            )
            diagnostics_block = None

        windows.append(
            {
                "window_id": desc["window_id"],
                "label": desc["label"],
                "schema_version": audit.get("schema_version"),
                "dataset_id": audit.get("dataset_id"),
                "dataset_hash": audit.get("dataset_hash"),
                "dataset_complete": bool(audit.get("dataset_complete", False)),
                "symbols": audit.get("symbols") or ["BTC", "ETH", "SOL"],
                "train_ratio": audit.get("train_ratio"),
                "paper_only": True,
                "no_auto_promotion": True,
                "worker_activation_allowed": False,
                "budget_approved_usd": float(audit.get("budget_approved_usd", 0.0)),
                "evaluation": audit.get("evaluation") or {},
                "best_oos_profile": audit.get("best_oos_profile"),
                "best_oos_return_pct": audit.get("best_oos_return_pct"),
                "profiles": audit.get("profiles") or [],
                "hypotheses": hypotheses_block,
                "diagnostics": diagnostics_block,
            }
        )

    if not windows:
        return None

    return {
        "schema_version": "m10_research_suite_v1",
        "paper_only": True,
        "no_auto_promotion": True,
        "worker_activation_allowed": False,
        "budget_approved_usd": 0.0,
        "min_sample_trades": 20,
        "windows": windows,
    }
