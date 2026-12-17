"""Shared deterministic evaluation for manual and background alerts."""

import math
from typing import Any, Optional


def evaluate_rule_condition(
    condition: str,
    threshold: float,
    quote: dict[str, Any],
) -> tuple[bool, Optional[float], str]:
    cond = condition.strip().upper()
    sym = str(quote.get("symbol") or "").upper()
    if cond in ("PRICE_ABOVE", "PRICE_BELOW"):
        val = quote.get("mark_price")
        if val is None or not math.isfinite(float(val)):
            return False, None, ""
        obs = float(val)
        matched = (obs >= threshold) if cond == "PRICE_ABOVE" else (obs <= threshold)
        op = ">=" if cond == "PRICE_ABOVE" else "<="
        return matched, obs, f"{sym} mark ${obs:,.4f} {op} ${threshold:,.4f}"

    if cond in ("FUNDING_APR_ABOVE", "FUNDING_APR_BELOW"):
        val = quote.get("funding_rate_annualized_pct")
        if val is None or not math.isfinite(float(val)):
            return False, None, ""
        obs = float(val)
        matched = (obs >= threshold) if cond == "FUNDING_APR_ABOVE" else (obs <= threshold)
        op = ">=" if cond == "FUNDING_APR_ABOVE" else "<="
        return matched, obs, f"{sym} funding APR {obs:+.2f}% {op} {threshold:+.2f}%"

    if cond in ("CHANGE_24H_ABOVE", "CHANGE_24H_BELOW"):
        val = quote.get("change_24h_pct")
        if val is None or not math.isfinite(float(val)):
            return False, None, ""
        obs = float(val)
        matched = (obs >= threshold) if cond == "CHANGE_24H_ABOVE" else (obs <= threshold)
        op = ">=" if cond == "CHANGE_24H_ABOVE" else "<="
        return matched, obs, f"{sym} 24h chg {obs:+.2f}% {op} {threshold:+.2f}%"

    return False, None, ""
