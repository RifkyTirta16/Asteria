/**
 * Shared Read-Only Public Hyperliquid WebSocket Multiplexer.
 *
 * Connects directly to `wss://api.hyperliquid.xyz/ws` (zero API keys, zero order
 * placement — strictly public market data) to deliver sub-second real-time
 * candlestick (`candle`) and L2 orderbook (`l2Book`) ticks across single and
 * 2x2 quad charts over a single WebSocket connection.
 */

import type { OrderbookLevel } from "./api";

export type ChartInterval = "1m" | "5m" | "15m" | "1h" | "4h" | "1d";

export interface HyperliquidCandleTick {
  symbol: string;
  interval: ChartInterval;
  time: number; // Unix seconds (bar open)
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  trades: number;
  receivedAt: number;
}

export interface HyperliquidL2BookTick {
  symbol: string;
  best_bid: number;
  best_ask: number;
  mid_price: number;
  spread_bps: number;
  imbalance_ratio: number;
  bid_depth_usd: number;
  ask_depth_usd: number;
  levels: number;
  bids: OrderbookLevel[];
  asks: OrderbookLevel[];
  receivedAt: number;
}

export type WsConnectionState = "disconnected" | "connecting" | "live";

type CandleListener = (tick: HyperliquidCandleTick) => void;
type L2BookListener = (book: HyperliquidL2BookTick) => void;
type StateListener = (state: WsConnectionState) => void;

const HYPERLIQUID_WS_URL = "wss://api.hyperliquid.xyz/ws";
const HEARTBEAT_INTERVAL_MS = 25_000;
const INITIAL_RECONNECT_MS = 1_000;
const MAX_RECONNECT_MS = 15_000;

class HyperliquidWsHub {
  private socket: WebSocket | null = null;
  private state: WsConnectionState = "disconnected";
  private reconnectDelay = INITIAL_RECONNECT_MS;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;

  private candleSubs = new Map<
    string,
    { symbol: string; interval: ChartInterval; listeners: Set<CandleListener> }
  >();
  private bookSubs = new Map<
    string,
    { symbol: string; listeners: Set<L2BookListener> }
  >();
  private stateListeners = new Set<StateListener>();

  private setState(next: WsConnectionState) {
    if (this.state === next) return;
    this.state = next;
    for (const cb of this.stateListeners) {
      try {
        cb(next);
      } catch {
        // isolate subscriber errors
      }
    }
  }

  private hasActiveSubs(): boolean {
    return this.candleSubs.size > 0 || this.bookSubs.size > 0;
  }

  private sendJson(payload: Record<string, unknown>) {
    if (this.socket && this.socket.readyState === WebSocket.OPEN) {
      try {
        this.socket.send(JSON.stringify(payload));
      } catch {
        // handled by close/reconnect lifecycle
      }
    }
  }

