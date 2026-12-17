"""Evaluate active rules once per successful ingestion cycle."""

import asyncio
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from custom.data.hyperliquid import fetch_universe_screener
from custom.engine.alerts import evaluate_rule_condition
from custom.logging import get_logger
from custom.storage.models import UserAlertRule
from custom.storage.repositories import WatchlistAlertRepository

logger = get_logger(__name__)


async def evaluate_active_alerts(
    factory: async_sessionmaker[AsyncSession], markets: dict[str, dict[str, Any]]
) -> int:
    active = select(UserAlertRule).where(UserAlertRule.is_active.is_(True)).order_by(UserAlertRule.id)
    async with factory() as session:
        rules = (await session.scalars(active)).all()
    if not rules:
        return 0

    quotes = {}
    # One shared request for all non-ingested symbols and 24h changes.
    if any(r.symbol not in markets or r.condition.startswith("CHANGE_24H") for r in rules):
        try:
            rows = await asyncio.to_thread(fetch_universe_screener)
            quotes = {q["symbol"].upper(): q for q in rows}
        except Exception as exc:
            logger.warning("Alert screener unavailable, using fresh ingested marks only: %r", exc)
    for symbol, market in markets.items():
        quotes[symbol] = {
            **quotes.get(symbol, {}),
            **market,
            "funding_rate_annualized_pct": market["funding_rate_hourly"] * 24 * 365 * 100,
        }

    count = 0
    async with factory() as session:
        repo = WatchlistAlertRepository(session)
        for rule in rules:
            quote = quotes.get(rule.symbol)
            if not quote:
                continue
            matched, value, message = evaluate_rule_condition(rule.condition, rule.threshold, quote)
            if matched and value is not None:
                event = await repo.record_trigger(
                    user_id=rule.user_id, rule=rule, observed_value=value, message=message
                )
                count += int(event is not None)
        await session.commit()
    return count
