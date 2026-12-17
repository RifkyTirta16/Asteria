"""Multi-Agent Crypto Futures Analysis Orchestrator (Analyst + Bear Skeptic).

Features:
- Loads FinceptTerminal-compatible JSON agent definitions from `custom/configs/`.
- Supports BYOK LLM providers over `httpx` (Gemini, OpenAI, DeepSeek, Ollama)
  with zero heavy vendor SDK dependencies.
- Transparently falls back to a quantitative deterministic rule-based engine
  when `mode="deterministic"`, when no LLM API key is configured in `mode="auto"`,
  or when an explicit LLM request fails (with `allow_fallback=True`).
- NEVER swallows LLM/provider errors silently: every fallback reason or error
  is recorded verbatim in `DebateResult.notes`.
- NEVER fabricates market prices or emits "confidence %" theater.
"""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import Any, Literal, Optional

import httpx

from custom.data.schemas import MarketWhaleSnapshot, PerpMarketData, TimeframeIndicators
from custom.engine.models import (
    AgentOpinion,
    DebateResult,
    RiskConfig,
    StrategyProfileLiteral,
    TradeProposal,
)

DEFAULT_CONFIGS_DIR = Path(__file__).resolve().parent.parent / "configs"
ANALYST_CONFIG_FILENAME = "crypto_futures_analyst.json"
SKEPTIC_CONFIG_FILENAME = "bear_skeptic_agent.json"
SUPPORTED_MODES = frozenset({"auto", "deterministic", "gemini", "openai", "deepseek", "ollama"})
SUPPORTED_STRATEGY_PROFILES = frozenset(
    {"regime_filtered", "baseline_legacy", "range_mean_reversion", "structural_trend_v2"}
)
DEFAULT_CLOUD_TIMEOUT_SECONDS = 30.0
DEFAULT_OLLAMA_TIMEOUT_SECONDS = 180.0
DEFAULT_OLLAMA_NUM_PREDICT = 512

# Quantitative thresholds for deterministic Analyst + Bear Skeptic rules
_FUNDING_CAUTION_HOURLY = 0.0002   # 0.02%/hr (~175% APR)
_FUNDING_EXTREME_HOURLY = 0.0005   # 0.05%/hr (~438% APR)
_SPREAD_CAUTION_BPS = 15.0
_SPREAD_VETO_BPS = 40.0
_ATR_PCT_CAUTION = 4.0
_ATR_PCT_VETO = 8.0
_WHALE_MIN_TOTAL_USD = 250_000.0
_WHALE_CAUTION_DIFF_USD = 250_000.0
_WHALE_VETO_DIFF_USD = 2_000_000.0
_DEFAULT_RR_TARGET_MULTIPLIER = 2.2

# --- Range Mean Reversion (range_mean_reversion) strategy thresholds ---
# Active ONLY in ranging regime (ADX_14 < 18 AND ER_20 < 0.20 on 1h).
# Fades price extended from EMA-20; target = EMA-20 (mean reversion).
_RMR_ADX_MAX = 18.0
_RMR_ER_MAX = 0.20
_RMR_ENTRY_EXTENSION_ATR = 1.5      # price must be >= 1.5x ATR from EMA-20 to enter
_RMR_STOP_ATR = 2.0                 # stop distance = 2.0x ATR
_RMR_MIN_RR = 2.0                   # minimum reward:risk
_RMR_MAX_HOLD_BARS = 24             # time exit after 24 bars if not hit SL/TP
_RMR_NO_TRADE_ZONE_ATR = 0.5        # do not trade if within 0.5x ATR of EMA-20 (no edge)

# --- Structural Trend v2 (structural_trend_v2) strategy thresholds ---
# Derived strictly from first-principles crypto futures microstructure + IS (60%)
# forensic diagnostics (ZERO OOS peeking/tuning):
# 1) Hard volatile_chop & ranging exclusion (closes regime_filtered chop loophole).
# 2) Macro 4h directional confirmation (ADX >= 20, ER >= 0.22, non-chop).
# 3) Climax volatility shock guard (ATR_14 / ATR_50 <= 1.45).
# 4) Anti-chasing corridor near 1h EMA-20 (0.0 < signed dist <= 1.5x ATR).
# 5) Friction edge floor (ATR% >= 0.45%) + asymmetric fat-tail payoff (2.5x ATR SL, 4.0R TP).
# 6) DI directional spread >= 4.0 & adverse funding block (>= 0.02%/hr).
_STV2_HTF_ADX_MIN = 20.0
_STV2_HTF_ER_MIN = 0.22
_STV2_ATR_EXPANSION_MAX = 1.45
_STV2_ATR_PCT_MIN = 0.45
_STV2_EMA_MAX_EXT_ATR = 1.5
_STV2_DI_SPREAD_MIN = 4.0
_STV2_SCORE_MIN = 3.0
_STV2_STOP_ATR = 2.5
_STV2_SWING_STOP_MAX_ATR = 3.2
_STV2_TP_RR = 4.0
_STV2_MAX_TP_SWING_RR = 5.5


class LLMProviderError(RuntimeError):
    """Raised when an explicit LLM provider call cannot be completed."""


def load_agent_config(path: Path) -> dict[str, Any]:
    """Load and validate a FinceptTerminal-compatible agent JSON config file."""
    if not path.exists():
        raise FileNotFoundError(f"Agent config file not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Agent config {path} must be a JSON object.")
    for key in ("id", "name", "description", "category", "config"):
        if key not in data:
            raise ValueError(f"Agent config {path} missing required field {key!r}.")
    config_block = data.get("config")
    if not isinstance(config_block, dict) or not config_block.get("instructions"):
        raise ValueError(f"Agent config {path} must include non-empty 'config.instructions'.")
    return data


def _redact_secrets(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Defensively scrub configured API keys and query-string key params from error text."""
    redacted = text
    candidates = [
        *extra_secrets,
        os.getenv("GEMINI_API_KEY", "").strip(),
        os.getenv("OPENAI_API_KEY", "").strip(),
        os.getenv("DEEPSEEK_API_KEY", "").strip(),
    ]
    for secret in candidates:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    redacted = re.sub(
        r"([?&](?:key|api_key|apikey)=)[^&\s'\"]+",
        r"\1[REDACTED]",
        redacted,
        flags=re.IGNORECASE,
    )
    return redacted


def _strip_json_fences(raw_text: str) -> str:
    """Strip <think>...</think> blocks and extract JSON payload from markdown fences if present."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL | re.IGNORECASE).strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        return cleaned[first_brace : last_brace + 1].strip()
    return cleaned


def _parse_ollama_num_predict() -> int:
    """Parse OLLAMA_NUM_PREDICT env var (default 512). Raises ValueError if invalid."""
    raw = os.getenv("OLLAMA_NUM_PREDICT", "").strip()
    if not raw:
        return DEFAULT_OLLAMA_NUM_PREDICT
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"Invalid OLLAMA_NUM_PREDICT={raw!r}: must be a positive integer."
        ) from exc
    if value <= 0:
        raise ValueError(f"Invalid OLLAMA_NUM_PREDICT={raw!r}: must be > 0.")
    return value


def _parse_ollama_think() -> bool:
    """Parse OLLAMA_THINK env var (default False). Raises ValueError on unrecognized values."""
    raw = os.getenv("OLLAMA_THINK", "").strip()
    if not raw:
        return False
    lowered = raw.lower()
    if lowered in ("true", "1", "yes"):
        return True
    if lowered in ("false", "0", "no"):
        return False
    raise ValueError(
        f"Invalid OLLAMA_THINK={raw!r}: expected one of true/1/yes or false/0/no."
    )


def _coerce_str_list(value: Any) -> list[str]:
    """Coerce an LLM JSON list/string field safely into a list of non-empty strings."""
    if value is None:
        return []
    if isinstance(value, str):
        stripped = value.strip()
        return [stripped] if stripped else []
    if isinstance(value, (list, tuple)):
        return [str(x).strip() for x in value if str(x).strip()]
    text = str(value).strip()
    return [text] if text else []


def _select_atr(market: PerpMarketData) -> tuple[Optional[float], Optional[float], Optional[str]]:
    """Select primary ATR-14 preferring 1h -> 4h -> 15m. Returns (atr_14, atr_pct, tf_name)."""
    for tf_key in ("1h", "4h", "15m"):
        tf = market.timeframes.get(tf_key)
        if tf is not None and tf.atr_14 is not None and tf.atr_14 > 0.0:
            return tf.atr_14, tf.atr_pct, tf_key
    return None, None, None


def _build_compact_symbol_context(
    snapshot: MarketWhaleSnapshot,
    symbol: str,
    requested_leverage: float,
) -> dict[str, Any]:
    """Build a concise, strictly factual JSON context payload for LLM prompts."""
    market = snapshot.markets[symbol]
    whale_summary = snapshot.whale_summary_for_symbol(symbol)

    tf_summary: dict[str, Any] = {}
    for tf_name in ("4h", "1h", "15m"):
        tf: Optional[TimeframeIndicators] = market.timeframes.get(tf_name)
        if tf is None:
            continue
        tf_summary[tf_name] = {
            "candle_count": tf.candle_count,
            "last_close": tf.last_close,
            "atr_14": tf.atr_14,
            "atr_pct": tf.atr_pct,
            "atr_expansion_ratio": tf.atr_expansion_ratio,
            "ema_20": tf.ema_20,
            "ema_50": tf.ema_50,
            "adx_14": tf.adx_14,
            "plus_di_14": tf.plus_di_14,
            "minus_di_14": tf.minus_di_14,
            "efficiency_ratio_20": tf.efficiency_ratio_20,
            "regime": tf.regime,
            "trend_bias": tf.trend_bias,
            "recent_swing_high": tf.recent_swing_high,
            "recent_swing_low": tf.recent_swing_low,
        }

    symbol_deltas = [
        d.model_dump(mode="json")
        for d in getattr(snapshot, "whale_deltas", [])
        if d.symbol.upper() == symbol.upper()
    ]

    return {
        "collected_at_utc": snapshot.collected_at_utc.isoformat(),
        "symbol": symbol,
        "requested_leverage": requested_leverage,
        "market": {
            "mark_price": market.mark_price,
            "oracle_price": market.oracle_price,
            "mid_price": market.mid_price,
            "change_24h_pct": market.change_24h_pct,
            "funding_rate_hourly": market.funding_rate_hourly,
            "funding_rate_annualized_pct": market.funding_rate_annualized_pct,
            "open_interest_coins": market.open_interest_coins,
            "open_interest_usd": market.open_interest_usd,
            "volume_24h_usd": market.volume_24h_usd,
            "orderbook": market.orderbook.model_dump(),
            "timeframes": tf_summary,
        },
        "whale_summary": whale_summary,
        "whale_deltas": symbol_deltas,
        "onchain_flows": {
            "status": snapshot.onchain_flows.status,
            "reason": snapshot.onchain_flows.reason,
            "net_inflow_eth": snapshot.onchain_flows.net_inflow_eth,
            "net_inflow_usd_stablecoins": getattr(
                snapshot.onchain_flows, "net_inflow_usd_stablecoins", None
            ),
            "event_count": len(snapshot.onchain_flows.events),
        },
        "snapshot_warnings": list(snapshot.warnings),
    }


