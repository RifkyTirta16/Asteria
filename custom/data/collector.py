"""Unified data collector orchestrating Hyperliquid markets, whale wallets, deltas, and optional Etherscan flows."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Sequence

import httpx

from custom.data.hyperliquid import (
    DEFAULT_TIMEFRAMES,
    TimeframeLiteral,
    fetch_perp_markets,
)
from custom.data.schemas import (
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    WhaleDeltaEvent,
    WhaleWalletSnapshot,
)
from custom.data.whales import (
    WatchlistEntryInput,
    compute_whale_deltas,
    fetch_etherscan_exchange_flows,
    fetch_whale_watchlist,
    resolve_whale_watchlist_typed,
)

DEFAULT_SYMBOLS: tuple[str, ...] = ("BTC", "ETH", "SOL")


def collect_market_whale_snapshot(
    symbols: Optional[Sequence[str]] = None,
    whale_watchlist: Optional[Sequence[WatchlistEntryInput]] = None,
    include_etherscan: bool = True,
    client: Optional[httpx.Client] = None,
    *,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_TIMEFRAMES,
    lookback_candles: int = 100,
    orderbook_levels: int = 10,
    etherscan_lookback_hours: int = 24,
    etherscan_min_eth: float = 1.0,
    include_etherscan_stablecoins: bool = True,
    etherscan_min_stablecoin_usd: float = 10_000.0,
    previous_whales: Optional[Sequence[WhaleWalletSnapshot]] = None,
    whale_delta_min_usd: float = 10_000.0,
    timeout: float = 15.0,
) -> MarketWhaleSnapshot:
    """Collect a unified live `MarketWhaleSnapshot` synchronously.

    Combines:
    1. Hyperliquid perpetual market data (`metaAndAssetCtxs`, `l2Book`, multi-TF `candleSnapshot`).
    2. Hyperliquid whale/vault `clearinghouseState` snapshots with wallet role tags
       (`directional_whale`, `market_maker_vault`, `allocator_vault`) and optional deltas
       against `previous_whales`.
    3. Optional Etherscan V2 ETH + ERC-20 (`USDT`/`USDC`) exchange hot-wallet flows
       (honestly disabled if `ETHERSCAN_API_KEY` is unset).
    """
    requested_symbols = [
        s.strip().upper()
        for s in (symbols if symbols is not None else DEFAULT_SYMBOLS)
        if s and s.strip()
    ]
    if not requested_symbols:
        raise ValueError("symbols must contain at least one non-empty ticker")

    owns_client = client is None
    active_client = client if client is not None else httpx.Client(timeout=timeout)
    warnings: list[str] = []

    try:
        markets, market_warnings = fetch_perp_markets(
            requested_symbols,
            timeframes=timeframes,
            lookback_candles=lookback_candles,
            orderbook_levels=orderbook_levels,
            client=active_client,
            timeout=timeout,
        )
        warnings.extend(market_warnings)

        resolved_watchlist, watchlist_warnings = resolve_whale_watchlist_typed(whale_watchlist)
        warnings.extend(watchlist_warnings)

        whales = fetch_whale_watchlist(
            resolved_watchlist,
            client=active_client,
            timeout=timeout,
        )
        for whale in whales:
            if whale.fetch_error:
                warnings.append(
                    f"Whale fetch error for {whale.label} ({whale.wallet}): {whale.fetch_error}"
                )

        collected_at = datetime.now(timezone.utc)
        whale_deltas: list[WhaleDeltaEvent] = []
        if previous_whales is not None:
            whale_deltas = compute_whale_deltas(
                previous_whales,
                whales,
                min_delta_usd=whale_delta_min_usd,
                observed_at_utc=collected_at,
            )

        if include_etherscan:
            onchain_flows = fetch_etherscan_exchange_flows(
                lookback_hours=etherscan_lookback_hours,
                min_eth_amount=etherscan_min_eth,
                include_stablecoins=include_etherscan_stablecoins,
                min_stablecoin_usd=etherscan_min_stablecoin_usd,
                client=active_client,
                timeout=timeout,
            )
            if onchain_flows.status == "error" and onchain_flows.reason:
                warnings.append(f"Etherscan on-chain flow error: {onchain_flows.reason}")
        else:
            onchain_flows = OnChainFlowSummary(
                status="disabled_no_api_key",
                reason="Etherscan flow collection disabled by caller (include_etherscan=False)",
                lookback_hours=etherscan_lookback_hours,
                monitored_wallets=0,
                events=[],
                net_inflow_eth=None,
                net_inflow_usd_stablecoins=None,
            )

        return MarketWhaleSnapshot(
            schema_version="1.0.0",
            collected_at_utc=collected_at,
            source="hyperliquid_public_api",
            symbols=list(markets.keys()),
            markets=markets,
            whales=whales,
            whale_deltas=whale_deltas,
            onchain_flows=onchain_flows,
            warnings=warnings,
        )
    finally:
        if owns_client:
            active_client.close()


__all__ = [
    "DEFAULT_SYMBOLS",
    "collect_market_whale_snapshot",
]
