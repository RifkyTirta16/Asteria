"""Live public Hyperliquid WebSocket feed (`wss://api.hyperliquid.xyz/ws`) and pure parsers.

Strictly read-only market data stream (`allMids`, `l2Book`, optional `trades`).
Never touches private keys, user accounts, or order-execution channels.
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

import websockets
from websockets.exceptions import WebSocketException

from custom.data.hyperliquid import HyperliquidAPIError, parse_l2_book
from custom.data.schemas import (
    L2BookSnapshotRecord,
    OrderbookSummary,
    TickPriceWindow,
)

HYPERLIQUID_WS_URL = "wss://api.hyperliquid.xyz/ws"


class HyperliquidWebSocketError(RuntimeError):
    """Raised when the Hyperliquid WebSocket feed fails to connect or stream."""


def _ensure_utc(value: Optional[datetime]) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _parse_positive_finite_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0.0:
        return None
    return parsed


# ---------------------------------------------------------------------------
# Pure WebSocket Message Parsers (No Network I/O)
# ---------------------------------------------------------------------------


def parse_ws_all_mids(
    msg: dict[str, Any],
    symbols: Sequence[str],
) -> dict[str, float]:
    """Parse a Hyperliquid `allMids` WebSocket message for the requested symbols."""
    if not isinstance(msg, dict) or msg.get("channel") != "allMids":
        return {}
    data = msg.get("data")
    if not isinstance(data, dict):
        return {}
    mids = data.get("mids")
    if not isinstance(mids, dict):
        return {}

    wanted = {s.strip().upper() for s in symbols if s and s.strip()}
    if not wanted:
        return {}

    out: dict[str, float] = {}
    for raw_coin, raw_px in mids.items():
        coin = str(raw_coin).strip().upper()
        if coin not in wanted:
            continue
        px = _parse_positive_finite_float(raw_px)
        if px is not None:
            out[coin] = px
    return out


def parse_ws_l2_book(
    msg: dict[str, Any],
    *,
    top_n: int = 10,
) -> Optional[tuple[str, OrderbookSummary]]:
    """Parse a Hyperliquid `l2Book` WebSocket message into `(symbol, OrderbookSummary)`."""
    if not isinstance(msg, dict) or msg.get("channel") != "l2Book":
        return None
    data = msg.get("data")
    if not isinstance(data, dict):
        return None
    coin = str(data.get("coin", "")).strip().upper()
    if not coin:
        return None
    summary = parse_l2_book(data, top_n=top_n)
    return coin, summary


def parse_ws_trades(
    msg: dict[str, Any],
    symbols: Sequence[str],
) -> list[tuple[str, float]]:
    """Parse a Hyperliquid `trades` WebSocket message into `[(symbol, trade_price), ...]`."""
    if not isinstance(msg, dict) or msg.get("channel") != "trades":
        return []
    data = msg.get("data")
    if not isinstance(data, list):
        return []

    wanted = {s.strip().upper() for s in symbols if s and s.strip()}
    if not wanted:
        return []

    trades: list[tuple[str, float]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        coin = str(item.get("coin", "")).strip().upper()
        if coin not in wanted:
            continue
        px = _parse_positive_finite_float(item.get("px"))
        if px is not None:
            trades.append((coin, px))
    return trades


# ---------------------------------------------------------------------------
# Thread-Safe Tick Window & Orderbook Tracker
# ---------------------------------------------------------------------------


class TickTracker:
    """Thread-safe tracker for intra-interval `(low, high)` price windows and latest L2 books."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._windows: dict[str, TickPriceWindow] = {}
        self._latest_mids: dict[str, float] = {}
        self._orderbooks: dict[str, OrderbookSummary] = {}

    def record_price(
        self,
        symbol: str,
        price: float,
        ts: Optional[datetime] = None,
    ) -> TickPriceWindow:
        """Record a live tick price for `symbol`, updating its intra-interval `(low, high)`."""
        clean_sym = symbol.strip().upper()
        if not clean_sym:
            raise ValueError("symbol must be non-empty")
        if not math.isfinite(price) or price <= 0.0:
            raise ValueError(f"price must be a finite positive float, got {price!r}")

        obs_ts = _ensure_utc(ts)
        with self._lock:
            self._latest_mids[clean_sym] = price
            existing = self._windows.get(clean_sym)
            if existing is None:
                updated = TickPriceWindow(
                    symbol=clean_sym,
                    last_price=price,
                    window_low=price,
                    window_high=price,
                    tick_count=1,
                    last_update_utc=obs_ts,
                )
            else:
                updated = TickPriceWindow(
                    symbol=clean_sym,
                    last_price=price,
                    window_low=min(existing.window_low, price),
                    window_high=max(existing.window_high, price),
                    tick_count=existing.tick_count + 1,
                    last_update_utc=obs_ts,
                )
            self._windows[clean_sym] = updated
            return updated

    def record_orderbook(self, symbol: str, orderbook: OrderbookSummary) -> None:
        """Store the latest L2 orderbook snapshot for `symbol`."""
        clean_sym = symbol.strip().upper()
        if not clean_sym:
            raise ValueError("symbol must be non-empty")
        with self._lock:
            self._orderbooks[clean_sym] = orderbook

    def snapshot_windows(self) -> dict[str, TickPriceWindow]:
        """Return a shallow copy of current tick windows without resetting accumulators."""
        with self._lock:
            return dict(self._windows)

    def snapshot_and_reset_windows(self) -> dict[str, TickPriceWindow]:
        """Atomically return accumulated tick windows and reset window accumulators.

        Preserves `latest_mids()` and `latest_orderbooks()` across resets.
        """
        with self._lock:
            snap = dict(self._windows)
            self._windows.clear()
            return snap

    def price_ranges_and_reset(self) -> dict[str, tuple[float, float]]:
        """Atomically return `{symbol: (window_low, window_high)}` and reset windows."""
        windows = self.snapshot_and_reset_windows()
        return {sym: (w.window_low, w.window_high) for sym, w in windows.items()}

    def latest_mids(self) -> dict[str, float]:
        """Return the most recent observed price per symbol."""
        with self._lock:
            return dict(self._latest_mids)

    def latest_orderbooks(self) -> dict[str, OrderbookSummary]:
        """Return the most recent observed `OrderbookSummary` per symbol."""
        with self._lock:
            return dict(self._orderbooks)


