import { useCallback, useEffect, useRef, useState } from "react";
import { apiMarketCandles, type CandlePoint, type CandlesResponse } from "./api";
import { mergeCandles, updateLastCandle } from "./candle-history";
import {
  hyperliquidWs,
  type ChartInterval,
  type HyperliquidCandleTick,
  type WsConnectionState,
} from "./hyperliquid-ws";

export type { ChartInterval };
export type LiveCandleUpdate = HyperliquidCandleTick & CandlePoint;
type HistoryStatus = "ready" | "loading" | "error" | "end";
const PAGE_SIZE = 300;
const INTERVAL_SECONDS = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };

export function useLiveCandles(symbol: string, interval: ChartInterval, limit: number, enabled = true) {
  const [data, setData] = useState<CandlesResponse | null>(null);
  const [liveTick, setLiveTick] = useState<LiveCandleUpdate | null>(null);
  const [wsState, setWsState] = useState<WsConnectionState>("disconnected");
  const [error, setError] = useState("");
  const [historyStatus, setHistoryStatus] = useState<HistoryStatus>("ready");
  const actions = useRef<{ refresh: () => void; older: (retry: boolean) => void } | null>(null);
  const reload = useCallback(() => actions.current?.refresh(), []);
  const loadOlder = useCallback((retry = false) => actions.current?.older(retry), []);
  const cleanSym = symbol.trim().toUpperCase();

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Clear the previous stream before subscribing to a different market.
    setData(null);
    setLiveTick(null);
    setError("");
    setHistoryStatus("ready");
    if (!enabled || !cleanSym) return;

    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    let refreshing = false;
    let history: HistoryStatus = "ready";
    let snapshot: CandlesResponse | null = null;
    let bars: CandlePoint[] = [];
    let latestTick: HyperliquidCandleTick | null = null;
    let needsRepair = false;

    function changeHistory(status: HistoryStatus) {
      history = status;
      setHistoryStatus(status);
    }

    async function request(before?: number) {
      const page = await apiMarketCandles(cleanSym, interval, before ? PAGE_SIZE : limit, { before, signal });
      if (
        page.symbol.toUpperCase() !== cleanSym ||
        page.interval !== interval ||
        !Array.isArray(page.candles)
      ) {
        throw new Error("Respons candle tidak cocok");
      }
      return page;
    }

    function publish() {
      if (!snapshot) return;
      const last = bars.at(-1);
      setData({ ...snapshot, candles: bars.slice() });
      setLiveTick(latestTick && last && latestTick.time === last.time ? { ...latestTick, ...last } : null);
    }

    function applyTick(tick: HyperliquidCandleTick) {
      if (signal.aborted || tick.symbol !== cleanSym || tick.interval !== interval) return;
      const last = bars.at(-1);
      if (last && tick.time < last.time) return;
      // Buffer the stream while the first snapshot is in flight. Only publish
      // incremental changes afterwards, even with thousands of loaded bars.
      const updated = updateLastCandle(bars, { ...tick, ema_20: null, ema_50: null });
      if (!updated) return;
      latestTick = tick;
      if (snapshot) {
        if (last && tick.time > last.time) publish();
        else setLiveTick({ ...tick, ...updated });
      }
      if (last && tick.time - last.time > INTERVAL_SECONDS[interval]) {
        needsRepair = true;
        void refresh();
      }
    }

    async function older(retry: boolean) {
      if (signal.aborted || !snapshot || (history !== "ready" && !(retry && history === "error"))) return;
      const before = bars[0].time;
      changeHistory("loading");
      try {
        const page = await request(before);
        if (signal.aborted) return;
        const earlier = page.candles.filter((bar) => bar.time < before);
        if (!earlier.length) {
          changeHistory("end");
          return;
        }
        // Use the current buffer, including any ticks received during the request.
        bars = mergeCandles(earlier, bars);
        publish();
        changeHistory(page.has_more === false ? "end" : "ready");
      } catch {
        if (!signal.aborted) changeHistory("error");
      }
    }

    async function refresh(background = false) {
      if (signal.aborted || refreshing) return;
      const streaming =
        hyperliquidWs.getState() === "live" && latestTick && Date.now() - latestTick.receivedAt < 30000;
      if (background && (document.hidden || (snapshot && streaming && !needsRepair))) {
        scheduleNext();
        return;
      }
      refreshing = true;
      const tickAtStart = latestTick;
      try {
        const page = await request();
        if (signal.aborted) return;
        if (!page.candles.length) throw new Error("Data candle tidak tersedia");
        if (!snapshot && page.has_more === false) changeHistory("end");
        // A REST refresh can repair missing bars, but a delayed response must
        // never replace a more recent trade or drop a previously loaded page.
        const restLast = page.candles.at(-1)!;
        if (
          latestTick &&
          (latestTick.time < restLast.time ||
            (latestTick.time === restLast.time &&
              latestTick === tickAtStart &&
              latestTick.volume < restLast.volume))
        ) {
          latestTick = null;
        }
        bars = mergeCandles(bars, page.candles);
        if (latestTick) updateLastCandle(bars, { ...latestTick, ema_20: null, ema_50: null });
        snapshot = page;
        needsRepair = false;
        publish();
        setError("");
      } catch {
        if (!signal.aborted) setError(`Gagal memperbarui candle ${cleanSym} (${interval}). Mencoba lagi…`);
      } finally {
        refreshing = false;
        scheduleNext();
      }
    }

    function scheduleNext() {
      if (signal.aborted) return;
      clearTimeout(timer);
      const delay = !snapshot || needsRepair ? 5000 : hyperliquidWs.getState() === "live" ? 30000 : 10000;
      timer = setTimeout(() => void refresh(true), delay);
    }

    const onVisibility = () => {
      if (!document.hidden) void refresh();
    };
    actions.current = { older, refresh };
    const unsubscribeState = hyperliquidWs.subscribeState(setWsState);
    const unsubscribeCandle = hyperliquidWs.subscribeCandle(cleanSym, interval, applyTick);
    void refresh();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      controller.abort();
      actions.current = null;
      unsubscribeCandle();
      unsubscribeState();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [cleanSym, interval, limit, enabled]);

  const current =
    enabled && data?.symbol.toUpperCase() === cleanSym && data.interval === interval ? data : null;
  const currentTick =
    enabled && liveTick?.symbol === cleanSym && liveTick.interval === interval ? liveTick : null;

  return {
    data: current,
    liveTick: currentTick,
    wsState: enabled && cleanSym ? wsState : ("disconnected" as const),
    loading: !current && !error,
    error,
    reload,
    historyStatus,
    loadOlder,
  };
}