  private ensureConnected() {
    if (typeof window === "undefined") return;
    if (!this.hasActiveSubs()) return;
    if (
      this.socket &&
      (this.socket.readyState === WebSocket.OPEN ||
        this.socket.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }

    this.setState("connecting");
    try {
      const ws = new WebSocket(HYPERLIQUID_WS_URL);
      this.socket = ws;

      ws.onopen = () => {
        if (this.socket !== ws) return;
        this.reconnectDelay = INITIAL_RECONNECT_MS;
        this.setState("live");

        // Re-subscribe all active candle & L2 channels
        for (const sub of this.candleSubs.values()) {
          this.sendJson({
            method: "subscribe",
            subscription: {
              type: "candle",
              coin: sub.symbol,
              interval: sub.interval,
            },
          });
        }
        for (const sub of this.bookSubs.values()) {
          this.sendJson({
            method: "subscribe",
            subscription: {
              type: "l2Book",
              coin: sub.symbol,
            },
          });
        }

        if (this.heartbeatTimer) clearInterval(this.heartbeatTimer);
        this.heartbeatTimer = setInterval(() => {
          this.sendJson({ method: "ping" });
        }, HEARTBEAT_INTERVAL_MS);
      };

      ws.onmessage = (event) => {
        if (this.socket !== ws) return;
        let msg: unknown;
        try {
          msg = JSON.parse(event.data);
        } catch {
          return;
        }
        if (!isRecord(msg) || !isRecord(msg.data)) return;

        if (msg.channel === "candle" && msg.data) {
          this.handleCandleMessage(msg.data);
        } else if (msg.channel === "l2Book" && msg.data) {
          this.handleL2BookMessage(msg.data);
        }
      };

      ws.onerror = () => {
        // onclose always follows and handles reconnection
      };

      ws.onclose = () => {
        if (this.socket !== ws) return;
        this.socket = null;
        if (this.heartbeatTimer) {
          clearInterval(this.heartbeatTimer);
          this.heartbeatTimer = null;
        }
        this.setState("disconnected");
        if (this.hasActiveSubs()) {
          const wait = this.reconnectDelay;
          this.reconnectDelay = Math.min(MAX_RECONNECT_MS, this.reconnectDelay * 2);
          this.reconnectTimer = setTimeout(() => {
            this.reconnectTimer = null;
            this.ensureConnected();
          }, wait);
        }
      };
    } catch {
      this.setState("disconnected");
    }
  }

  private maybeDisconnect() {
    if (this.hasActiveSubs()) return;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.heartbeatTimer) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    if (this.socket) {
      const ws = this.socket;
      this.socket = null;
      try {
        ws.close();
      } catch {
        // ignore close error
      }
    }
    this.setState("disconnected");
  }

  private handleCandleMessage(d: Record<string, unknown>) {
    const sym = String(d.s || "").trim().toUpperCase();
    const interval = String(d.i || "").trim().toLowerCase() as ChartInterval;
    const key = `${sym}:${interval}`;
    const entry = this.candleSubs.get(key);
    if (!entry || entry.listeners.size === 0) return;

    const tMs = Number(d.t);
    const open = Number(d.o);
    const high = Number(d.h);
    const low = Number(d.l);
    const close = Number(d.c);
    const volume = Number(d.v);
    const trades = Number(d.n || 0);
    if (
      !Number.isFinite(tMs) ||
      !Number.isFinite(open) ||
      !Number.isFinite(high) ||
      !Number.isFinite(low) ||
      !Number.isFinite(close) ||
      !Number.isFinite(volume)
    ) {
      return;
    }

    const tick: HyperliquidCandleTick = {
      symbol: sym,
      interval,
      time: Math.floor(tMs / 1000),
      open,
      high,
      low,
      close,
      volume,
      trades: Number.isFinite(trades) ? trades : 0,
      receivedAt: Date.now(),
    };

    for (const cb of entry.listeners) {
      try {
        cb(tick);
      } catch {
        // isolate subscriber errors
      }
    }
  }