# ---------------------------------------------------------------------------
# Live Hyperliquid Public WebSocket Feed
# ---------------------------------------------------------------------------


class HyperliquidWebSocketFeed:
    """Async + background-thread Hyperliquid public WebSocket client.

    Subscribes to `allMids` and per-symbol `l2Book` (plus optional `trades`), handles
    application-level ping/pong and exponential-backoff reconnects, and exposes
    thread-safe `TickPriceWindow`, `latest_mids`, and `latest_orderbooks` accessors.
    """

    def __init__(
        self,
        symbols: Sequence[str],
        *,
        url: str = HYPERLIQUID_WS_URL,
        orderbook_levels: int = 10,
        subscribe_trades: bool = False,
        open_timeout: float = 10.0,
        ping_interval: float = 25.0,
        reconnect_backoff_base: float = 1.0,
        max_reconnect_backoff: float = 30.0,
    ) -> None:
        cleaned = [s.strip().upper() for s in symbols if s and s.strip()]
        if not cleaned:
            raise ValueError("symbols must contain at least one non-empty ticker")
        if orderbook_levels < 1:
            raise ValueError("orderbook_levels must be >= 1")

        self.symbols: tuple[str, ...] = tuple(dict.fromkeys(cleaned))
        self._symbol_set: frozenset[str] = frozenset(self.symbols)
        self.url = url
        self.orderbook_levels = orderbook_levels
        self.subscribe_trades = subscribe_trades
        self.open_timeout = open_timeout
        self.ping_interval = ping_interval
        self.reconnect_backoff_base = reconnect_backoff_base
        self.max_reconnect_backoff = max_reconnect_backoff

        self.tracker = TickTracker()
        self._l2_snapshots: list[L2BookSnapshotRecord] = []
        self.last_error: Optional[str] = None
        self.message_count: int = 0
        self.reconnect_count: int = 0

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._async_stop: Optional[asyncio.Event] = None

    def _subscription_payloads(self) -> list[dict[str, Any]]:
        payloads: list[dict[str, Any]] = [
            {"method": "subscribe", "subscription": {"type": "allMids"}},
        ]
        for sym in self.symbols:
            payloads.append(
                {"method": "subscribe", "subscription": {"type": "l2Book", "coin": sym}}
            )
            if self.subscribe_trades:
                payloads.append(
                    {"method": "subscribe", "subscription": {"type": "trades", "coin": sym}}
                )
        return payloads

    def process_raw_message(
        self,
        raw_message: str | bytes | dict[str, Any],
        *,
        now_utc: Optional[datetime] = None,
    ) -> int:
        """Parse and apply one raw WebSocket frame to `self.tracker`.

        Returns the number of symbol updates applied. Records parse errors in
        `self.last_error` instead of silently ignoring malformed frames.
        """
        if isinstance(raw_message, dict):
            msg = raw_message
        else:
            try:
                text = raw_message.decode("utf-8") if isinstance(raw_message, bytes) else raw_message
                decoded = json.loads(text)
            except (UnicodeDecodeError, ValueError) as exc:
                self.last_error = f"Invalid WebSocket JSON frame: {exc}"
                return 0
            if not isinstance(decoded, dict):
                self.last_error = "Unexpected non-object WebSocket JSON frame"
                return 0
            msg = decoded

        channel = msg.get("channel")
        if channel in ("subscriptionResponse", "pong"):
            return 0
        if channel == "error":
            self.last_error = f"Hyperliquid WS error channel: {msg.get('data')}"
            return 0

        obs_ts = _ensure_utc(now_utc)
        updates = 0

        if channel == "allMids":
            mids = parse_ws_all_mids(msg, self.symbols)
            for sym, px in mids.items():
                self.tracker.record_price(sym, px, ts=obs_ts)
                updates += 1
        elif channel == "l2Book":
            try:
                parsed_book = parse_ws_l2_book(msg, top_n=self.orderbook_levels)
            except (HyperliquidAPIError, ValueError) as exc:
                self.last_error = f"Malformed l2Book WS frame: {exc}"
                return 0
            if parsed_book is not None:
                sym, summary = parsed_book
                if sym in self._symbol_set:
                    self.tracker.record_orderbook(sym, summary)
                    self.tracker.record_price(sym, summary.mid_price, ts=obs_ts)
                    obs_dt = _ensure_utc(now_utc)
                    self._l2_snapshots.append(
                        L2BookSnapshotRecord(
                            symbol=sym,
                            observed_at_utc=obs_dt,
                            timestamp_ms=int(obs_dt.timestamp() * 1000),
                            exchange_time_ms=int(msg.get("data", {}).get("time", 0)) or None,
                            source="ws_l2Book",
                            orderbook=summary,
                        )
                    )
                    updates += 1
        elif channel == "trades":
            for sym, px in parse_ws_trades(msg, self.symbols):
                self.tracker.record_price(sym, px, ts=obs_ts)
                updates += 1

        if updates > 0:
            self.message_count += 1
        return updates

    async def _stream_until(
        self,
        *,
        deadline: Optional[float] = None,
        stop_event: Optional[asyncio.Event] = None,
    ) -> None:
        """Connect, subscribe, stream frames, and reconnect with backoff until stopped or deadline."""
        attempt = 0

        while True:
            if stop_event is not None and stop_event.is_set():
                return
            if deadline is not None and time.monotonic() >= deadline:
                return

            remaining_open = self.open_timeout
            if deadline is not None:
                remaining_open = min(self.open_timeout, max(0.5, deadline - time.monotonic()))

            try:
                async with websockets.connect(
                    self.url,
                    open_timeout=remaining_open,
                    ping_interval=None,
                    close_timeout=2.0,
                ) as ws:
                    attempt = 0
                    for sub in self._subscription_payloads():
                        await ws.send(json.dumps(sub))

                    last_ping = time.monotonic()
                    while True:
                        if stop_event is not None and stop_event.is_set():
                            return
                        now_mono = time.monotonic()
                        if deadline is not None and now_mono >= deadline:
                            return

                        if now_mono - last_ping >= self.ping_interval:
                            await ws.send(json.dumps({"method": "ping"}))
                            last_ping = now_mono

                        recv_timeout = 1.0
                        if deadline is not None:
                            recv_timeout = min(recv_timeout, max(0.05, deadline - now_mono))

                        try:
                            raw_msg = await asyncio.wait_for(ws.recv(), timeout=recv_timeout)
                        except asyncio.TimeoutError:
                            continue

                        self.process_raw_message(raw_msg)
            except asyncio.CancelledError:
                raise
            except (WebSocketException, OSError, TimeoutError) as exc:
                self.last_error = f"Hyperliquid WS disconnected: {exc}"
                attempt += 1
                self.reconnect_count += 1
                if stop_event is not None and stop_event.is_set():
                    return
                delay = min(
                    self.reconnect_backoff_base * (2 ** min(attempt - 1, 6)),
                    self.max_reconnect_backoff,
                )
                if deadline is not None:
                    left = deadline - time.monotonic()
                    if left <= 0.1:
                        return
                    delay = min(delay, left)
                await asyncio.sleep(delay)

    async def run_for(self, duration_seconds: float) -> dict[str, TickPriceWindow]:
        """Stream live WebSocket ticks for `duration_seconds` and return `TickPriceWindow` map."""
        if not math.isfinite(duration_seconds) or duration_seconds <= 0.0:
            raise ValueError(f"duration_seconds must be finite and > 0, got {duration_seconds!r}")

        deadline = time.monotonic() + duration_seconds
        await self._stream_until(deadline=deadline)
        windows = self.tracker.snapshot_windows()
        if not windows and self.last_error is not None:
            raise HyperliquidWebSocketError(
                f"WebSocket failed to capture ticks for {list(self.symbols)}: {self.last_error}"
            )
        return windows

    def _run_background_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        stop_evt = asyncio.Event()
        self._loop = loop
        self._async_stop = stop_evt
        try:
            loop.run_until_complete(self._stream_until(stop_event=stop_evt))
        except Exception as exc:
            self.last_error = f"Background WebSocket loop error: {exc}"
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()
            self._loop = None
            self._async_stop = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "HyperliquidWebSocketFeed":
        """Start streaming in a background daemon thread (for `--watch --ws` mode)."""
        if self.is_running:
            return self
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_background_loop,
            name="hyperliquid-ws-feed",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the background WebSocket stream cleanly."""
        self._stop_event.set()
        loop = self._loop
        async_stop = self._async_stop
        if loop is not None and async_stop is not None and loop.is_running():
            loop.call_soon_threadsafe(async_stop.set)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def snapshot_windows(self) -> dict[str, TickPriceWindow]:
        return self.tracker.snapshot_windows()

    def snapshot_and_reset_windows(self) -> dict[str, TickPriceWindow]:
        return self.tracker.snapshot_and_reset_windows()

    def price_ranges_and_reset(self) -> dict[str, tuple[float, float]]:
        return self.tracker.price_ranges_and_reset()

    def latest_mids(self) -> dict[str, float]:
        return self.tracker.latest_mids()

    def latest_orderbooks(self) -> dict[str, OrderbookSummary]:
        return self.tracker.latest_orderbooks()

    def drain_orderbook_snapshots(self) -> list[L2BookSnapshotRecord]:
        """Return and clear all captured `L2BookSnapshotRecord`s since the last drain."""
        with self.tracker._lock:
            snapped = list(self._l2_snapshots)
            self._l2_snapshots.clear()
            return snapped

    def __enter__(self) -> "HyperliquidWebSocketFeed":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def collect_ws_ticks(
    symbols: Sequence[str],
    duration_seconds: float = 5.0,
    *,
    url: str = HYPERLIQUID_WS_URL,
    orderbook_levels: int = 10,
    subscribe_trades: bool = False,
) -> dict[str, TickPriceWindow]:
    """Synchronously capture real-time Hyperliquid WebSocket ticks for `duration_seconds`."""
    feed = HyperliquidWebSocketFeed(
        symbols,
        url=url,
        orderbook_levels=orderbook_levels,
        subscribe_trades=subscribe_trades,
    )
    return asyncio.run(feed.run_for(duration_seconds))


__all__ = [
    "HYPERLIQUID_WS_URL",
    "HyperliquidWebSocketError",
    "HyperliquidWebSocketFeed",
    "L2BookSnapshotRecord",
    "TickTracker",
    "collect_ws_ticks",
    "parse_ws_all_mids",
    "parse_ws_l2_book",
    "parse_ws_trades",
]