def _safe_optional_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


class AITradingDesk:
    """Multi-agent Crypto Futures Trading Desk orchestrating Analyst + Bear Skeptic."""

    def __init__(
        self,
        configs_dir: Optional[str | Path] = None,
        mode: str = "auto",
        risk_config: Optional[RiskConfig] = None,
        allow_fallback: bool = True,
        http_timeout_seconds: Optional[float] = None,
        http_client: Optional[httpx.Client] = None,
        strategy_profile: StrategyProfileLiteral = "regime_filtered",
        api_keys: Optional[dict[str, str]] = None,
    ) -> None:
        if http_timeout_seconds is not None:
            timeout_val = float(http_timeout_seconds)
            if not math.isfinite(timeout_val) or timeout_val <= 0.0:
                raise ValueError(
                    f"http_timeout_seconds must be a finite positive number, got {http_timeout_seconds!r}."
                )
            self.http_timeout_seconds: Optional[float] = timeout_val
        else:
            self.http_timeout_seconds = None

        cleaned_profile = (strategy_profile or "regime_filtered").strip().lower()
        if cleaned_profile not in SUPPORTED_STRATEGY_PROFILES:
            raise ValueError(
                f"Unsupported strategy_profile={strategy_profile!r}; expected one of "
                f"{sorted(SUPPORTED_STRATEGY_PROFILES)}."
            )
        self.strategy_profile: StrategyProfileLiteral = cleaned_profile  # type: ignore[assignment]

        self.configs_dir: Path = Path(configs_dir) if configs_dir is not None else DEFAULT_CONFIGS_DIR
        self.mode: str = (mode or "auto").strip().lower()
        self.risk_config: RiskConfig = risk_config if risk_config is not None else RiskConfig()
        self.allow_fallback: bool = allow_fallback
        self._http_client: Optional[httpx.Client] = http_client
        self._api_keys: dict[str, str] = {
            k.strip().lower(): v.strip()
            for k, v in (api_keys or {}).items()
            if isinstance(k, str) and isinstance(v, str) and v.strip()
        }

        self.analyst_config: dict[str, Any] = load_agent_config(
            self.configs_dir / ANALYST_CONFIG_FILENAME
        )
        self.skeptic_config: dict[str, Any] = load_agent_config(
            self.configs_dir / SKEPTIC_CONFIG_FILENAME
        )

    def _get_api_key(self, provider: str) -> str:
        """Resolve per-instance BYOK key first (multi-user safe), then fall back to env."""
        p = provider.strip().lower()
        if p in self._api_keys:
            return self._api_keys[p]
        env_map = {
            "gemini": "GEMINI_API_KEY",
            "openai": "OPENAI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
        }
        env_name = env_map.get(p)
        return os.getenv(env_name, "").strip() if env_name else ""

    def _resolve_timeout(self, provider: str) -> float:
        """Resolve HTTP timeout: explicit arg -> LLM_TIMEOUT_SECONDS env -> provider default."""
        if self.http_timeout_seconds is not None:
            return self.http_timeout_seconds

        raw_env = os.getenv("LLM_TIMEOUT_SECONDS", "").strip()
        if raw_env:
            try:
                env_val = float(raw_env)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid LLM_TIMEOUT_SECONDS={raw_env!r}: must be a positive number."
                ) from exc
            if not math.isfinite(env_val) or env_val <= 0.0:
                raise ValueError(
                    f"Invalid LLM_TIMEOUT_SECONDS={raw_env!r}: must be finite and > 0."
                )
            return env_val

        if provider == "ollama":
            return DEFAULT_OLLAMA_TIMEOUT_SECONDS
        return DEFAULT_CLOUD_TIMEOUT_SECONDS

    def _resolve_provider(self) -> tuple[str, Optional[str], Optional[str]]:
        """Resolve execution provider from `self.mode` and environment variables.

        Returns `(provider_kind, model_id, note_or_error)`.
        `provider_kind` is one of: `"deterministic"`, `"gemini"`, `"openai"`,
        `"deepseek"`, `"ollama"`.
        """
        requested = self.mode
        if requested == "auto":
            env_provider = os.getenv("LLM_PROVIDER", "auto").strip().lower() or "auto"
            requested = env_provider

        if requested not in SUPPORTED_MODES:
            msg = (
                f"Invalid LLM provider {requested!r} "
                f"(supported: {', '.join(sorted(SUPPORTED_MODES))})."
            )
            if not self.allow_fallback:
                raise LLMProviderError(msg)
            return (
                "deterministic",
                None,
                f"{msg} Fell back to deterministic rule-based engine.",
            )

        if requested == "deterministic":
            return (
                "deterministic",
                None,
                "Deterministic mode explicitly selected; no LLM API calls made.",
            )

        if requested == "auto":
            if self._get_api_key("gemini"):
                return "gemini", os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash", None
            if self._get_api_key("openai"):
                return "openai", os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini", None
            if self._get_api_key("deepseek"):
                return "deepseek", os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat", None
            return (
                "deterministic",
                None,
                "No LLM API key configured (GEMINI_API_KEY / OPENAI_API_KEY / DEEPSEEK_API_KEY); "
                "running deterministic rule-based fallback.",
            )

        if requested == "gemini":
            if not self._get_api_key("gemini"):
                msg = "LLM provider 'gemini' selected, but GEMINI_API_KEY is not configured."
                if not self.allow_fallback:
                    raise LLMProviderError(msg)
                return "deterministic", None, f"{msg} Fell back to deterministic rule-based engine."
            return "gemini", os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash", None

        if requested == "openai":
            if not self._get_api_key("openai"):
                msg = "LLM provider 'openai' selected, but OPENAI_API_KEY is not configured."
                if not self.allow_fallback:
                    raise LLMProviderError(msg)
                return "deterministic", None, f"{msg} Fell back to deterministic rule-based engine."
            return "openai", os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini", None

        if requested == "deepseek":
            if not self._get_api_key("deepseek"):
                msg = "LLM provider 'deepseek' selected, but DEEPSEEK_API_KEY is not configured."
                if not self.allow_fallback:
                    raise LLMProviderError(msg)
                return "deterministic", None, f"{msg} Fell back to deterministic rule-based engine."
            return "deepseek", os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat", None

        # requested == "ollama"
        model = os.getenv("OLLAMA_MODEL", "llama3.1").strip() or "llama3.1"
        return "ollama", model, None

    def _call_llm_json(
        self,
        provider: str,
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.15,
        max_tokens: int = 2048,
    ) -> dict[str, Any]:
        """Invoke a configured BYOK LLM provider via httpx and parse a strict JSON object."""
        # Resolve & validate timeout and Ollama env options BEFORE HTTP try/except
        # so invalid user configuration raises ValueError loudly instead of being masked.
        timeout_seconds = self._resolve_timeout(provider)
        ollama_num_predict = _parse_ollama_num_predict() if provider == "ollama" else DEFAULT_OLLAMA_NUM_PREDICT
        ollama_think = _parse_ollama_think() if provider == "ollama" else False

        owns_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=timeout_seconds)
        active_api_key = ""

        try:
            if provider == "gemini":
                api_key = self._get_api_key("gemini")
                active_api_key = api_key
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model_id}:generateContent"
                )
                headers = {
                    "x-goog-api-key": api_key,
                    "Content-Type": "application/json",
                }
                payload = {
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": {
                        "temperature": temperature,
                        "maxOutputTokens": max_tokens,
                        "responseMimeType": "application/json",
                    },
                }
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                body = resp.json()
                candidates = body.get("candidates") or []
                if not candidates:
                    raise LLMProviderError("Gemini response contained no candidates.")
                parts = (candidates[0].get("content") or {}).get("parts") or []
                raw_text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))

            elif provider in ("openai", "deepseek"):
                if provider == "openai":
                    api_key = self._get_api_key("openai")
                    url = "https://api.openai.com/v1/chat/completions"
                else:
                    api_key = self._get_api_key("deepseek")
                    url = "https://api.deepseek.com/chat/completions"
                active_api_key = api_key
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                }
                payload = {
                    "model": model_id,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "response_format": {"type": "json_object"},
                }
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                body = resp.json()
                choices = body.get("choices") or []
                if not choices:
                    raise LLMProviderError(f"{provider} response contained no choices.")
                raw_text = str((choices[0].get("message") or {}).get("content", ""))

            elif provider == "ollama":
                base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip().rstrip("/")
                url = f"{base_url}/api/chat"
                payload = {
                    "model": model_id,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "stream": False,
                    "format": "json",
                    "think": ollama_think,
                    "options": {
                        "temperature": temperature,
                        "num_predict": min(max_tokens, ollama_num_predict),
                    },
                }
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                body = resp.json()
                raw_text = str((body.get("message") or {}).get("content", ""))
            else:
                raise LLMProviderError(f"Unsupported LLM provider: {provider!r}")

        except (httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
            safe_err = _redact_secrets(str(exc), (active_api_key,))
            raise LLMProviderError(f"{provider} request/response error: {safe_err}") from exc
        finally:
            if owns_client:
                client.close()

        cleaned = _strip_json_fences(raw_text)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            safe_snippet = _redact_secrets(raw_text[:160], (active_api_key,))
            raise LLMProviderError(
                f"{provider} returned non-JSON payload: {exc} (snippet: {safe_snippet!r})"
            ) from exc
        if not isinstance(parsed, dict):
            raise LLMProviderError(f"{provider} JSON output must be an object, got {type(parsed).__name__}.")
        return parsed

    def _run_llm_debate(
        self,
        snapshot: MarketWhaleSnapshot,
        symbol: str,
        requested_leverage: float,
        provider: str,
        model_id: str,
    ) -> DebateResult:
        """Execute 2-stage LLM debate: Crypto Futures Analyst -> Bear Skeptic."""
        market = snapshot.markets[symbol]
        atr_val, _, atr_tf = _select_atr(market)
        context_payload = _build_compact_symbol_context(snapshot, symbol, requested_leverage)
        context_json = json.dumps(context_payload, separators=(",", ":"))
        concise_hint = (
            " Keep thesis, invalidation, key_drivers (max 3), and risk_flags (max 3) concise."
            if provider == "ollama"
            else ""
        )

        # Stage 1: Analyst
        analyst_model_cfg = self.analyst_config["config"].get("model", {})
        analyst_user_prompt = (
            f"Evaluate the following live MarketWhaleSnapshot for {symbol} "
            f"and return ONLY the required JSON object.{concise_hint}\n\n{context_json}"
        )
        analyst_raw = self._call_llm_json(
            provider=provider,
            model_id=model_id,
            system_prompt=str(self.analyst_config["config"]["instructions"]),
            user_prompt=analyst_user_prompt,
            temperature=float(analyst_model_cfg.get("temperature", 0.15)),
            max_tokens=int(analyst_model_cfg.get("max_tokens", 2048)),
        )

        raw_stance = str(analyst_raw.get("stance", "PASS")).strip().upper()
        if raw_stance not in ("LONG", "SHORT", "PASS"):
            raise LLMProviderError(f"Analyst emitted invalid stance: {raw_stance!r}")
        analyst_stance: Literal["LONG", "SHORT", "PASS"] = raw_stance  # type: ignore[assignment]

        entry_price = _safe_optional_float(analyst_raw.get("entry_price"))
        stop_loss = _safe_optional_float(analyst_raw.get("stop_loss"))
        take_profit = _safe_optional_float(analyst_raw.get("take_profit"))
        if analyst_stance != "PASS" and entry_price is None:
            entry_price = market.mark_price

        whale_summary = snapshot.whale_summary_for_symbol(symbol)
        analyst_opinion = AgentOpinion(
            agent_id=str(self.analyst_config["id"]),
            agent_name=str(self.analyst_config["name"]),
            role="analyst",
            stance=analyst_stance,
            thesis=str(analyst_raw.get("thesis", "")).strip() or f"LLM Analyst stance: {analyst_stance}",
            key_drivers=_coerce_str_list(analyst_raw.get("key_drivers")),
            risk_flags=_coerce_str_list(analyst_raw.get("risk_flags")),
            invalidation_triggers=(
                [str(analyst_raw["invalidation_condition"])]
                if analyst_raw.get("invalidation_condition")
                else []
            ),
            raw_metrics_used={
                "mark_price": market.mark_price,
                "funding_rate_hourly": market.funding_rate_hourly,
                "atr_14": atr_val,
                "atr_timeframe": atr_tf,
                "imbalance_ratio": market.orderbook.imbalance_ratio,
                "whale_summary": whale_summary,
                "whale_healthy_net_notional_usd": whale_summary.get("healthy_net_notional_usd", 0.0),
                "whale_directional_healthy_net_notional_usd": whale_summary.get(
                    "directional_healthy_net_notional_usd",
                    whale_summary.get("healthy_net_notional_usd", 0.0),
                ),
                "whale_market_maker_net_notional_usd": whale_summary.get(
                    "market_maker_net_notional_usd", 0.0
                ),
                "whale_deltas_count": sum(
                    1
                    for d in getattr(snapshot, "whale_deltas", [])
                    if d.symbol.upper() == symbol.upper()
                ),
                "whale_bagholder_warning": whale_summary.get("bagholder_warning", False),
                "whale_signal_quality": whale_summary.get("signal_quality", "neutral"),
            },
        )

        # Stage 2: Bear Skeptic
        skeptic_model_cfg = self.skeptic_config["config"].get("model", {})
        skeptic_input = {
            "snapshot_context": context_payload,
            "analyst_proposal": {
                "stance": analyst_stance,
                "entry_price": entry_price,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
                "thesis": analyst_opinion.thesis,
                "invalidation_condition": str(analyst_raw.get("invalidation_condition", "")),
                "key_drivers": analyst_opinion.key_drivers,
            },
        }
        skeptic_user_prompt = (
            "Critically audit the Analyst proposal below against the live MarketWhaleSnapshot "
            f"and return ONLY the required JSON object.{concise_hint}\n\n"
            + json.dumps(skeptic_input, separators=(",", ":"))
        )
        skeptic_raw = self._call_llm_json(
            provider=provider,
            model_id=model_id,
            system_prompt=str(self.skeptic_config["config"]["instructions"]),
            user_prompt=skeptic_user_prompt,
            temperature=float(skeptic_model_cfg.get("temperature", 0.15)),
            max_tokens=int(skeptic_model_cfg.get("max_tokens", 2048)),
        )

        raw_verdict = str(skeptic_raw.get("verdict", "CAUTION")).strip().upper()
        if raw_verdict not in ("PROCEED", "CAUTION", "VETO"):
            raise LLMProviderError(f"Bear Skeptic emitted invalid verdict: {raw_verdict!r}")
        skeptic_verdict: Literal["PROCEED", "CAUTION", "VETO"] = raw_verdict  # type: ignore[assignment]

        skeptic_opinion = AgentOpinion(
            agent_id=str(self.skeptic_config["id"]),
            agent_name=str(self.skeptic_config["name"]),
            role="skeptic",
            stance=skeptic_verdict,
            thesis=str(skeptic_raw.get("thesis", "")).strip() or f"Bear Skeptic verdict: {skeptic_verdict}",
            key_drivers=_coerce_str_list(skeptic_raw.get("key_drivers")),
            risk_flags=_coerce_str_list(skeptic_raw.get("risk_flags")),
            invalidation_triggers=_coerce_str_list(skeptic_raw.get("invalidation_triggers")),
            raw_metrics_used={
                "funding_rate_hourly": market.funding_rate_hourly,
                "funding_rate_annualized_pct": market.funding_rate_annualized_pct,
                "open_interest_usd": market.open_interest_usd,
                "spread_bps": market.orderbook.spread_bps,
                "whale_summary": snapshot.whale_summary_for_symbol(symbol),
            },
        )

        vetoed = analyst_stance != "PASS" and skeptic_verdict == "VETO"
        final_side: Literal["LONG", "SHORT", "PASS"] = "PASS" if vetoed else analyst_stance
        invalidation_str = str(analyst_raw.get("invalidation_condition", "")).strip()

        if final_side == "PASS":
            proposal_thesis = (
                f"VETOED by Bear Skeptic: {skeptic_opinion.thesis}"
                if vetoed
                else analyst_opinion.thesis
            )
            proposal = TradeProposal(
                symbol=symbol,
                side="PASS",
                entry_price=None,
                stop_loss=None,
                take_profit=None,
                requested_leverage=requested_leverage,
                atr_value=atr_val,
                atr_timeframe=atr_tf,
                thesis=proposal_thesis,
                invalidation_condition=invalidation_str,
                source_mode="llm",
            )
        else:
            proposal = TradeProposal(
                symbol=symbol,
                side=final_side,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                requested_leverage=requested_leverage,
                atr_value=atr_val,
                atr_timeframe=atr_tf,
                thesis=analyst_opinion.thesis,
                invalidation_condition=invalidation_str,
                source_mode="llm",
            )

        notes: list[str] = []
        if vetoed:
            notes.append("Proposal downgraded to PASS by Bear Skeptic VETO.")

        return DebateResult(
            symbol=symbol,
            analysis_mode="llm",
            provider_used=f"{provider}:{model_id}",
            analyst_opinion=analyst_opinion,
            skeptic_opinion=skeptic_opinion,
            vetoed_by_skeptic=vetoed,
            proposal=proposal,
            notes=notes,
        )

    def _run_deterministic_debate(
        self,
        snapshot: MarketWhaleSnapshot,
        symbol: str,
        requested_leverage: float,
        notes: list[str],
    ) -> DebateResult:
        """Quantitative, transparent rule-based Analyst + Bear Skeptic debate."""
        market = snapshot.markets[symbol]
        whale_summary = snapshot.whale_summary_for_symbol(symbol)
        ob = market.orderbook
        tf_4h = market.timeframes.get("4h")
        tf_1h = market.timeframes.get("1h")
        tf_15m = market.timeframes.get("15m")
        atr_val, atr_pct, atr_tf = _select_atr(market)

        # --- Stage 1: Deterministic Crypto Futures Analyst ---
        score = 0.0
        drivers: list[str] = []
        analyst_flags: list[str] = []

        def _score_tf(tf: Optional[TimeframeIndicators], label: str, weight: float) -> None:
            nonlocal score
            if tf is None:
                analyst_flags.append(f"{label} timeframe candles unavailable.")
                return
            if tf.trend_bias == "bullish":
                score += weight
                drivers.append(f"{label} trend bullish (close={tf.last_close:.4f}, EMA20={tf.ema_20}, EMA50={tf.ema_50}) [+{weight:.2f}]")
            elif tf.trend_bias == "bearish":
                score -= weight
                drivers.append(f"{label} trend bearish (close={tf.last_close:.4f}, EMA20={tf.ema_20}, EMA50={tf.ema_50}) [-{weight:.2f}]")
            else:
                drivers.append(f"{label} trend neutral (close={tf.last_close:.4f}) [0.00]")

        _score_tf(tf_4h, "4h", 2.0)
        _score_tf(tf_1h, "1h", 1.5)
        _score_tf(tf_15m, "15m", 0.75)

        if ob.imbalance_ratio >= 0.20:
            score += 0.5
            drivers.append(f"L2 orderbook bid-skewed (imbalance={ob.imbalance_ratio:+.2f}, spread={ob.spread_bps:.2f}bps) [+0.50]")
        elif ob.imbalance_ratio <= -0.20:
            score -= 0.5
            drivers.append(f"L2 orderbook ask-skewed (imbalance={ob.imbalance_ratio:+.2f}, spread={ob.spread_bps:.2f}bps) [-0.50]")
        else:
            drivers.append(f"L2 orderbook balanced (imbalance={ob.imbalance_ratio:+.2f}, spread={ob.spread_bps:.2f}bps) [0.00]")

        long_whale = float(whale_summary.get("long_notional_usd", 0.0))
        short_whale = float(whale_summary.get("short_notional_usd", 0.0))
        net_whale = float(whale_summary.get("net_notional_usd", 0.0))
        total_whale = long_whale + short_whale

        in_profit_long = float(whale_summary.get("in_profit_long_notional_usd", 0.0))
        underwater_long = float(whale_summary.get("underwater_long_notional_usd", 0.0))
        in_profit_short = float(whale_summary.get("in_profit_short_notional_usd", 0.0))
        underwater_short = float(whale_summary.get("underwater_short_notional_usd", 0.0))
        healthy_net_whale = float(whale_summary.get("healthy_net_notional_usd", 0.0))
        has_directional_fields = "directional_healthy_net_notional_usd" in whale_summary
        directional_long = float(whale_summary.get("directional_long_notional_usd", long_whale))
        directional_short = float(whale_summary.get("directional_short_notional_usd", short_whale))
        directional_in_profit_long = float(
            whale_summary.get("directional_in_profit_long_notional_usd", in_profit_long)
        )
        directional_in_profit_short = float(
            whale_summary.get("directional_in_profit_short_notional_usd", in_profit_short)
        )
        directional_healthy_net = float(
            whale_summary.get("directional_healthy_net_notional_usd", healthy_net_whale)
        )
        market_maker_net = float(whale_summary.get("market_maker_net_notional_usd", 0.0))

        # Prefer directional-only (non-MM / non-allocator) in-profit whale metrics when available
        # so market-maker inventory does not distort directional conviction.
        if has_directional_fields:
            eff_in_profit_long = directional_in_profit_long
            eff_in_profit_short = directional_in_profit_short
            eff_healthy_net = directional_healthy_net
        else:
            eff_in_profit_long = in_profit_long
            eff_in_profit_short = in_profit_short
            eff_healthy_net = healthy_net_whale

        symbol_whale_deltas = [
            d
            for d in getattr(snapshot, "whale_deltas", [])
            if d.symbol.upper() == symbol.upper()
        ]

        long_total_upnl = float(whale_summary.get("long_total_upnl_usd", 0.0))
        short_total_upnl = float(whale_summary.get("short_total_upnl_usd", 0.0))
        net_upnl_whale = float(whale_summary.get("net_upnl_usd", 0.0))
        underwater_long_pct = float(whale_summary.get("underwater_long_pct", 0.0))
        underwater_short_pct = float(whale_summary.get("underwater_short_pct", 0.0))
        bagholder_warning = bool(whale_summary.get("bagholder_warning", False))
        signal_quality = str(whale_summary.get("signal_quality", "neutral"))
        total_in_profit_whale = eff_in_profit_long + eff_in_profit_short
        raw_dominant_side: Optional[Literal["LONG", "SHORT"]] = (
            "LONG" if long_whale > short_whale else ("SHORT" if short_whale > long_whale else None)
        )

        # Score directional whale confirmation STRICTLY from directional in-profit whale exposure
        # (`directional_healthy_net_notional_usd`, fallback `healthy_net_notional_usd`), NEVER
        # awarding directional credit for underwater bagholders or market-maker inventory.
        is_bagholder_regime = bagholder_warning or signal_quality == "underwater_bagholders"
        if is_bagholder_regime and raw_dominant_side is not None:
            dom_uw_pct = underwater_long_pct if raw_dominant_side == "LONG" else underwater_short_pct
            dom_upnl = long_total_upnl if raw_dominant_side == "LONG" else short_total_upnl
            dom_notional = long_whale if raw_dominant_side == "LONG" else short_whale
            analyst_flags.append(
                f"Whale bagholder warning ({signal_quality}): dominant raw {raw_dominant_side} exposure "
                f"(${dom_notional:,.0f}) is {dom_uw_pct * 100:.1f}% underwater (uPnL ${dom_upnl:+,.0f}); "
                f"directional in-profit net is ${eff_healthy_net:+,.0f}."
            )

        if (
            total_in_profit_whale >= 100_000.0
            and abs(eff_healthy_net) / total_in_profit_whale >= 0.25
        ):
            if eff_healthy_net > 0.0:
                if is_bagholder_regime and raw_dominant_side == "LONG":
                    drivers.append(
                        f"Raw whales net LONG (${long_whale:,.0f} L, {underwater_long_pct * 100:.1f}% underwater) "
                        f"flagged {signal_quality}; bullish whale bonus withheld [0.00]"
                    )
                else:
                    score += 0.5
                    distortion_note = (
                        f"; raw net ${net_whale:+,.0f} distorted by underwater SHORT bagholders"
                        if is_bagholder_regime and raw_dominant_side == "SHORT"
                        else ""
                    )
                    drivers.append(
                        f"Directional in-profit whales net LONG (${eff_in_profit_long:,.0f} L vs "
                        f"${eff_in_profit_short:,.0f} S, healthy net +${eff_healthy_net:,.0f}, "
                        f"quality={signal_quality}{distortion_note}) [+0.50]"
                    )
            else:
                if is_bagholder_regime and raw_dominant_side == "SHORT":
                    drivers.append(
                        f"Raw whales net SHORT (${short_whale:,.0f} S, {underwater_short_pct * 100:.1f}% underwater) "
                        f"flagged {signal_quality}; bearish whale bonus withheld [0.00]"
                    )
                else:
                    score -= 0.5
                    distortion_note = (
                        f"; raw net ${net_whale:+,.0f} distorted by underwater LONG bagholders"
                        if is_bagholder_regime and raw_dominant_side == "LONG"
                        else ""
                    )
                    drivers.append(
                        f"Directional in-profit whales net SHORT (${eff_in_profit_long:,.0f} L vs "
                        f"${eff_in_profit_short:,.0f} S, healthy net ${eff_healthy_net:,.0f}, "
                        f"quality={signal_quality}{distortion_note}) [-0.50]"
                    )
        elif is_bagholder_regime:
            drivers.append(
                f"Tracked whales flagged {signal_quality} on {symbol} "
                f"(raw net ${net_whale:+,.0f}, directional in-profit net ${eff_healthy_net:+,.0f}); "
                f"no directional whale credit [0.00]"
            )
        else:
            drivers.append(
                f"Directional in-profit whales neutral/light on {symbol} "
                f"(in-profit ${eff_in_profit_long:,.0f} L / ${eff_in_profit_short:,.0f} S; "
                f"MM net ${market_maker_net:+,.0f}; raw ${long_whale:,.0f} L / ${short_whale:,.0f} S) [0.00]"
            )

        funding_hr = market.funding_rate_hourly
        funding_ann = market.funding_rate_annualized_pct
        if funding_hr > 0.0003:
            score -= 0.5
            analyst_flags.append(f"Steep positive funding ({funding_hr * 100:.4f}%/hr, {funding_ann:.1f}% APR) penalizes LONG chasing.")
        elif funding_hr < -0.0003:
            score += 0.5
            analyst_flags.append(f"Steep negative funding ({funding_hr * 100:.4f}%/hr, {funding_ann:.1f}% APR) penalizes SHORT chasing.")

        if ob.spread_bps > _SPREAD_CAUTION_BPS:
            analyst_flags.append(f"Elevated orderbook spread ({ob.spread_bps:.2f} bps).")

        has_regime_telemetry = (
            tf_1h is not None
            and tf_1h.adx_14 is not None
            and tf_1h.efficiency_ratio_20 is not None
        )
        use_regime_strategy = self.strategy_profile == "regime_filtered" and has_regime_telemetry
        use_ranging_strategy = self.strategy_profile == "range_mean_reversion" and has_regime_telemetry
        use_structural_v2 = self.strategy_profile == "structural_trend_v2"

        regime_1h = tf_1h.regime if tf_1h is not None else "unknown"
        adx_1h = tf_1h.adx_14 if tf_1h is not None else None
        pdi_1h = tf_1h.plus_di_14 if tf_1h is not None else None
        mdi_1h = tf_1h.minus_di_14 if tf_1h is not None else None
        er_1h = tf_1h.efficiency_ratio_20 if tf_1h is not None else None
        adx_4h = tf_4h.adx_14 if tf_4h is not None else None

        regime_passes = True
        if use_regime_strategy:
            assert adx_1h is not None and er_1h is not None
            regime_passes = (regime_1h == "trending") or (
                adx_4h is not None and adx_4h >= 25.0 and adx_1h >= 20.0 and er_1h >= 0.24
            )
            if regime_1h == "trending" and pdi_1h is not None and mdi_1h is not None:
                if pdi_1h > mdi_1h:
                    score += 0.75
                    drivers.append(
                        f"1h trending regime (ADX={adx_1h:.1f}, ER={er_1h:.2f}, +DI={pdi_1h:.1f} > -DI={mdi_1h:.1f}) [+0.75]"
                    )
                elif mdi_1h > pdi_1h:
                    score -= 0.75
                    drivers.append(
                        f"1h trending regime (ADX={adx_1h:.1f}, ER={er_1h:.2f}, -DI={mdi_1h:.1f} > +DI={pdi_1h:.1f}) [-0.75]"
                    )
            elif not regime_passes:
                analyst_flags.append(
                    f"Regime filter blocked chop/range (1h regime={regime_1h}, ADX={adx_1h:.1f}, ER={er_1h:.2f})."
                )
        elif use_structural_v2:
            if not has_regime_telemetry:
                regime_passes = False
                analyst_flags.append(
                    "Regime filter blocked chop/range (1h ADX/ER telemetry unavailable for structural_trend_v2)."
                )
            else:
                assert adx_1h is not None and er_1h is not None
                # Hard exclusion of volatile_chop and ranging — zero chop loophole.
                regime_passes = regime_1h == "trending"
                if regime_passes and pdi_1h is not None and mdi_1h is not None:
                    if pdi_1h > mdi_1h:
                        score += 0.75
                        drivers.append(
                            f"1h strict trending regime (ADX={adx_1h:.1f}, ER={er_1h:.2f}, +DI={pdi_1h:.1f} > -DI={mdi_1h:.1f}) [+0.75]"
                        )
                    elif mdi_1h > pdi_1h:
                        score -= 0.75
                        drivers.append(
                            f"1h strict trending regime (ADX={adx_1h:.1f}, ER={er_1h:.2f}, -DI={mdi_1h:.1f} > +DI={pdi_1h:.1f}) [-0.75]"
                        )
                elif not regime_passes:
                    analyst_flags.append(
                        f"Regime filter blocked chop/range (structural_trend_v2 strict trending only; 1h regime={regime_1h}, ADX={adx_1h:.1f}, ER={er_1h:.2f})."
                    )

        # Determine Analyst directional stance
        htf_bias = tf_4h.trend_bias if tf_4h is not None else "neutral"
        analyst_stance: Literal["LONG", "SHORT", "PASS"] = "PASS"
        entry_price: Optional[float] = None
        stop_loss: Optional[float] = None
        take_profit: Optional[float] = None
        invalidation_condition = "No directional position proposed."

        if atr_val is None or atr_val <= 0.0:
            analyst_flags.append("Valid ATR-14 unavailable across 1h/4h/15m; cannot anchor stop-loss.")
        elif ob.spread_bps > _SPREAD_VETO_BPS:
            analyst_flags.append(f"Spread {ob.spread_bps:.2f} bps exceeds liquidity safety threshold ({_SPREAD_VETO_BPS:.1f} bps).")
        else:
            candidate_side: Optional[Literal["LONG", "SHORT"]] = None
            if use_regime_strategy:
                assert tf_1h is not None and adx_1h is not None and er_1h is not None
                mtf_bias = tf_1h.trend_bias
                aligned_long = tf_4h is not None and htf_bias == "bullish" and mtf_bias == "bullish"
                aligned_short = tf_4h is not None and htf_bias == "bearish" and mtf_bias == "bearish"

                if not (aligned_long or aligned_short):
                    analyst_flags.append(
                        f"HTF/MTF non-alignment (4h={htf_bias}, 1h={mtf_bias}): regime_filtered requires both aligned."
                    )
                elif not regime_passes:
                    pass
                elif atr_pct is None or atr_pct < 0.35:
                    analyst_flags.append(
                        f"ATR% too low ({atr_pct or 0.0:.2f}% < 0.35%): fee/slippage drag exceeds volatility edge."
                    )
                elif tf_1h.ema_20 is not None and abs(market.mark_price - tf_1h.ema_20) > 3.0 * atr_val:
                    ext_mult = abs(market.mark_price - tf_1h.ema_20) / atr_val
                    analyst_flags.append(
                        f"Blowoff extension blocked ({ext_mult:.2f}x ATR from 1h EMA-20 > 3.0x limit)."
                    )
                elif aligned_long and score >= 3.0 and pdi_1h is not None and mdi_1h is not None and pdi_1h > mdi_1h:
                    candidate_side = "LONG"
                elif aligned_short and score <= -3.0 and pdi_1h is not None and mdi_1h is not None and mdi_1h > pdi_1h:
                    candidate_side = "SHORT"
                else:
                    analyst_flags.append(
                        f"Composite score ({score:+.2f}) or DI confirmation (+DI={pdi_1h}, -DI={mdi_1h}) insufficient."
                    )
            elif use_ranging_strategy:
                assert tf_1h is not None and adx_1h is not None and er_1h is not None
                # RANGE MEAN REVERSION: only trade in ranging regime, never volatile_chop.
                if regime_1h != "ranging":
                    analyst_flags.append(
                        f"Range mean reversion blocked: regime={regime_1h} (requires ranging, ADX={adx_1h:.1f}, ER={er_1h:.2f})."
                    )
                elif regime_1h == "volatile_chop":
                    analyst_flags.append(
                        f"Range mean reversion blocked: volatile_chop regime (noise, no mean-reversion edge)."
                    )
                elif atr_pct is None or atr_pct < 0.25:
                    analyst_flags.append(
                        f"ATR% too low ({atr_pct or 0.0:.2f}% < 0.25%): insufficient volatility for mean reversion."
                    )
                elif tf_1h.ema_20 is None:
                    analyst_flags.append("1h EMA-20 unavailable; cannot anchor mean-reversion entry.")
                else:
                    mark = market.mark_price
                    ema = tf_1h.ema_20
                    dist_from_ema = mark - ema
                    ext_atr = abs(dist_from_ema) / atr_val if atr_val else 0.0

                    # No-edge zone: too close to EMA-20 to have mean-reversion expectancy.
                    if ext_atr < _RMR_NO_TRADE_ZONE_ATR:
                        analyst_flags.append(
                            f"Price within {ext_atr:.2f}x ATR of EMA-20 (< {_RMR_NO_TRADE_ZONE_ATR}x): no mean-reversion edge."
                        )
                    # Overextended above EMA-20 → fade down (SHORT), target EMA-20.
                    elif dist_from_ema >= _RMR_ENTRY_EXTENSION_ATR * atr_val:
                        candidate_side = "SHORT"
                    # Overextended below EMA-20 → fade up (LONG), target EMA-20.
                    elif dist_from_ema <= -_RMR_ENTRY_EXTENSION_ATR * atr_val:
                        candidate_side = "LONG"
                    else:
                        analyst_flags.append(
                            f"Price extension {ext_atr:.2f}x ATR from EMA-20 (< {_RMR_ENTRY_EXTENSION_ATR}x): not extended enough."
                        )
            elif use_structural_v2:
                if not has_regime_telemetry or tf_1h is None or adx_1h is None or er_1h is None:
                    pass
                else:
                    mtf_bias = tf_1h.trend_bias
                    aligned_long = tf_4h is not None and htf_bias == "bullish" and mtf_bias == "bullish"
                    aligned_short = tf_4h is not None and htf_bias == "bearish" and mtf_bias == "bearish"
                    er_4h = tf_4h.efficiency_ratio_20 if tf_4h is not None else None
                    regime_4h = tf_4h.regime if tf_4h is not None else "unknown"
                    atr_exp_1h = tf_1h.atr_expansion_ratio

                    if not (aligned_long or aligned_short):
                        analyst_flags.append(
                            f"HTF/MTF non-alignment (4h={htf_bias}, 1h={mtf_bias}): structural_trend_v2 requires both aligned."
                        )
                    elif not regime_passes:
                        pass
                    elif regime_4h == "volatile_chop":
                        analyst_flags.append(
                            f"HTF chop blocked: 4h regime is volatile_chop (ADX={adx_4h}, ER={er_4h})."
                        )
                    elif adx_4h is None or adx_4h < _STV2_HTF_ADX_MIN:
                        analyst_flags.append(
                            f"HTF trend strength insufficient: 4h ADX={adx_4h or 0.0:.1f} < {_STV2_HTF_ADX_MIN:.1f}."
                        )
                    elif er_4h is not None and er_4h < _STV2_HTF_ER_MIN:
                        analyst_flags.append(
                            f"HTF efficiency insufficient: 4h ER={er_4h:.2f} < {_STV2_HTF_ER_MIN:.2f}."
                        )
                    elif atr_exp_1h is not None and atr_exp_1h > _STV2_ATR_EXPANSION_MAX:
                        analyst_flags.append(
                            f"Climax volatility shock blocked: 1h ATR expansion {atr_exp_1h:.2f}x > {_STV2_ATR_EXPANSION_MAX:.2f}x."
                        )
                    elif atr_pct is None or atr_pct < _STV2_ATR_PCT_MIN:
                        analyst_flags.append(
                            f"ATR% too low ({atr_pct or 0.0:.2f}% < {_STV2_ATR_PCT_MIN:.2f}%): fee/slippage drag exceeds volatility edge."
                        )
                    elif tf_1h.ema_20 is None:
                        analyst_flags.append("1h EMA-20 unavailable; cannot evaluate structural pullback band.")
                    else:
                        signed_dist_atr = (
                            (market.mark_price - tf_1h.ema_20) / atr_val
                            if aligned_long
                            else (tf_1h.ema_20 - market.mark_price) / atr_val
                        )
                        adverse_fund = funding_hr if aligned_long else -funding_hr
                        if signed_dist_atr <= 0.0:
                            analyst_flags.append(
                                f"Price lost 1h EMA-20 structure ({signed_dist_atr:+.2f}x ATR); awaiting reclaim."
                            )
                        elif signed_dist_atr > _STV2_EMA_MAX_EXT_ATR:
                            analyst_flags.append(
                                f"Blowoff extension blocked ({signed_dist_atr:.2f}x ATR from 1h EMA-20 > {_STV2_EMA_MAX_EXT_ATR:.1f}x limit)."
                            )
                        elif adverse_fund >= _FUNDING_CAUTION_HOURLY:
                            analyst_flags.append(
                                f"Adverse funding crowding blocked ({adverse_fund * 100:.4f}%/hr >= {_FUNDING_CAUTION_HOURLY * 100:.4f}%/hr)."
                            )
                        elif (
                            aligned_long
                            and score >= _STV2_SCORE_MIN
                            and pdi_1h is not None
                            and mdi_1h is not None
                            and (pdi_1h - mdi_1h) >= _STV2_DI_SPREAD_MIN
                        ):
                            candidate_side = "LONG"
                            drivers.append(
                                f"structural_trend_v2 LONG setup: 4h ADX={adx_4h:.1f}, 1h EMA20 dist=+{signed_dist_atr:.2f}x ATR, "
                                f"+DI/-DI spread={pdi_1h - mdi_1h:+.1f}"
                            )
                        elif (
                            aligned_short
                            and score <= -_STV2_SCORE_MIN
                            and pdi_1h is not None
                            and mdi_1h is not None
                            and (mdi_1h - pdi_1h) >= _STV2_DI_SPREAD_MIN
                        ):
                            candidate_side = "SHORT"
                            drivers.append(
                                f"structural_trend_v2 SHORT setup: 4h ADX={adx_4h:.1f}, 1h EMA20 dist=-{signed_dist_atr:.2f}x ATR, "
                                f"-DI/+DI spread={mdi_1h - pdi_1h:+.1f}"
                            )
                        else:
                            analyst_flags.append(
                                f"Composite score ({score:+.2f}) or DI margin (+DI={pdi_1h}, -DI={mdi_1h}, min spread {_STV2_DI_SPREAD_MIN:.1f}) insufficient."
                            )
            else:
                if score >= 2.0 and htf_bias != "bearish":
                    candidate_side = "LONG"
                elif score <= -2.0 and htf_bias != "bullish":
                    candidate_side = "SHORT"

            if candidate_side is not None:
                mark = market.mark_price
                if use_regime_strategy:
                    base_stop_mult = max(self.risk_config.atr_stop_multiplier, 2.2)
                    tp_mult = max(2.8, self.risk_config.min_rr_ratio + 0.8)
                    max_tp_swing_rr = 3.8
                elif use_structural_v2:
                    base_stop_mult = max(self.risk_config.atr_stop_multiplier, _STV2_STOP_ATR)
                    tp_mult = max(_STV2_TP_RR, self.risk_config.min_rr_ratio + 2.0)
                    max_tp_swing_rr = _STV2_MAX_TP_SWING_RR
                elif use_ranging_strategy:
                    base_stop_mult = _RMR_STOP_ATR
                    tp_mult = _RMR_MIN_RR
                    max_tp_swing_rr = 2.0
                else:
                    base_stop_mult = self.risk_config.atr_stop_multiplier
                    tp_mult = max(_DEFAULT_RR_TARGET_MULTIPLIER, self.risk_config.min_rr_ratio + 0.2)
                    max_tp_swing_rr = 3.5

                if candidate_side == "LONG":
                    raw_sl = mark - base_stop_mult * atr_val
                    cand_sl = raw_sl
                    if use_regime_strategy and tf_1h is not None and tf_1h.recent_swing_low is not None:
                        structural_sl = tf_1h.recent_swing_low - 0.15 * atr_val
                        if 0.0 < (mark - structural_sl) <= 2.8 * atr_val:
                            cand_sl = min(raw_sl, structural_sl)
                    elif use_structural_v2 and tf_1h is not None and tf_1h.recent_swing_low is not None:
                        structural_sl = tf_1h.recent_swing_low - 0.20 * atr_val
                        if 0.0 < (mark - structural_sl) <= _STV2_SWING_STOP_MAX_ATR * atr_val:
                            cand_sl = min(raw_sl, structural_sl)
                    stop_dist = mark - cand_sl
                    if use_ranging_strategy and tf_1h is not None and tf_1h.ema_20 is not None:
                        # Mean-reversion target = EMA-20; enforce minimum R:R.
                        cand_tp = tf_1h.ema_20
                        rr_achieved = (cand_tp - mark) / stop_dist if stop_dist > 0 else 0.0
                        if rr_achieved < _RMR_MIN_RR:
                            # TP too close: extend to minimum R:R instead.
                            cand_tp = mark + _RMR_MIN_RR * stop_dist
                    else:
                        cand_tp = mark + tp_mult * stop_dist
                        if tf_4h and tf_4h.recent_swing_high is not None and stop_dist > 0.0:
                            swing_rr = (tf_4h.recent_swing_high - mark) / stop_dist
                            if tp_mult <= swing_rr <= max_tp_swing_rr:
                                cand_tp = tf_4h.recent_swing_high
                    if cand_sl > 0.0 and cand_tp > mark and stop_dist > 0.0:
                        stop_atr_mult = stop_dist / atr_val
                        analyst_stance = "LONG"
                        entry_price = mark
                        stop_loss = cand_sl
                        take_profit = cand_tp
                        invalidation_condition = (
                            f"LONG invalidated if {symbol} trades <= {cand_sl:.4f} "
                            f"({stop_atr_mult:.2f}x {atr_tf} ATR below entry)."
                        )
                    else:
                        analyst_flags.append("Computed LONG stop-loss is non-positive; skipping trade.")
                else:  # SHORT
                    raw_sl = mark + base_stop_mult * atr_val
                    cand_sl = raw_sl
                    if use_regime_strategy and tf_1h is not None and tf_1h.recent_swing_high is not None:
                        structural_sl = tf_1h.recent_swing_high + 0.15 * atr_val
                        if 0.0 < (structural_sl - mark) <= 2.8 * atr_val:
                            cand_sl = max(raw_sl, structural_sl)
                    elif use_structural_v2 and tf_1h is not None and tf_1h.recent_swing_high is not None:
                        structural_sl = tf_1h.recent_swing_high + 0.20 * atr_val
                        if 0.0 < (structural_sl - mark) <= _STV2_SWING_STOP_MAX_ATR * atr_val:
                            cand_sl = max(raw_sl, structural_sl)
                    stop_dist = cand_sl - mark
                    if use_ranging_strategy and tf_1h is not None and tf_1h.ema_20 is not None:
                        # Mean-reversion target = EMA-20; enforce minimum R:R.
                        cand_tp = tf_1h.ema_20
                        rr_achieved = (mark - cand_tp) / stop_dist if stop_dist > 0 else 0.0
                        if rr_achieved < _RMR_MIN_RR:
                            cand_tp = mark - _RMR_MIN_RR * stop_dist
                    else:
                        cand_tp = mark - tp_mult * stop_dist
                        if tf_4h and tf_4h.recent_swing_low is not None and stop_dist > 0.0:
                            swing_rr = (mark - tf_4h.recent_swing_low) / stop_dist
                            if tp_mult <= swing_rr <= max_tp_swing_rr and tf_4h.recent_swing_low > 0.0:
                                cand_tp = tf_4h.recent_swing_low
                    if cand_tp > 0.0 and cand_sl > mark and stop_dist > 0.0:
                        stop_atr_mult = stop_dist / atr_val
                        analyst_stance = "SHORT"
                        entry_price = mark
                        stop_loss = cand_sl
                        take_profit = cand_tp
                        invalidation_condition = (
                            f"SHORT invalidated if {symbol} trades >= {cand_sl:.4f} "
                            f"({stop_atr_mult:.2f}x {atr_tf} ATR above entry)."
                        )
                    else:
                        analyst_flags.append("Computed SHORT take-profit is non-positive; skipping trade.")

        if analyst_stance == "PASS":
            block_reasons = [f for f in analyst_flags if not f.startswith("Whale bagholder warning")]
            block_reason_txt = f"{block_reasons[-1]} " if block_reasons else ""
            analyst_thesis = (
                f"PASS on {symbol} ({self.strategy_profile}) at mark ${market.mark_price:,.4f} "
                f"(composite score {score:+.2f}, 1h regime={regime_1h}): {block_reason_txt}"
                f"(insufficient multi-timeframe alignment, regime quality, or structural edge for a >= {self.risk_config.min_rr_ratio:.1f}R setup)."
            )
        else:
            assert entry_price is not None and stop_loss is not None and take_profit is not None
            used_stop_mult = abs(entry_price - stop_loss) / atr_val if atr_val else self.risk_config.atr_stop_multiplier
            rr_preview = abs(take_profit - entry_price) / abs(entry_price - stop_loss)
            analyst_thesis = (
                f"{analyst_stance} {symbol} ({self.strategy_profile}) at mark ${entry_price:,.4f} "
                f"(score {score:+.2f}, regime={regime_1h}): "
                f"4h={htf_bias}, 1h={tf_1h.trend_bias if tf_1h else 'n/a'}, "
                f"SL=${stop_loss:,.4f} ({used_stop_mult:.2f}x {atr_tf} ATR), "
                f"TP=${take_profit:,.4f} ({rr_preview:.2f}R), funding={funding_ann:+.1f}% APR."
            )

        analyst_opinion = AgentOpinion(
            agent_id=str(self.analyst_config["id"]),
            agent_name=str(self.analyst_config["name"]),
            role="analyst",
            stance=analyst_stance,
            thesis=analyst_thesis,
            key_drivers=drivers,
            risk_flags=analyst_flags,
            invalidation_triggers=[invalidation_condition],
            raw_metrics_used={
                "strategy_profile": self.strategy_profile,
                "composite_score": round(score, 3),
                "regime_1h": regime_1h,
                "adx_1h": adx_1h,
                "efficiency_ratio_1h": er_1h,
                "atr_expansion_ratio_1h": tf_1h.atr_expansion_ratio if tf_1h else None,
                "mark_price": market.mark_price,
                "funding_rate_hourly": funding_hr,
                "funding_rate_annualized_pct": funding_ann,
                "open_interest_usd": market.open_interest_usd,
                "atr_14": atr_val,
                "atr_pct": atr_pct,
                "atr_timeframe": atr_tf,
                "orderbook_imbalance": ob.imbalance_ratio,
                "spread_bps": ob.spread_bps,
                "whale_net_notional_usd": net_whale,
                "whale_healthy_net_notional_usd": healthy_net_whale,
                "whale_directional_long_notional_usd": directional_long,
                "whale_directional_short_notional_usd": directional_short,
                "whale_directional_in_profit_long_notional_usd": directional_in_profit_long,
                "whale_directional_in_profit_short_notional_usd": directional_in_profit_short,
                "whale_directional_healthy_net_notional_usd": directional_healthy_net,
                "whale_market_maker_net_notional_usd": market_maker_net,
                "whale_deltas_count": len(symbol_whale_deltas),
                "whale_in_profit_long_notional_usd": in_profit_long,
                "whale_underwater_long_notional_usd": underwater_long,
                "whale_in_profit_short_notional_usd": in_profit_short,
                "whale_underwater_short_notional_usd": underwater_short,
                "whale_long_total_upnl_usd": long_total_upnl,
                "whale_short_total_upnl_usd": short_total_upnl,
                "whale_net_upnl_usd": net_upnl_whale,
                "whale_underwater_long_pct": underwater_long_pct,
                "whale_underwater_short_pct": underwater_short_pct,
                "whale_bagholder_warning": bagholder_warning,
                "whale_signal_quality": signal_quality,
            },
        )

        # --- Stage 2: Deterministic Bear Skeptic ---
        skeptic_drivers: list[str] = []
        skeptic_flags: list[str] = []
        skeptic_invalidations: list[str] = []
        veto_reasons: list[str] = []
        caution_flags: list[str] = []

        # Global market hazard observations (apply even on PASS)
        if abs(funding_hr) >= _FUNDING_EXTREME_HOURLY:
            crowded_side = "LONGs" if funding_hr > 0 else "SHORTs"
            msg = (
                f"Extreme funding crowding detected: {crowded_side} paying "
                f"{funding_hr * 100:.4f}%/hr ({funding_ann:+.1f}% APR) on ${market.open_interest_usd:,.0f} OI."
            )
            skeptic_flags.append(msg)
            skeptic_drivers.append(msg)

        if ob.spread_bps >= _SPREAD_VETO_BPS:
            msg = f"Severe spread widening ({ob.spread_bps:.2f} bps >= {_SPREAD_VETO_BPS:.1f} bps)."
            skeptic_flags.append(msg)
            veto_reasons.append(msg)
        elif ob.spread_bps >= _SPREAD_CAUTION_BPS:
            msg = f"Elevated bid-ask spread ({ob.spread_bps:.2f} bps) increases execution slippage."
            skeptic_flags.append(msg)
            caution_flags.append(msg)

        top_depth_usd = ob.bid_notional_top_n + ob.ask_notional_top_n
        if top_depth_usd < 50_000.0:
            msg = f"Thin top-{ob.levels} orderbook depth (${top_depth_usd:,.0f} combined notional)."
            skeptic_flags.append(msg)
            caution_flags.append(msg)

        if atr_pct is not None:
            if atr_pct >= _ATR_PCT_VETO:
                msg = f"Extreme volatility shock: {atr_tf} ATR is {atr_pct:.2f}% of price (>= {_ATR_PCT_VETO:.1f}%)."
                skeptic_flags.append(msg)
                veto_reasons.append(msg)
            elif atr_pct >= _ATR_PCT_CAUTION:
                msg = f"High volatility regime: {atr_tf} ATR is {atr_pct:.2f}% of price; elevated whipsaw risk."
                skeptic_flags.append(msg)
                caution_flags.append(msg)

        if snapshot.warnings:
            skeptic_flags.append(f"Snapshot carries {len(snapshot.warnings)} upstream data warning(s).")
        if (use_regime_strategy or use_structural_v2) and tf_1h is not None and regime_1h == "ranging":
            msg = (
                f"Choppy/ranging 1h regime (ADX={adx_1h:.1f}, ER={er_1h:.2f}): "
                f"mean-reversion whipsaw hazard."
            )
            skeptic_flags.append(msg)
            if analyst_stance in ("LONG", "SHORT"):
                if adx_1h is not None and adx_1h < 18.0 and er_1h is not None and er_1h < 0.20:
                    veto_reasons.append(msg)
                else:
                    caution_flags.append(msg)
        failed_whales = [w.label or w.wallet for w in snapshot.whales if w.fetch_error]
        if failed_whales:
            skeptic_flags.append(
                f"Incomplete whale visibility: {len(failed_whales)} wallet(s) failed to fetch ({', '.join(failed_whales[:3])})."
            )
        if is_bagholder_regime and raw_dominant_side is not None and analyst_stance == "PASS":
            dom_uw_pct = underwater_long_pct if raw_dominant_side == "LONG" else underwater_short_pct
            dom_upnl = long_total_upnl if raw_dominant_side == "LONG" else short_total_upnl
            skeptic_flags.append(
                f"Underwater whale bagholders on {symbol}: dominant {raw_dominant_side} side is "
                f"{dom_uw_pct * 100:.1f}% underwater (uPnL ${dom_upnl:+,.0f}, in-profit net ${healthy_net_whale:+,.0f})."
            )

        # Directional stress-tests when Analyst proposed LONG or SHORT
        if analyst_stance in ("LONG", "SHORT"):
            assert entry_price is not None and stop_loss is not None and atr_val is not None

            # 1. Adverse funding crowding
            adverse_funding = funding_hr if analyst_stance == "LONG" else -funding_hr
            if adverse_funding >= _FUNDING_EXTREME_HOURLY:
                msg = (
                    f"Adverse funding crowding VETO: {analyst_stance} pays "
                    f"{funding_hr * 100:.4f}%/hr ({funding_ann:+.1f}% APR) into ${market.open_interest_usd:,.0f} OI."
                )
                veto_reasons.append(msg)
                skeptic_invalidations.append("Funding rate fails to cool below 0.05%/hr; squeeze/flush risk acute.")
            elif adverse_funding >= _FUNDING_CAUTION_HOURLY:
                msg = (
                    f"Elevated adverse funding: {analyst_stance} pays "
                    f"{funding_hr * 100:.4f}%/hr ({funding_ann:+.1f}% APR); crowded positioning."
                )
                skeptic_flags.append(msg)
                caution_flags.append(msg)

            # 2a. Underwater Bagholder Overhang (entering alongside trapped underwater whales)
            if is_bagholder_regime and raw_dominant_side == analyst_stance:
                if analyst_stance == "LONG":
                    msg = (
                        f"Underwater bagholder overhang: {underwater_long_pct * 100:.1f}% of tracked LONG "
                        f"whale notional (${underwater_long:,.0f}/${long_whale:,.0f}, uPnL ${long_total_upnl:+,.0f}) "
                        f"is underwater — overhead breakeven supply & capitulation risk."
                    )
                    inval_msg = (
                        f"Trapped LONG whale cohort (uPnL ${long_total_upnl:+,.0f}) sells into rallies or capitulates."
                    )
                else:
                    msg = (
                        f"Underwater bagholder overhang: {underwater_short_pct * 100:.1f}% of tracked SHORT "
                        f"whale notional (${underwater_short:,.0f}/${short_whale:,.0f}, uPnL ${short_total_upnl:+,.0f}) "
                        f"is underwater — short-squeeze capitulation risk."
                    )
                    inval_msg = (
                        f"Trapped SHORT whale cohort (uPnL ${short_total_upnl:+,.0f}) forced to cover into upside squeeze."
                    )
                skeptic_flags.append(msg)
                skeptic_drivers.append(msg)
                caution_flags.append(msg)
                skeptic_invalidations.append(inval_msg)

            # 2b. In-Profit Whale Divergence (winning directional whales positioned against
            #     the proposed trade, even when raw notional appears aligned due to bagholders)
            contrary_in_profit = (
                eff_in_profit_short if analyst_stance == "LONG" else eff_in_profit_long
            )
            aligned_in_profit = (
                eff_in_profit_long if analyst_stance == "LONG" else eff_in_profit_short
            )
            healthy_contrary_excess = contrary_in_profit - aligned_in_profit
            in_profit_divergence_triggered = False

            if (
                healthy_contrary_excess >= _WHALE_CAUTION_DIFF_USD
                and contrary_in_profit > aligned_in_profit * 1.5
            ):
                in_profit_divergence_triggered = True
                contrary_upnl = short_total_upnl if analyst_stance == "LONG" else long_total_upnl
                msg = (
                    f"In-profit whale divergence: winning directional Hyperliquid whales hold "
                    f"${contrary_in_profit:,.0f} against {analyst_stance} vs ${aligned_in_profit:,.0f} aligned "
                    f"(directional healthy net ${eff_healthy_net:+,.0f}, contrary side uPnL ${contrary_upnl:+,.0f})."
                )
                skeptic_flags.append(msg)
                skeptic_drivers.append(msg)
                skeptic_invalidations.append(
                    f"In-profit whale cohort holds >${healthy_contrary_excess:,.0f} net exposure opposing {analyst_stance}."
                )
                if healthy_contrary_excess >= _WHALE_VETO_DIFF_USD or (
                    healthy_contrary_excess >= 1_000_000.0
                    and contrary_in_profit >= aligned_in_profit * 2.5
                ):
                    veto_reasons.append(msg)
                else:
                    caution_flags.append(msg)

            # 2c. Raw Contrary Whale Positioning (when not already flagged via in-profit divergence)
            if not in_profit_divergence_triggered and total_whale >= _WHALE_MIN_TOTAL_USD:
                contrary_usd = short_whale if analyst_stance == "LONG" else long_whale
                aligned_usd = long_whale if analyst_stance == "LONG" else short_whale
                contrary_excess = contrary_usd - aligned_usd
                if contrary_excess >= _WHALE_CAUTION_DIFF_USD and contrary_usd > aligned_usd * 1.5:
                    msg = (
                        f"Contrary whale divergence: Hyperliquid whales hold ${contrary_usd:,.0f} "
                        f"against {analyst_stance} vs ${aligned_usd:,.0f} aligned (net ${net_whale:+,.0f})."
                    )
                    skeptic_flags.append(msg)
                    skeptic_drivers.append(msg)
                    skeptic_invalidations.append(
                        f"Tracked whale cohort maintains >${contrary_excess:,.0f} net counter-exposure."
                    )
                    if contrary_excess >= _WHALE_VETO_DIFF_USD or (
                        contrary_excess >= 1_000_000.0 and contrary_usd >= aligned_usd * 2.5
                    ):
                        veto_reasons.append(msg)
                    else:
                        caution_flags.append(msg)

            # 3. Timeframe conflict
            if (analyst_stance == "LONG" and htf_bias == "bearish") or (
                analyst_stance == "SHORT" and htf_bias == "bullish"
            ):
                msg = f"Counter-trend HTF conflict: proposing {analyst_stance} against 4h {htf_bias} bias."
                skeptic_flags.append(msg)
                veto_reasons.append(msg)

            if tf_15m is not None:
                if (analyst_stance == "LONG" and tf_15m.trend_bias == "bearish") or (
                    analyst_stance == "SHORT" and tf_15m.trend_bias == "bullish"
                ):
                    msg = f"LTF momentum divergence: 15m trend is {tf_15m.trend_bias} against {analyst_stance}."
                    skeptic_flags.append(msg)
                    caution_flags.append(msg)

            # 4. Opposing orderbook skew
            if (analyst_stance == "LONG" and ob.imbalance_ratio <= -0.35) or (
                analyst_stance == "SHORT" and ob.imbalance_ratio >= 0.35
            ):
                msg = (
                    f"Orderbook pressure opposes {analyst_stance}: "
                    f"imbalance={ob.imbalance_ratio:+.2f} (bid ${ob.bid_notional_top_n:,.0f} vs ask ${ob.ask_notional_top_n:,.0f})."
                )
                skeptic_flags.append(msg)
                caution_flags.append(msg)

            # 5. Liquidity sweep / stop-hunt proximity on 1h swings
            if tf_1h is not None:
                if analyst_stance == "LONG":
                    if (
                        tf_1h.recent_swing_high is not None
                        and 0.0 <= (tf_1h.recent_swing_high - entry_price) <= 0.3 * atr_val
                    ):
                        msg = (
                            f"Resistance chase trap: LONG entry ${entry_price:,.4f} is within 0.3x ATR "
                            f"of 1h swing high (${tf_1h.recent_swing_high:,.4f})."
                        )
                        skeptic_flags.append(msg)
                        caution_flags.append(msg)
                    if (
                        tf_1h.recent_swing_low is not None
                        and tf_1h.recent_swing_low < stop_loss < entry_price
                    ):
                        msg = (
                            f"Stop-hunt exposure: LONG SL (${stop_loss:,.4f}) sits above 1h swing low "
                            f"(${tf_1h.recent_swing_low:,.4f}), inviting a wick sweep."
                        )
                        skeptic_flags.append(msg)
                        caution_flags.append(msg)
                        skeptic_invalidations.append(
                            f"Wick sweep below 1h swing low ${tf_1h.recent_swing_low:,.4f}."
                        )
                else:  # SHORT
                    if (
                        tf_1h.recent_swing_low is not None
                        and 0.0 <= (entry_price - tf_1h.recent_swing_low) <= 0.3 * atr_val
                    ):
                        msg = (
                            f"Support chase trap: SHORT entry ${entry_price:,.4f} is within 0.3x ATR "
                            f"of 1h swing low (${tf_1h.recent_swing_low:,.4f})."
                        )
                        skeptic_flags.append(msg)
                        caution_flags.append(msg)
                    if (
                        tf_1h.recent_swing_high is not None
                        and entry_price < stop_loss < tf_1h.recent_swing_high
                    ):
                        msg = (
                            f"Stop-hunt exposure: SHORT SL (${stop_loss:,.4f}) sits below 1h swing high "
                            f"(${tf_1h.recent_swing_high:,.4f}), inviting a squeeze wick."
                        )
                        skeptic_flags.append(msg)
                        caution_flags.append(msg)
                        skeptic_invalidations.append(
                            f"Squeeze wick above 1h swing high ${tf_1h.recent_swing_high:,.4f}."
                        )

        # Deduplicate preserving order
        skeptic_flags = list(dict.fromkeys(skeptic_flags))
        skeptic_drivers = list(dict.fromkeys(skeptic_drivers or skeptic_flags[:3]))

        vetoed = False
        if analyst_stance == "PASS":
            skeptic_verdict: Literal["PROCEED", "CAUTION", "VETO"] = (
                "CAUTION" if skeptic_flags else "PROCEED"
            )
            skeptic_thesis = (
                f"Confirmed Analyst PASS on {symbol}; "
                + (f"{len(skeptic_flags)} market risk flag(s) observed." if skeptic_flags else "no acute structural traps.")
            )
        elif veto_reasons or len(caution_flags) >= 3:
            vetoed = True
            skeptic_verdict = "VETO"
            trigger_summary = "; ".join(veto_reasons) if veto_reasons else (
                f"{len(caution_flags)} compounding caution flags triggered veto"
            )
            skeptic_thesis = f"VETO {analyst_stance} on {symbol}: {trigger_summary}."
            notes.append(f"Bear Skeptic VETO downgraded {symbol} {analyst_stance} to PASS: {trigger_summary}")
        elif caution_flags:
            skeptic_verdict = "CAUTION"
            skeptic_thesis = (
                f"CAUTION on {symbol} {analyst_stance}: {len(caution_flags)} risk flag(s) noted "
                f"({caution_flags[0]})."
            )
        else:
            skeptic_verdict = "PROCEED"
            skeptic_thesis = (
                f"PROCEED on {symbol} {analyst_stance}: no severe funding crowding, contrary whale "
                f"divergence, or liquidity trap detected."
            )

        skeptic_opinion = AgentOpinion(
            agent_id=str(self.skeptic_config["id"]),
            agent_name=str(self.skeptic_config["name"]),
            role="skeptic",
            stance=skeptic_verdict,
            thesis=skeptic_thesis,
            key_drivers=skeptic_drivers,
            risk_flags=skeptic_flags,
            invalidation_triggers=skeptic_invalidations or [invalidation_condition],
            raw_metrics_used={
                "funding_rate_hourly": funding_hr,
                "funding_rate_annualized_pct": funding_ann,
                "open_interest_usd": market.open_interest_usd,
                "spread_bps": ob.spread_bps,
                "orderbook_imbalance": ob.imbalance_ratio,
                "whale_long_usd": long_whale,
                "whale_short_usd": short_whale,
                "whale_net_usd": net_whale,
                "whale_in_profit_long_usd": in_profit_long,
                "whale_underwater_long_usd": underwater_long,
                "whale_in_profit_short_usd": in_profit_short,
                "whale_underwater_short_usd": underwater_short,
                "whale_healthy_net_usd": healthy_net_whale,
                "whale_directional_healthy_net_usd": directional_healthy_net,
                "whale_directional_in_profit_long_usd": directional_in_profit_long,
                "whale_directional_in_profit_short_usd": directional_in_profit_short,
                "whale_market_maker_net_usd": market_maker_net,
                "whale_deltas_count": len(symbol_whale_deltas),
                "whale_long_total_upnl_usd": long_total_upnl,
                "whale_short_total_upnl_usd": short_total_upnl,
                "whale_net_upnl_usd": net_upnl_whale,
                "whale_underwater_long_pct": underwater_long_pct,
                "whale_underwater_short_pct": underwater_short_pct,
                "whale_bagholder_warning": bagholder_warning,
                "whale_signal_quality": signal_quality,
                "veto_count": len(veto_reasons),
                "caution_count": len(caution_flags),
            },
        )

        final_side: Literal["LONG", "SHORT", "PASS"] = "PASS" if vetoed else analyst_stance
        if final_side == "PASS":
            proposal = TradeProposal(
                symbol=symbol,
                side="PASS",
                entry_price=None,
                stop_loss=None,
                take_profit=None,
                requested_leverage=requested_leverage,
                atr_value=atr_val,
                atr_timeframe=atr_tf,
                thesis=skeptic_thesis if vetoed else analyst_thesis,
                invalidation_condition=invalidation_condition,
                source_mode="deterministic_fallback",
            )
        else:
            proposal = TradeProposal(
                symbol=symbol,
                side=final_side,
                entry_price=entry_price,
                stop_loss=stop_loss,
                take_profit=take_profit,
                requested_leverage=requested_leverage,
                atr_value=atr_val,
                atr_timeframe=atr_tf,
                thesis=analyst_thesis,
                invalidation_condition=invalidation_condition,
                source_mode="deterministic_fallback",
            )

        return DebateResult(
            symbol=symbol,
            analysis_mode="deterministic_fallback",
            provider_used="deterministic",
            analyst_opinion=analyst_opinion,
            skeptic_opinion=skeptic_opinion,
            vetoed_by_skeptic=vetoed,
            proposal=proposal,
            notes=notes,
        )

    def analyze_symbol(
        self,
        snapshot: MarketWhaleSnapshot,
        symbol: str,
        requested_leverage: float = 3.0,
    ) -> DebateResult:
        """Analyze one perpetual symbol from `snapshot` through Analyst + Bear Skeptic."""
        target = symbol.strip().upper()
        if target not in snapshot.markets:
            available = ", ".join(sorted(snapshot.markets.keys())) or "none"
            raise KeyError(f"Symbol {target!r} not present in MarketWhaleSnapshot (available: {available}).")

        notes: list[str] = []
        provider, model_id, resolution_note = self._resolve_provider()
        if resolution_note:
            notes.append(resolution_note)

        if provider != "deterministic":
            assert model_id is not None
            try:
                result = self._run_llm_debate(
                    snapshot=snapshot,
                    symbol=target,
                    requested_leverage=requested_leverage,
                    provider=provider,
                    model_id=model_id,
                )
                if notes:
                    result.notes = notes + result.notes
                return result
            except LLMProviderError as exc:
                if not self.allow_fallback:
                    raise
                notes.append(
                    f"LLM call failed ({provider}:{model_id}): {exc}. "
                    f"Fell back to deterministic rule-based engine."
                )

        return self._run_deterministic_debate(
            snapshot=snapshot,
            symbol=target,
            requested_leverage=requested_leverage,
            notes=notes,
        )

    def analyze_all(
        self,
        snapshot: MarketWhaleSnapshot,
        requested_leverage: float = 3.0,
    ) -> dict[str, DebateResult]:
        """Analyze every symbol present in `snapshot.markets`."""
        results: dict[str, DebateResult] = {}
        for symbol in snapshot.symbols:
            sym = symbol.strip().upper()
            if sym in snapshot.markets:
                results[sym] = self.analyze_symbol(
                    snapshot=snapshot,
                    symbol=sym,
                    requested_leverage=requested_leverage,
                )
        for sym in snapshot.markets:
            if sym not in results:
                results[sym] = self.analyze_symbol(
                    snapshot=snapshot,
                    symbol=sym,
                    requested_leverage=requested_leverage,
                )
        return results


__all__ = [
    "ANALYST_CONFIG_FILENAME",
    "AITradingDesk",
    "DEFAULT_CLOUD_TIMEOUT_SECONDS",
    "DEFAULT_CONFIGS_DIR",
    "DEFAULT_OLLAMA_NUM_PREDICT",
    "DEFAULT_OLLAMA_TIMEOUT_SECONDS",
    "LLMProviderError",
    "SKEPTIC_CONFIG_FILENAME",
    "SUPPORTED_STRATEGY_PROFILES",
    "load_agent_config",
]
