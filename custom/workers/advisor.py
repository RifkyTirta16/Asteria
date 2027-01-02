"""Optional BYOK veto. The provider never supplies prices, size, leverage or side."""

from __future__ import annotations

import asyncio
import json
import os

import httpx
from cryptography.exceptions import InvalidTag
from sqlalchemy import select

from custom.api.services.access import SESSION_ENCRYPTION
from custom.engine.models import TradeProposal
from custom.storage.models import AutomationDecision, AutomationDecisionEvaluation as Evaluation
from custom.storage.repositories import BYOKRepository
from custom.workers.autonomous_core import AIAdviceOutcome, _default_proposal_evaluator

MODELS = {"gemini": "gemini-3.5-flash-lite", "openai": "gpt-4o-mini", "deepseek": "deepseek-chat"}
OUTPUT_LIMIT = 64


async def request_vote(provider, secret, prompt, *, transport=None):
    model = MODELS[provider]
    if provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"x-goog-api-key": secret}
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": OUTPUT_LIMIT,
                "thinkingConfig": {"thinkingLevel": "MINIMAL"},
            },
        }
    else:
        url = {
            "openai": "https://api.openai.com/v1/chat/completions",
            "deepseek": "https://api.deepseek.com/chat/completions",
        }[provider]
        headers = {"Authorization": "Bearer " + secret}
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": OUTPUT_LIMIT,
        }
    async with (
        asyncio.timeout(12),
        httpx.AsyncClient(transport=transport, timeout=10, trust_env=False) as client,
    ):
        response = await client.post(url, headers=headers, json=body)
        response.raise_for_status()
        data = response.json()
    if provider == "gemini":
        parts = data["candidates"][0]["content"]["parts"]
        vote = "".join(
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and not p.get("thought")
        )
        if not vote.strip():
            raise ValueError("Empty Gemini vote")
        usage = data["usageMetadata"]
        inputs = usage["promptTokenCount"]
        outputs = usage["totalTokenCount"] - inputs
    else:
        vote = data["choices"][0]["message"]["content"]
        inputs = data["usage"]["prompt_tokens"]
        outputs = data["usage"]["completion_tokens"]
    if not all(type(n) is int and n > 0 for n in (inputs, outputs)):
        raise ValueError("Missing usage")
    return vote.strip() == "APPROVE", inputs, outputs


async def build_advisor(session, state, candle_close, regime, *, transport=None):
    provider = state.advisor_provider
    if not (
        state.ai_enabled
        and provider in MODELS
        and os.getenv("ASTERIA_MASTER_KEY")
        and (state.ai_daily_limit or 0) > 0
        and (state.ai_monthly_limit or 0) > 0
    ):
        return {}
    try:
        key = await BYOKRepository(session, SESSION_ENCRYPTION).decrypt_secret(state.user_id, provider)
    except InvalidTag, ValueError, RuntimeError:
        return {}
    if not key:
        return {}
    # Only already closed, verified trades belonging to this account. Never send journal prose.
    past = list(
        await session.scalars(
            select(Evaluation.pnl_after_fees_usd)
            .join(AutomationDecision, AutomationDecision.decision_id == Evaluation.decision_id)
            .where(
                AutomationDecision.symbol == state.symbol,
                AutomationDecision.timeframe == state.timeframe,
                AutomationDecision.regime == regime,
                AutomationDecision.strategy_name == state.strategy_name,
                AutomationDecision.strategy_version == state.strategy_version,
                Evaluation.account_id == state.account_id,
                Evaluation.user_id == state.user_id,
                Evaluation.method_version == "ledger_v1",
                Evaluation.evaluated_at < candle_close,
                Evaluation.pnl_after_fees_usd.is_not(None),
            )
            .order_by(Evaluation.evaluated_at.desc())
            .limit(20)
        )
    )

    async def advise(strategy, risk, snapshot, symbol):
        base = _default_proposal_evaluator(strategy, risk, snapshot, symbol)
        market = snapshot.markets[symbol]
        context = {
            "symbol": symbol,
            "side": base.side,
            "mark": market.mark_price,
            "sl": base.stop_loss,
            "tp": base.take_profit,
            "funding": market.funding_rate_hourly,
            "spread_bps": market.orderbook.spread_bps,
            "regime": market.timeframes["1h"].regime,
            "prior_closed_count": len(past),
            "prior_positive_count": sum(x > 0 for x in past),
        }
        prompt = (
            "Review a simulated trade. Reply only APPROVE to keep it, or HOLD to veto. "
            "If uncertain reply HOLD. " + json.dumps(context, allow_nan=False)
        )
        approved, inputs, outputs = await request_vote(provider, key, prompt, transport=transport)
        if not approved:
            base = TradeProposal(
                symbol=symbol, side="PASS", entry_price=market.mark_price, thesis="HOLD by AI advisor."
            )
        return AIAdviceOutcome(base, inputs, outputs, "APPROVE" if approved else "HOLD")

    return dict(
        ai_advisor_fn=advise,
        ai_provider=provider,
        ai_model=MODELS[provider],
        ai_max_output_tokens=OUTPUT_LIMIT,
    )
