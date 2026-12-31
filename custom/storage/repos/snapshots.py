"""Shared market data and whale snapshots."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import Text, cast, delete, func, select, update

from custom.storage.models import (
    ExchangeFlowSnapshot,
    MarketSnapshot,
    OrderbookL2Snapshot,
    WhaleDeltaEvent,
    WhalePositionSnapshot,
)
from custom.storage.repos.base import RepositoryBase, _utc_now


class SnapshotRepository(RepositoryBase):
    async def compact_observation(self, symbol: str, before: datetime) -> None:
        """Only compact older soak payloads. Preserve all price rows and other producers."""
        await self.session.execute(
            update(MarketSnapshot)
            .where(
                MarketSnapshot.symbol == symbol,
                MarketSnapshot.source == "m9_observe",
                MarketSnapshot.recorded_at_utc < before,
                func.length(cast(MarketSnapshot.raw_json, Text)) > 2,
            )
            .values(raw_json={})
            .execution_options(synchronize_session=False)
        )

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
        recorded_at_utc: datetime | None = None,
        net_inflow_eth: Optional[float] = None,
        net_inflow_usd_stablecoins: Optional[float] = None,
        raw_json: Optional[dict] = None,
    ) -> ExchangeFlowSnapshot:
        kwargs = {
            "status": status,
            "net_inflow_eth": net_inflow_eth,
            "net_inflow_usd_stablecoins": net_inflow_usd_stablecoins,
            "raw_json": raw_json or {},
        }
        if recorded_at_utc is not None:
            kwargs["recorded_at_utc"] = recorded_at_utc
        row = ExchangeFlowSnapshot(**kwargs)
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
        recorded_at_utc: datetime | None = None,
        spread_bps: float = 0.0,
        imbalance_ratio: float = 0.0,
        bid_depth_usd: float = 0.0,
        ask_depth_usd: float = 0.0,
        raw_json: Optional[dict] = None,
    ) -> OrderbookL2Snapshot:
        kwargs = {
            "symbol": symbol.upper(),
            "best_bid": best_bid,
            "best_ask": best_ask,
            "spread_bps": spread_bps,
            "imbalance_ratio": imbalance_ratio,
            "bid_depth_usd": bid_depth_usd,
            "ask_depth_usd": ask_depth_usd,
            "raw_json": raw_json or {},
        }
        if recorded_at_utc is not None:
            kwargs["recorded_at_utc"] = recorded_at_utc
        row = OrderbookL2Snapshot(**kwargs)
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
        recorded_at_utc: datetime | None = None,
        fetch_error: Optional[str] = None,
    ) -> WhalePositionSnapshot:
        kwargs = {
            "address": address,
            "label": label,
            "wallet_type": wallet_type,
            "account_value_usd": account_value_usd,
            "total_notional_usd": total_notional_usd,
            "positions_json": positions_json,
            "fetch_error": fetch_error,
        }
        if recorded_at_utc is not None:
            kwargs["recorded_at_utc"] = recorded_at_utc
        row = WhalePositionSnapshot(**kwargs)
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
        recorded_at_utc: datetime | None = None,
    ) -> WhaleDeltaEvent:
        kwargs = {
            "address": address,
            "label": label,
            "wallet_type": wallet_type,
            "symbol": symbol.upper(),
            "event_type": event_type,
            "side": side,
            "delta_notional_usd": delta_notional_usd,
            "new_notional_usd": new_notional_usd,
        }
        if recorded_at_utc is not None:
            kwargs["recorded_at_utc"] = recorded_at_utc
        row = WhaleDeltaEvent(**kwargs)
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def prune_snapshots(
        self,
        *,
        now_utc: datetime | None = None,
        market_retention_hours: float = 24.0,
        aux_retention_minutes: float = 30.0,
        whale_delta_retention_hours: float = 168.0,
        compact_market_raw_json: bool = True,
    ) -> dict[str, int]:
        """Prune old snapshot rows and compact historical market raw_json while preserving latest per key."""
        now = now_utc or _utc_now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        else:
            now = now.astimezone(timezone.utc)

        market_hours = max(0.5, float(market_retention_hours))
        aux_minutes = max(1.0, float(aux_retention_minutes))
        delta_hours = max(1.0, float(whale_delta_retention_hours))

        market_cutoff = now - timedelta(hours=market_hours)
        aux_cutoff = now - timedelta(minutes=aux_minutes)
        delta_cutoff = now - timedelta(hours=delta_hours)

        latest_market_ids: list[int] = []
        market_symbols = (
            await self.session.execute(select(MarketSnapshot.symbol).distinct())
        ).scalars().all()
        for sym in market_symbols:
            latest_id = (
                await self.session.execute(
                    select(MarketSnapshot.id)
                    .where(MarketSnapshot.symbol == sym)
                    .order_by(MarketSnapshot.recorded_at_utc.desc(), MarketSnapshot.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_id is not None:
                latest_market_ids.append(int(latest_id))

        latest_ob_ids: list[int] = []
        ob_symbols = (
            await self.session.execute(select(OrderbookL2Snapshot.symbol).distinct())
        ).scalars().all()
        for sym in ob_symbols:
            latest_id = (
                await self.session.execute(
                    select(OrderbookL2Snapshot.id)
                    .where(OrderbookL2Snapshot.symbol == sym)
                    .order_by(OrderbookL2Snapshot.recorded_at_utc.desc(), OrderbookL2Snapshot.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_id is not None:
                latest_ob_ids.append(int(latest_id))

        latest_whale_ids = [
            int(row_id)
            for row_id in (
                await self.session.execute(
                    select(func.max(WhalePositionSnapshot.id)).group_by(WhalePositionSnapshot.address)
                )
            ).scalars().all()
            if row_id is not None
        ]

        latest_flow_id = (
            await self.session.execute(
                select(ExchangeFlowSnapshot.id)
                .order_by(ExchangeFlowSnapshot.recorded_at_utc.desc(), ExchangeFlowSnapshot.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_flow_ids = [int(latest_flow_id)] if latest_flow_id is not None else []

        market_del_filters = [MarketSnapshot.recorded_at_utc < market_cutoff]
        if latest_market_ids:
            market_del_filters.append(MarketSnapshot.id.notin_(latest_market_ids))
        market_del = await self.session.execute(
            delete(MarketSnapshot)
            .where(*market_del_filters)
            .execution_options(synchronize_session=False)
        )

        ob_del_filters = [OrderbookL2Snapshot.recorded_at_utc < aux_cutoff]
        if latest_ob_ids:
            ob_del_filters.append(OrderbookL2Snapshot.id.notin_(latest_ob_ids))
        ob_del = await self.session.execute(
            delete(OrderbookL2Snapshot)
            .where(*ob_del_filters)
            .execution_options(synchronize_session=False)
        )

        whale_del_filters = [WhalePositionSnapshot.recorded_at_utc < aux_cutoff]
        if latest_whale_ids:
            whale_del_filters.append(WhalePositionSnapshot.id.notin_(latest_whale_ids))
        whale_del = await self.session.execute(
            delete(WhalePositionSnapshot)
            .where(*whale_del_filters)
            .execution_options(synchronize_session=False)
        )

        flow_del_filters = [ExchangeFlowSnapshot.recorded_at_utc < aux_cutoff]
        if latest_flow_ids:
            flow_del_filters.append(ExchangeFlowSnapshot.id.notin_(latest_flow_ids))
        flow_del = await self.session.execute(
            delete(ExchangeFlowSnapshot)
            .where(*flow_del_filters)
            .execution_options(synchronize_session=False)
        )

        delta_del = await self.session.execute(
            delete(WhaleDeltaEvent)
            .where(WhaleDeltaEvent.recorded_at_utc < delta_cutoff)
            .execution_options(synchronize_session=False)
        )

        market_compacted = 0
        if compact_market_raw_json:
            compact_filters = [func.length(cast(MarketSnapshot.raw_json, Text)) > 2]
            if latest_market_ids:
                compact_filters.append(MarketSnapshot.id.notin_(latest_market_ids))
            compact_res = await self.session.execute(
                update(MarketSnapshot)
                .where(*compact_filters)
                .values(raw_json={})
                .execution_options(synchronize_session=False)
            )
            market_compacted = int(compact_res.rowcount or 0)

        await self.session.flush()
        return {
            "market_compacted": market_compacted,
            "market_deleted": int(market_del.rowcount or 0),
            "orderbook_deleted": int(ob_del.rowcount or 0),
            "whale_positions_deleted": int(whale_del.rowcount or 0),
            "exchange_flows_deleted": int(flow_del.rowcount or 0),
            "whale_deltas_deleted": int(delta_del.rowcount or 0),
        }