  private handleL2BookMessage(d: Record<string, unknown>) {
    const sym = String(d.coin || "").trim().toUpperCase();
    const entry = this.bookSubs.get(sym);
    if (!entry || entry.listeners.size === 0) return;
    const rawLevels = d.levels;
    if (!Array.isArray(rawLevels) || rawLevels.length < 2) return;
    const rawBids: unknown[] = Array.isArray(rawLevels[0]) ? rawLevels[0].slice(0, 5) : [];
    const rawAsks: unknown[] = Array.isArray(rawLevels[1]) ? rawLevels[1].slice(0, 5) : [];
    if (rawBids.length === 0 || rawAsks.length === 0) return;

    const buildLadder = (rows: unknown[]): { ladder: OrderbookLevel[]; totalUsd: number } => {
      const ladder: OrderbookLevel[] = [];
      let cum = 0;
      for (const lv of rows) {
        if (!isRecord(lv)) continue;
        const price = Number(lv?.px);
        const size = Number(lv?.sz);
        if (!Number.isFinite(price) || !Number.isFinite(size) || price <= 0 || size < 0) continue;
        const notional = price * size;
        cum += notional;
        ladder.push({
          price,
          size,
          notional_usd: Math.round(notional * 100) / 100,
          cum_notional_usd: Math.round(cum * 100) / 100,
        });
      }
      return { ladder, totalUsd: cum };
    };

    const { ladder: bids, totalUsd: bidDepth } = buildLadder(rawBids);
    const { ladder: asks, totalUsd: askDepth } = buildLadder(rawAsks);
    if (bids.length === 0 || asks.length === 0) return;

    const bestBid = bids[0].price;
    const bestAsk = asks[0].price;
    const midPrice = (bestBid + bestAsk) / 2;
    const spreadBps = midPrice > 0 ? ((bestAsk - bestBid) / midPrice) * 10_000 : 0;
    const totalDepth = bidDepth + askDepth;
    const imbalance =
      totalDepth > 0 ? Math.max(-1, Math.min(1, (bidDepth - askDepth) / totalDepth)) : 0;

    const tick: HyperliquidL2BookTick = {
      symbol: sym,
      best_bid: bestBid,
      best_ask: bestAsk,
      mid_price: midPrice,
      spread_bps: Math.round(spreadBps * 10000) / 10000,
      imbalance_ratio: Math.round(imbalance * 10000) / 10000,
      bid_depth_usd: Math.round(bidDepth * 100) / 100,
      ask_depth_usd: Math.round(askDepth * 100) / 100,
      levels: Math.min(bids.length, asks.length),
      bids,
      asks,
      receivedAt: Date.now(),
    };

    for (const cb of entry.listeners) {
      try {
        cb(tick);
      } catch {
        // isolate subscriber errors
      }
    }
  }

  subscribeCandle(
    symbol: string,
    interval: ChartInterval,
    listener: CandleListener
  ): () => void {
    const cleanSym = symbol.trim().toUpperCase();
    const key = `${cleanSym}:${interval}`;
    let entry = this.candleSubs.get(key);
    const isNew = !entry;
    if (!entry) {
      entry = { symbol: cleanSym, interval, listeners: new Set() };
      this.candleSubs.set(key, entry);
    }
    entry.listeners.add(listener);

    if (isNew) {
      if (this.socket && this.socket.readyState === WebSocket.OPEN) {
        this.sendJson({
          method: "subscribe",
          subscription: { type: "candle", coin: cleanSym, interval },
        });
      } else {
        this.ensureConnected();
      }
    }

    return () => {
      const current = this.candleSubs.get(key);
      if (!current) return;
      current.listeners.delete(listener);
      if (current.listeners.size === 0) {
        this.candleSubs.delete(key);
        this.sendJson({
          method: "unsubscribe",
          subscription: { type: "candle", coin: cleanSym, interval },
        });
        this.maybeDisconnect();
      }
    };
  }

  subscribeL2Book(symbol: string, listener: L2BookListener): () => void {
    const cleanSym = symbol.trim().toUpperCase();
    let entry = this.bookSubs.get(cleanSym);
    const isNew = !entry;
    if (!entry) {
      entry = { symbol: cleanSym, listeners: new Set() };
      this.bookSubs.set(cleanSym, entry);
    }
    entry.listeners.add(listener);

    if (isNew) {
      if (this.socket && this.socket.readyState === WebSocket.OPEN) {
        this.sendJson({
          method: "subscribe",
          subscription: { type: "l2Book", coin: cleanSym },
        });
      } else {
        this.ensureConnected();
      }
    }

    return () => {
      const current = this.bookSubs.get(cleanSym);
      if (!current) return;
      current.listeners.delete(listener);
      if (current.listeners.size === 0) {
        this.bookSubs.delete(cleanSym);
        this.sendJson({
          method: "unsubscribe",
          subscription: { type: "l2Book", coin: cleanSym },
        });
        this.maybeDisconnect();
      }
    };
  }

  subscribeState(listener: StateListener): () => void {
    this.stateListeners.add(listener);
    listener(this.state);
    return () => {
      this.stateListeners.delete(listener);
    };
  }

  getState(): WsConnectionState {
    return this.state;
  }
}

export const hyperliquidWs = new HyperliquidWsHub();

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
