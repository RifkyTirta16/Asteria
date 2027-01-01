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

from custom.data.schemas import MarketWhaleSnapshot, TimeframeIndicators
from custom.engine.deterministic import _select_atr, evaluate_strategy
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
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_OLLAMA_TIMEOUT_SECONDS = 180.0
DEFAULT_OLLAMA_NUM_PREDICT = 512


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
        raise ValueError(f"Invalid OLLAMA_NUM_PREDICT={raw!r}: must be a positive integer.") from exc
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
    raise ValueError(f"Invalid OLLAMA_THINK={raw!r}: expected one of true/1/yes or false/0/no.")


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
            "net_inflow_usd_stablecoins": getattr(snapshot.onchain_flows, "net_inflow_usd_stablecoins", None),
            "event_count": len(snapshot.onchain_flows.events),
        },
        "snapshot_warnings": list(snapshot.warnings),
    }


def _safe_optional_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        parsed = float(value)
    except TypeError, ValueError:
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

        self.analyst_config: dict[str, Any] = load_agent_config(self.configs_dir / ANALYST_CONFIG_FILENAME)
        self.skeptic_config: dict[str, Any] = load_agent_config(self.configs_dir / SKEPTIC_CONFIG_FILENAME)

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
                raise ValueError(f"Invalid LLM_TIMEOUT_SECONDS={raw_env!r}: must be finite and > 0.")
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
            msg = f"Invalid LLM provider {requested!r} (supported: {', '.join(sorted(SUPPORTED_MODES))})."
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
                return (
                    "gemini",
                    os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL,
                    None,
                )
            if self._get_api_key("openai"):
                return "openai", os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini", None
            if self._get_api_key("deepseek"):
                return (
                    "deepseek",
                    os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat",
                    None,
                )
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
            return (
                "gemini",
                os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL,
                None,
            )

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
        ollama_num_predict = (
            _parse_ollama_num_predict() if provider == "ollama" else DEFAULT_OLLAMA_NUM_PREDICT
        )
        ollama_think = _parse_ollama_think() if provider == "ollama" else False

        owns_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=timeout_seconds)
        active_api_key = ""

        try:
            if provider == "gemini":
                api_key = self._get_api_key("gemini")
                active_api_key = api_key
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
                headers = {
                    "x-goog-api-key": api_key,
                    "Content-Type": "application/json",
                }
                generation_config: dict[str, Any] = {
                    "maxOutputTokens": max_tokens,
                    "responseMimeType": "application/json",
                }
                if model_id.startswith(("gemini-3", "gemini-4", "gemini-helium")):
                    generation_config["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
                else:
                    generation_config["temperature"] = temperature
                payload = {
                    "system_instruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                    "generationConfig": generation_config,
                }
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                body = resp.json()
                candidates = body.get("candidates") or []
                if not candidates:
                    raise LLMProviderError("Gemini response contained no candidates.")
                parts = (candidates[0].get("content") or {}).get("parts") or []
                raw_text = "".join(
                    str(p.get("text", ""))
                    for p in parts
                    if isinstance(p, dict) and not p.get("thought")
                )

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
            err_text = str(exc)
            if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                detail_msg = ""
                try:
                    err_body = exc.response.json()
                    if isinstance(err_body, dict):
                        err_obj = err_body.get("error")
                        if isinstance(err_obj, dict) and err_obj.get("message"):
                            detail_msg = str(err_obj["message"])
                        elif err_body.get("detail"):
                            detail_msg = str(err_body["detail"])
                except ValueError:
                    detail_msg = ""
                if detail_msg:
                    err_text = f"{err_text} — {detail_msg[:200]}"
            safe_err = _redact_secrets(err_text, (active_api_key,))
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
                    1 for d in getattr(snapshot, "whale_deltas", []) if d.symbol.upper() == symbol.upper()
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
                f"VETOED by Bear Skeptic: {skeptic_opinion.thesis}" if vetoed else analyst_opinion.thesis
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

        return evaluate_strategy(
            strategy_profile=self.strategy_profile,
            risk_config=self.risk_config,
            analyst_config=self.analyst_config,
            skeptic_config=self.skeptic_config,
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
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_OLLAMA_NUM_PREDICT",
    "DEFAULT_OLLAMA_TIMEOUT_SECONDS",
    "LLMProviderError",
    "SKEPTIC_CONFIG_FILENAME",
    "SUPPORTED_STRATEGY_PROFILES",
    "load_agent_config",
]
