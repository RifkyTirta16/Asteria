"""Shared market data and whale snapshots."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import func, select

from custom.storage.models import (
    ExchangeFlowSnapshot,
    MarketSnapshot,
    OrderbookL2Snapshot,
    WhaleDeltaEvent,
    WhalePositionSnapshot,
)
from custom.storage.repos.base import RepositoryBase


class SnapshotRepository(RepositoryBase):
    async def add_market_snapshot(
        self,
        *,
        symbol: str,
        source: str,
        mark_price: float,
        recorded_at_utc: datetime | None = None,
        funding_rate_hourly: float = 0.0,
        open_interest_usd: float = 0.0,
        volume_24h_usd: float = 0.0,
        spread_bps: float = 0.0,
        imbalance_ratio: float = 0.0,
        regime_1h: Optional[str] = None,
        raw_json: Optional[dict] = None,
    ) -> MarketSnapshot:
        row = MarketSnapshot(
            symbol=symbol.upper(),
            source=source,
            mark_price=mark_price,
            recorded_at_utc=recorded_at_utc,
            funding_rate_hourly=funding_rate_hourly,
            open_interest_usd=open_interest_usd,
            volume_24h_usd=volume_24h_usd,
            spread_bps=spread_bps,
            imbalance_ratio=imbalance_ratio,
            regime_1h=regime_1h,
            raw_json=raw_json or {},
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def latest_market(self, symbol: str) -> Optional[MarketSnapshot]:
        result = await self.session.execute(
            select(MarketSnapshot)
            .where(MarketSnapshot.symbol == symbol.upper())
            .order_by(MarketSnapshot.recorded_at_utc.desc(), MarketSnapshot.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_market_history(self, symbol: str, limit: int = 200) -> list[MarketSnapshot]:
        safe_limit = max(1, min(int(limit), 2000))
        result = await self.session.execute(
            select(MarketSnapshot)
            .where(MarketSnapshot.symbol == symbol.upper())
            .order_by(MarketSnapshot.recorded_at_utc.desc(), MarketSnapshot.id.desc())
            .limit(safe_limit)
        )
        rows = list(result.scalars().all())
        rows.reverse()
        return rows

    async def latest_orderbook(self, symbol: str) -> Optional[OrderbookL2Snapshot]:
        result = await self.session.execute(
            select(OrderbookL2Snapshot)
            .where(OrderbookL2Snapshot.symbol == symbol.upper())
            .order_by(OrderbookL2Snapshot.recorded_at_utc.desc(), OrderbookL2Snapshot.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def latest_whales(self, limit: int = 50) -> list[WhalePositionSnapshot]:
        safe_limit = max(1, min(int(limit), 200))
        subq = (
            select(
                WhalePositionSnapshot.address,
                func.max(WhalePositionSnapshot.id).label("max_id"),
            )
            .group_by(WhalePositionSnapshot.address)
            .subquery()
        )
        result = await self.session.execute(
            select(WhalePositionSnapshot)
            .join(subq, WhalePositionSnapshot.id == subq.c.max_id)
            .order_by(WhalePositionSnapshot.total_notional_usd.desc())
            .limit(safe_limit)
        )
        return list(result.scalars().all())

    async def list_whale_deltas(self, limit: int = 50, symbol: Optional[str] = None) -> list[WhaleDeltaEvent]:
        safe_limit = max(1, min(int(limit), 500))
        stmt = select(WhaleDeltaEvent)
        if symbol:
            stmt = stmt.where(WhaleDeltaEvent.symbol == symbol.upper())
        stmt = stmt.order_by(WhaleDeltaEvent.recorded_at_utc.desc(), WhaleDeltaEvent.id.desc()).limit(
            safe_limit
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def add_exchange_flow(
        self,
        *,
        status: str,
        net_inflow_eth: Optional[float] = None,
        net_inflow_usd_stablecoins: Optional[float] = None,
        raw_json: Optional[dict] = None,
    ) -> ExchangeFlowSnapshot:
        row = ExchangeFlowSnapshot(
            status=status,
            net_inflow_eth=net_inflow_eth,
            net_inflow_usd_stablecoins=net_inflow_usd_stablecoins,
            raw_json=raw_json or {},
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def latest_exchange_flow(self) -> Optional[ExchangeFlowSnapshot]:
        result = await self.session.execute(
            select(ExchangeFlowSnapshot)
            .order_by(ExchangeFlowSnapshot.recorded_at_utc.desc(), ExchangeFlowSnapshot.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def add_orderbook_l2(
        self,
        *,
        symbol: str,
        best_bid: float,
        best_ask: float,
        spread_bps: float = 0.0,
        imbalance_ratio: float = 0.0,
        bid_depth_usd: float = 0.0,
        ask_depth_usd: float = 0.0,
        raw_json: Optional[dict] = None,
    ) -> OrderbookL2Snapshot:
        row = OrderbookL2Snapshot(
            symbol=symbol.upper(),
            best_bid=best_bid,
            best_ask=best_ask,
            spread_bps=spread_bps,
            imbalance_ratio=imbalance_ratio,
            bid_depth_usd=bid_depth_usd,
            ask_depth_usd=ask_depth_usd,
            raw_json=raw_json or {},
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def add_whale_position(
        self,
        *,
        address: str,
        label: str,
        wallet_type: str,
        account_value_usd: float,
        total_notional_usd: float,
        positions_json: list,
        fetch_error: Optional[str] = None,
    ) -> WhalePositionSnapshot:
        row = WhalePositionSnapshot(
            address=address,
            label=label,
            wallet_type=wallet_type,
            account_value_usd=account_value_usd,
            total_notional_usd=total_notional_usd,
            positions_json=positions_json,
            fetch_error=fetch_error,
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def add_whale_delta(
        self,
        *,
        address: str,
        label: str,
        wallet_type: str,
        symbol: str,
        event_type: str,
        side: str,
        delta_notional_usd: float,
        new_notional_usd: float,
    ) -> WhaleDeltaEvent:
        row = WhaleDeltaEvent(
            address=address,
            label=label,
            wallet_type=wallet_type,
            symbol=symbol.upper(),
            event_type=event_type,
            side=side,
            delta_notional_usd=delta_notional_usd,
            new_notional_usd=new_notional_usd,
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row
