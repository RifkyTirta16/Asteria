import { useCallback, useEffect, useRef, useState } from "react";
import { apiMarketCandles, type CandlesResponse } from "./api";
import {
  hyperliquidWs,
  type ChartInterval,
  type HyperliquidCandleTick,
  type WsConnectionState,
} from "./hyperliquid-ws";

export type { ChartInterval };

export interface LiveCandleUpdate {
  symbol: string;
  interval: ChartInterval;
  time: number; // Unix seconds
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema_20: number | null;
  ema_50: number | null;
  trades: number;
  receivedAt: number;
}

const ALPHA_20 = 2 / 21;
const ALPHA_50 = 2 / 51;

/**
 * Hybrid Historical REST + Sub-Second Hyperliquid WebSocket Candle Hook.
 *
 * 1. Fetches initial historical OHLCV + EMA-20/50 + indicators from our FastAPI
 *    endpoint (`/api/v1/markets/{symbol}/candles`) so the chart has full context.
 * 2. Simultaneously subscribes to `wss://api.hyperliquid.xyz/ws` (`candle` channel)
 *    for sub-second real-time OHLCV updates and mathematically exact live EMA-20/50
 *    updates — enabling zero-flicker incremental `series.update()` calls.
 * 3. Automatically falls back to 10s REST polling only if the WebSocket is disconnected.
 */
export function useLiveCandles(
  symbol: string,
  interval: ChartInterval,
  limit: number,
  enabled = true
) {
  const [data, setData] = useState<CandlesResponse | null>(null);
  const [liveTick, setLiveTick] = useState<LiveCandleUpdate | null>(null);
  const [wsState, setWsState] = useState<WsConnectionState>("disconnected");
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision((n) => n + 1), []);

  // Anchor refs for mathematically exact live EMA calculation without compounding alpha
  const anchorRef = useRef<{
    key: string;
    activeTime: number;
    prevEma20: number | null;
    prevEma50: number | null;
    lastEma20: number | null;
    lastEma50: number | null;
  } | null>(null);

  useEffect(() => {
    if (!enabled || !symbol) return;
    return hyperliquidWs.subscribeState(setWsState);
  }, [enabled, symbol]);

  useEffect(() => {
    if (!enabled || !symbol) return;
    const cleanSym = symbol.trim().toUpperCase();
    const chartKey = `${cleanSym}:${interval}`;

    let disposed = false;
    let busy = false;
    let fallbackTimer: ReturnType<typeof setTimeout> | null = null;
    let pendingTick: HyperliquidCandleTick | null = null;
    let initialLoaded = false;

    // eslint-disable-next-line react-hooks/set-state-in-effect -- Clear the previous subscription error when starting a fresh request.
    setError("");
    setLiveTick(null);
    anchorRef.current = null;

    const applyWsTick = (tick: HyperliquidCandleTick) => {
      if (disposed || tick.symbol !== cleanSym || tick.interval !== interval) return;
      if (!initialLoaded) {
        pendingTick = tick;
        return;
      }

      const anchor = anchorRef.current;
      let ema20: number | null = null;
      let ema50: number | null = null;

      if (anchor && anchor.key === chartKey) {
        // Ignore stale ticks older than our active bar
        if (tick.time < anchor.activeTime) return;
        // New candle opened -> roll finalized prior EMA into prevEma
        if (tick.time > anchor.activeTime) {
          anchor.prevEma20 = anchor.lastEma20;
          anchor.prevEma50 = anchor.lastEma50;
          anchor.activeTime = tick.time;
        }
        if (anchor.prevEma20 !== null && Number.isFinite(anchor.prevEma20)) {
          ema20 = ALPHA_20 * tick.close + (1 - ALPHA_20) * anchor.prevEma20;
          anchor.lastEma20 = ema20;
        }
        if (anchor.prevEma50 !== null && Number.isFinite(anchor.prevEma50)) {
          ema50 = ALPHA_50 * tick.close + (1 - ALPHA_50) * anchor.prevEma50;
          anchor.lastEma50 = ema50;
        }
      }

      setLiveTick({
        symbol: cleanSym,
        interval,
        time: tick.time,
        open: tick.open,
        high: tick.high,
        low: tick.low,
        close: tick.close,
        volume: tick.volume,
        ema_20: ema20,
        ema_50: ema50,
        trades: tick.trades,
        receivedAt: tick.receivedAt,
      });
    };

    const unsubscribeWs = hyperliquidWs.subscribeCandle(cleanSym, interval, applyWsTick);

    async function fetchHistory(isBackgroundFallback: boolean) {
      if (disposed || busy) return;
      if (isBackgroundFallback && (document.hidden || hyperliquidWs.getState() === "live")) {
        // When WS is live, skip heavy full-history REST polling (no chart jump)
        scheduleNext();
        return;
      }
      busy = true;
      try {
        const result = await apiMarketCandles(cleanSym, interval, limit);
        if (disposed) return;
        if (
          !result.candles.length ||
          result.symbol.toUpperCase() !== cleanSym ||
          result.interval !== interval
        ) {
          throw new Error("Data candle tidak tersedia");
        }

        const sorted = [...result.candles].sort((a, b) => a.time - b.time);
        const lastBar = sorted[sorted.length - 1];
        const prevBar = sorted.length >= 2 ? sorted[sorted.length - 2] : null;
        anchorRef.current = {
          key: chartKey,
          activeTime: lastBar.time,
          prevEma20: prevBar?.ema_20 ?? lastBar.ema_20 ?? null,
          prevEma50: prevBar?.ema_50 ?? lastBar.ema_50 ?? null,
          lastEma20: lastBar.ema_20 ?? null,
          lastEma50: lastBar.ema_50 ?? null,
        };
        initialLoaded = true;
        setData(result);
        setError("");

        if (pendingTick) {
          const buffered = pendingTick;
          pendingTick = null;
          applyWsTick(buffered);
        }
      } catch {
        if (!disposed && !initialLoaded) {
          setError(`Gagal memperbarui candle ${cleanSym} (${interval}). Mencoba lagi…`);
        }
      } finally {
        busy = false;
        scheduleNext();
      }
    }

    function scheduleNext() {
      if (disposed) return;
      if (fallbackTimer) clearTimeout(fallbackTimer);
      // Fast retry/fallback when WS isn't live; gentle check when WS is live
      const delayMs = !initialLoaded ? 5000 : hyperliquidWs.getState() === "live" ? 30000 : 10000;
      fallbackTimer = setTimeout(() => {
        void fetchHistory(true);
      }, delayMs);
    }

    const onVisibility = () => {
      if (!document.hidden && !initialLoaded) {
        void fetchHistory(false);
      }
    };

    void fetchHistory(false);
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      disposed = true;
      unsubscribeWs();
      if (fallbackTimer) clearTimeout(fallbackTimer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [symbol, interval, limit, revision, enabled]);

  const cleanSym = symbol.trim().toUpperCase();
  const current =
    enabled && data?.symbol?.toUpperCase() === cleanSym && data.interval === interval ? data : null;
  const currentTick =
    enabled && liveTick?.symbol === cleanSym && liveTick.interval === interval ? liveTick : null;

  return {
    data: current,
    liveTick: currentTick,
    wsState: enabled && symbol ? wsState : "disconnected" as const,
    loading: !current && !error,
    error,
    reload,
  };
}
