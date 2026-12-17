"use client";

import { useSearchParams } from "next/navigation";
import { useLiveCandles, type ChartInterval } from "@/lib/use-live-candles";
import { hyperliquidWs, type HyperliquidL2BookTick } from "@/lib/hyperliquid-ws";
import { useMarketStream } from "@/lib/use-market-stream";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { MiniCandleChart } from "@/components/mini-candle-chart";
import { Button } from "@/components/ui/button";
import {
  createChart,
  ColorType,
  CrosshairMode,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  apiMarketsOverview,
  apiMarketsScreener,
  apiMarketOrderbook,
  apiPortfolio,
  apiSetKillSwitch,
  apiClosePosition,
  apiCopilotPrepare,
  apiCopilotConfirm,
  apiCopilotCancel,
  apiWatchlistList,
  apiWatchlistAdd,
  apiWatchlistRemove,
  type OverviewResponse,
  type ScreenerItem,
  type OrderbookResponse,
  type PaperPosition,
  type ClosedTrade,
  type CopilotTicket,
} from "@/lib/api";

const QUICK_SYMBOLS = ["BTC", "ETH", "SOL", "HYPE", "DOGE", "SUI", "XRP"] as const;
const INTERVALS: readonly ChartInterval[] = ["1m", "5m", "15m", "1h", "4h", "1d"] as const;
type IntervalKey = ChartInterval;

function fmtPrice(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  if (val >= 1000) return "$" + val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (val >= 1) return "$" + val.toLocaleString(undefined, { minimumFractionDigits: 3, maximumFractionDigits: 4 });
  return "$" + val.toFixed(5);
}

function fmtUsd(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return "$" + val.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function fmtCompactUsd(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const abs = Math.abs(val);
  const sign = val < 0 ? "-" : "";
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${abs.toFixed(0)}`;
}

export default function TerminalPage() {
  return <Suspense fallback={<p className="p-4">Memuat terminal…</p>}><Terminal /></Suspense>;
}

function Terminal() {
  const symbol = useSearchParams().get("symbol")?.trim().toUpperCase() || "BTC";
  const selectedSymbol = /^[A-Z0-9]{1,24}$/.test(symbol) ? symbol : "";
  const setSelectedSymbol = (next: string) => {
    if (next === selectedSymbol) return;
    const url = new URL(window.location.href);
    url.searchParams.set("symbol", next);
    window.history.pushState(null, "", url);
  };
  const [customTicker, setCustomTicker] = useState("");
  const [interval, setIntervalState] = useState<IntervalKey>("1h");
  const [chartLayout, setChartLayout] = useState<"single" | "quad">("single");

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [screenerMap, setScreenerMap] = useState<Record<string, ScreenerItem>>({});
  const {
    data: candleData,
    liveTick,
    wsState: candleWsState,
    loading: candleLoading,
    error: candleError,
    reload,
  } = useLiveCandles(selectedSymbol, interval, 120, !!selectedSymbol && chartLayout === "single");
  const [book, setBook] = useState<OrderbookResponse | null>(null);
  const [wsBook, setWsBook] = useState<HyperliquidL2BookTick | null>(null);
  const activeWsBook = wsBook?.symbol === selectedSymbol ? wsBook : null;
  const liveOb = activeWsBook || (book?.symbol === selectedSymbol ? book.orderbook : null);
  const obSource = activeWsBook ? "hyperliquid_ws" : liveOb ? book?.source : "";
  const ticketVersion = useRef(0);
  const fittedChart = useRef("");
  const lastRenderedTimeRef = useRef<number>(0);
  const baseChartKeyRef = useRef<string>("");

  const [equity, setEquity] = useState<number | null>(null);
  const [netPnl, setNetPnl] = useState<number | null>(null);
  const [killSwitch, setKillSwitch] = useState(false);
  const [positions, setPositions] = useState<PaperPosition[]>([]);
  const [closedTrades, setClosedTrades] = useState<ClosedTrade[]>([]);
  const [portfolioError, setPortfolioError] = useState("");


  // Quick 1-Click Paper Copilot state
  const [orderSide, setOrderSide] = useState<"LONG" | "SHORT">("LONG");
  const [orderLeverage, setOrderLeverage] = useState("3");
  const [ticket, setTicket] = useState<CopilotTicket | null>(null);
  const [ticketBusy, setTicketBusy] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [statusTone, setStatusTone] = useState<"info" | "ok" | "err">("info");
  const [watchedSet, setWatchedSet] = useState<Set<string>>(new Set());

  const loadWatchlist = useCallback(async () => {
    try {
      const res = await apiWatchlistList();
      setWatchedSet(new Set((res.items || []).map((i) => i.symbol.toUpperCase())));
    } catch {
      // ignore if unauthenticated
    }
  }, []);

  const handleToggleWatch = async () => {
    const sym = selectedSymbol.toUpperCase();
    try {
      if (watchedSet.has(sym)) {
        await apiWatchlistRemove(sym);
        setWatchedSet((prev) => {
          const next = new Set(prev);
          next.delete(sym);
          return next;
        });
        setStatusTone("info");
        setStatusMessage(`${sym}-PERP dihapus dari Watchlist.`);
      } else {
        await apiWatchlistAdd(sym);
        setWatchedSet((prev) => new Set(prev).add(sym));
        setStatusTone("ok");
        setStatusMessage(`${sym}-PERP disimpan ke Watchlist.`);
      }
    } catch (err: any) {
      setStatusTone("err");
      setStatusMessage(err?.detail || "Login diperlukan untuk mengelola Watchlist.");
    }
  };

  // Bottom desk tab
  const [bottomTab, setBottomTab] = useState<"positions" | "whales" | "trades">("positions");

  // Chart refs (cleaned up strictly on unmount / layout toggle)
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const ema20SeriesRef = useRef<ISeriesApi<"Line"> | null>(null);
  const ema50SeriesRef = useRef<ISeriesApi<"Line"> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);

  const loadOverviewAndScreener = useCallback(async () => {
    try {
      const [ovRes, scrRes] = await Promise.allSettled([
        apiMarketsOverview(),
        apiMarketsScreener({ limit: 250 }),
      ]);
      if (ovRes.status === "fulfilled") {
        setOverview(ovRes.value);
      }
      if (scrRes.status === "fulfilled") {
        const map: Record<string, ScreenerItem> = {};
        for (const it of scrRes.value.items || []) {
          map[it.symbol.toUpperCase()] = it;
        }
        setScreenerMap(map);
      }
    } catch {
      // preserve previous snapshot
    }
  }, []);

  const wsConnected = useMarketStream(loadOverviewAndScreener);

  const loadPortfolio = useCallback(async () => {
    try {
      const data = await apiPortfolio();
      const eq = data.equity_usd ?? data.cash_balance;
      setEquity(eq);
      setNetPnl(eq - data.initial_equity);
      setKillSwitch(data.kill_switch_active);
      setPositions(data.positions || []);
      setClosedTrades(data.recent_trades || []);
      setPortfolioError("");
    } catch (err: any) {
      setEquity(null);
      setNetPnl(null);
      setPositions([]);
      setClosedTrades([]);
      setPortfolioError(
        err?.status === 401
          ? "Login diperlukan untuk melihat portofolio paper & membuka tiket Copilot."
          : err?.detail || "Portofolio belum tersedia."
      );
    }
  }, []);

  useEffect(() => {
    loadOverviewAndScreener();
    loadPortfolio();
    loadWatchlist();
    const id = setInterval(() => {
      loadOverviewAndScreener();
      loadPortfolio();
    }, 15000);
    return () => clearInterval(id);
  }, [loadOverviewAndScreener, loadPortfolio, loadWatchlist]);

  useEffect(() => {
    setTicket(null);
    setStatusMessage("");
    ticketVersion.current++;
  }, [selectedSymbol, orderSide, orderLeverage, interval]);

  // Subscribe to sub-second live L2 Orderbook via Hyperliquid WebSocket (with REST fallback)
  useEffect(() => {
    if (!selectedSymbol) return;
    setWsBook(null);
    return hyperliquidWs.subscribeL2Book(selectedSymbol, (tick) => {
      if (tick.symbol === selectedSymbol) {
        setWsBook(tick);
      }
    });
  }, [selectedSymbol]);

  useEffect(() => {
    if (!selectedSymbol) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function update() {
      try {
        if (!document.hidden && hyperliquidWs.getState() !== "live") {
          const response = await apiMarketOrderbook(selectedSymbol, true, 5);
          if (!disposed) setBook(response.available ? response : null);
        }
      } catch {
        if (!disposed) setBook(null);
      } finally {
        if (!disposed) timer = setTimeout(update, 10000);
      }
    }
    void update();
    return () => { disposed = true; clearTimeout(timer); };
  }, [selectedSymbol]);

  // Initialize Lightweight Charts v4 when in SINGLE layout mode
  useEffect(() => {
    if (chartLayout !== "single" || !selectedSymbol) return;
    const container = chartContainerRef.current;
    if (!container) return;

    const chart = createChart(container, {
      layout: {
        background: { type: ColorType.Solid, color: "#070a0f" },
        textColor: "#8b9bb4",
        fontFamily: "var(--font-mono), ui-monospace, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#131924" },
        horzLines: { color: "#131924" },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: "#f59e0b", width: 1, style: 2, labelBackgroundColor: "#1a2230" },
        horzLine: { color: "#f59e0b", width: 1, style: 2, labelBackgroundColor: "#1a2230" },
      },
      rightPriceScale: {
        borderColor: "#1e2633",
        scaleMargins: { top: 0.08, bottom: 0.24 },
      },
      timeScale: {
        borderColor: "#1e2633",
        timeVisible: true,
        secondsVisible: false,
      },
      width: container.clientWidth || 720,
      height: 410,
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderUpColor: "#10b981",
      borderDownColor: "#ef4444",
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    const ema20Series = chart.addLineSeries({
      color: "#f59e0b",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const ema50Series = chart.addLineSeries({
      color: "#22d3ee",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    const volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
    });
    chart.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    ema20SeriesRef.current = ema20Series;
    ema50SeriesRef.current = ema50Series;
    volumeSeriesRef.current = volumeSeries;

    const handleResize = () => {
      if (chartContainerRef.current && chartRef.current) {
        const w = chartContainerRef.current.clientWidth;
        if (w > 0) {
          chartRef.current.applyOptions({ width: w });
        }
      }
    };
    window.addEventListener("resize", handleResize);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(handleResize) : null;
    ro?.observe(container);

    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", handleResize);
      fittedChart.current = "";
      baseChartKeyRef.current = "";
      lastRenderedTimeRef.current = 0;
      chart.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      ema20SeriesRef.current = null;
      ema50SeriesRef.current = null;
      volumeSeriesRef.current = null;
    };
  }, [chartLayout, selectedSymbol]);

  // Push initial historical Hyperliquid OHLCV + EMA-20/50 + Volume into series (ZERO synthetic candles)
  useEffect(() => {
    if (
      chartLayout !== "single" ||
      !candleSeriesRef.current ||
      !ema20SeriesRef.current ||
      !ema50SeriesRef.current ||
      !volumeSeriesRef.current
    ) {
      return;
    }
    const raw = candleData?.candles || [];
    if (raw.length === 0) {
      candleSeriesRef.current.setData([]);
      ema20SeriesRef.current.setData([]);
      ema50SeriesRef.current.setData([]);
      volumeSeriesRef.current.setData([]);
      baseChartKeyRef.current = "";
      lastRenderedTimeRef.current = 0;
      return;
    }

    const sorted = [...raw].sort((a, b) => a.time - b.time);
    const seen = new Set<number>();
    const candlesOut: Array<{ time: UTCTimestamp; open: number; high: number; low: number; close: number }> = [];
    const ema20Out: Array<{ time: UTCTimestamp; value: number }> = [];
    const ema50Out: Array<{ time: UTCTimestamp; value: number }> = [];
    const volOut: Array<{ time: UTCTimestamp; value: number; color: string }> = [];

    for (const c of sorted) {
      if (seen.has(c.time)) continue;
      seen.add(c.time);
      const t = c.time as UTCTimestamp;
      candlesOut.push({ time: t, open: c.open, high: c.high, low: c.low, close: c.close });
      if (c.ema_20 !== null && Number.isFinite(c.ema_20)) {
        ema20Out.push({ time: t, value: c.ema_20 });
      }
      if (c.ema_50 !== null && Number.isFinite(c.ema_50)) {
        ema50Out.push({ time: t, value: c.ema_50 });
      }
      volOut.push({
        time: t,
        value: c.volume,
        color: c.close >= c.open ? "rgba(16, 185, 129, 0.32)" : "rgba(239, 68, 68, 0.32)",
      });
    }

    candleSeriesRef.current.setData(candlesOut);
    ema20SeriesRef.current.setData(ema20Out);
    ema50SeriesRef.current.setData(ema50Out);
    volumeSeriesRef.current.setData(volOut);
    lastRenderedTimeRef.current = candlesOut.length ? Number(candlesOut[candlesOut.length - 1].time) : 0;
    const key = `${candleData?.symbol?.toUpperCase()}/${candleData?.interval}`;
    baseChartKeyRef.current = key;
    if (fittedChart.current !== key) chartRef.current?.timeScale().fitContent();
    fittedChart.current = key;
  }, [candleData, chartLayout]);

  // Apply sub-second real-time Hyperliquid WS ticks incrementally (zero flicker, preserves zoom/pan)
  useEffect(() => {
    if (
      chartLayout !== "single" ||
      !liveTick ||
      !candleSeriesRef.current ||
      !ema20SeriesRef.current ||
      !ema50SeriesRef.current ||
      !volumeSeriesRef.current
    ) {
      return;
    }
    const tickKey = `${liveTick.symbol}/${liveTick.interval}`;
    if (baseChartKeyRef.current !== tickKey) return;
    if (liveTick.time < lastRenderedTimeRef.current) return;

    const t = liveTick.time as UTCTimestamp;
    candleSeriesRef.current.update({
      time: t,
      open: liveTick.open,
      high: liveTick.high,
      low: liveTick.low,
      close: liveTick.close,
    });
    volumeSeriesRef.current.update({
      time: t,
      value: liveTick.volume,
      color: liveTick.close >= liveTick.open ? "rgba(16, 185, 129, 0.32)" : "rgba(239, 68, 68, 0.32)",
    });
    if (liveTick.ema_20 !== null && Number.isFinite(liveTick.ema_20)) {
      ema20SeriesRef.current.update({ time: t, value: liveTick.ema_20 });
    }
    if (liveTick.ema_50 !== null && Number.isFinite(liveTick.ema_50)) {
      ema50SeriesRef.current.update({ time: t, value: liveTick.ema_50 });
    }
    lastRenderedTimeRef.current = liveTick.time;
  }, [liveTick, chartLayout]);

  const handleCustomTickerSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = customTicker.trim().toUpperCase();
    if (/^[A-Z0-9]{1,24}$/.test(cleaned)) {
      setSelectedSymbol(cleaned);
      setCustomTicker("");
    } else {
      setStatusTone("err");
      setStatusMessage("Simbol tidak valid.");
    }
  };

  const handleToggleKillSwitch = async () => {
    setStatusMessage("");
    try {
      const res = await apiSetKillSwitch(!killSwitch);
      setKillSwitch(res.kill_switch_active);
      setStatusTone(res.kill_switch_active ? "err" : "ok");
      setStatusMessage(
        res.kill_switch_active
          ? "KILL-SWITCH AKTIF — seluruh tiket order baru diblokir di server."
          : "Kill-Switch dinonaktifkan."
      );
    } catch (err: any) {
      setStatusTone("err");
      setStatusMessage(err?.detail || "Gagal mengubah Kill-Switch (pastikan sudah login).");
    }
  };

  const handlePrepareTicket = async () => {
    const version = ++ticketVersion.current;
    setTicketBusy(true);
    setStatusMessage("");
    setTicket(null);
    try {
      const lev = Math.max(1, Math.min(10, parseFloat(orderLeverage) || 3));
      const res = await apiCopilotPrepare({
        symbol: selectedSymbol,
        side: orderSide,
        leverage: lev,
        allow_live_fetch: true,
      });
      if (version !== ticketVersion.current || res.symbol !== selectedSymbol || res.side !== orderSide) return;
      setTicket(res);
      setStatusTone("info");
      setStatusMessage(`Tiket ${res.ticket_id} disiapkan (TTL ${res.ttl_seconds}s, drift guard 30 bps).`);
    } catch (err: any) {
      setStatusTone("err");
      setStatusMessage(err?.detail || "Gagal menyiapkan tiket Paper Copilot (pastikan login & simbol aktif di ingestor).");
    } finally {
      setTicketBusy(false);
    }
  };

  const handleConfirmTicket = async () => {
    if (!ticket || ticket.symbol !== selectedSymbol || ticket.side !== orderSide) return;
    setTicketBusy(true);
    try {
      const res = await apiCopilotConfirm({
        ticket_id: ticket.ticket_id,
        confirm_token: ticket.confirm_token,
      });
      setTicket(null);
      setStatusTone("ok");
      setStatusMessage(
        `PAPER FILLED: ${res.side} ${res.symbol} @ ${fmtPrice(res.entry_price)} (drift ${res.drift_bps} bps).`
      );
      await loadPortfolio();
    } catch (err: any) {
      setStatusTone("err");
      setStatusMessage(err?.detail || "Konfirmasi tiket ditolak server.");
    } finally {
      setTicketBusy(false);
    }
  };

  const handleCancelTicket = async () => {
    if (!ticket || ticket.symbol !== selectedSymbol || ticket.side !== orderSide) return;
    setTicketBusy(true);
    try {
      await apiCopilotCancel({ ticket_id: ticket.ticket_id, confirm_token: ticket.confirm_token });
      setTicket(null);
      setStatusTone("info");
      setStatusMessage("Tiket dibatalkan.");
    } catch (err: any) {
      setStatusTone("err");
      setStatusMessage(err?.detail || "Gagal membatalkan tiket.");
    } finally {
      setTicketBusy(false);
    }
  };

  const handleClosePosition = async (positionId: number) => {
    setStatusMessage("");
    try {
      const res = await apiClosePosition(positionId);
      setStatusTone("ok");
      setStatusMessage(
        `Posisi ${res.symbol} ditutup (paper). Realized PnL: ${
          Number(res.realized_pnl_usd) >= 0 ? "+" : ""
        }${fmtUsd(Number(res.realized_pnl_usd))}.`
      );
      await loadPortfolio();
    } catch (err: any) {
      setStatusTone("err");
      setStatusMessage(err?.detail || "Gagal menutup posisi paper.");
    }
  };

  if (!selectedSymbol) return <><Navbar /><p role="alert" className="p-4">Simbol tidak valid. <a href="/terminal" className="underline">Kembali ke BTC</a></p></>;

  const dbMarket = overview?.markets?.[selectedSymbol];
  const scrMarket = screenerMap[selectedSymbol];
  const markPrice =
    liveTick?.close ??
    activeWsBook?.mid_price ??
    dbMarket?.mark_price ??
    scrMarket?.mark_price ??
    candleData?.indicators?.last_close;
  const apr =
    dbMarket?.funding_rate_annualized_pct ??
    scrMarket?.funding_rate_annualized_pct ??
    (dbMarket ? dbMarket.funding_rate_hourly * 24 * 365 * 100 : null);
  const openInterest = dbMarket?.open_interest_usd ?? scrMarket?.open_interest_usd;
  const ob = liveOb || dbMarket?.orderbook;
  const ind = candleData?.indicators || dbMarket?.timeframes?.[interval];
  const displayEma20 = liveTick?.ema_20 ?? ind?.ema_20;
  const displayEma50 = liveTick?.ema_50 ?? ind?.ema_50;

  const bidDepth = ob?.bid_depth_usd ?? 0;
  const askDepth = ob?.ask_depth_usd ?? 0;
  const totalDepth = bidDepth + askDepth;
  const bidPct = totalDepth > 0 ? (bidDepth / totalDepth) * 100 : 50;

  const asksLadder = [...(liveOb?.asks || [])].slice(0, 5).reverse();
  const bidsLadder = (liveOb?.bids || []).slice(0, 5);
  const maxLevelNotional = Math.max(
    1,
    ...asksLadder.map((l) => l.notional_usd),
    ...bidsLadder.map((l) => l.notional_usd)
  );

  const quadSymbols: string[] = ["BTC", "ETH", "SOL"].includes(selectedSymbol)
    ? ["BTC", "ETH", "SOL", "HYPE"]
    : ["BTC", "ETH", "SOL", selectedSymbol];

  const isWatched = watchedSet.has(selectedSymbol.toUpperCase());

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Top Pair + Controls + Account Strip */}
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2.5 font-mono text-xs tabular-nums">
          <div className="flex flex-wrap items-center gap-2.5">
            {/* Quick Symbol Switcher */}
            <div className="flex items-center border border-[#243042] bg-[#06090e] overflow-x-auto">
              {QUICK_SYMBOLS.map((sym) => (
                <button
                  key={sym}
                  type="button"
                  onClick={() => setSelectedSymbol(sym)}
                  className={`px-2 py-1 text-[11px] font-bold tracking-wider transition-colors ${
                    selectedSymbol === sym
                      ? "bg-amber-500 text-[#05070a]"
                      : "text-[#9fb0c7] hover:bg-[#141c29] hover:text-[#e6edf3]"
                  }`}
                >
                  {sym}
                </button>
              ))}
              {!QUICK_SYMBOLS.includes(selectedSymbol as any) && (
                <span className="px-2 py-1 text-[11px] font-bold bg-amber-500 text-[#05070a]">
                  {selectedSymbol}
                </span>
              )}
            </div>

            {/* Any Hyperliquid Ticker Jump + Watchlist Pin */}
            <form onSubmit={handleCustomTickerSubmit} className="flex items-center">
              <input
                value={customTicker}
                onChange={(e) => setCustomTicker(e.target.value)}
                placeholder="Ticker…"
                className="h-7 w-20 px-2 bg-[#06090e] border border-[#243042] text-[11px] uppercase text-[#e6edf3] placeholder:text-[#55647a] focus:outline-none focus:border-amber-500"
              />
              <button
                type="submit"
                className="h-7 px-2 bg-[#141b26] border border-l-0 border-[#243042] hover:border-amber-500 text-[10px] font-bold text-amber-400"
              >
                GO
              </button>
            </form>
            <button
              type="button"
              onClick={handleToggleWatch}
              className={`h-7 px-2 border text-[10px] font-bold transition-colors ${
                isWatched
                  ? "bg-amber-500/20 border-amber-400 text-amber-300"
                  : "bg-[#0c1118] border-[#243042] text-[#8b9bb4] hover:border-amber-500/60"
              }`}
            >
              {isWatched ? "★ WATCHING" : "☆ WATCH"}
            </button>

            {/* Interval Switcher */}
            <div className="flex items-center border border-[#243042] bg-[#06090e]">
              {INTERVALS.map((tf) => (
                <button
                  key={tf}
                  type="button"
                  onClick={() => setIntervalState(tf)}
                  className={`px-2 py-1 text-[11px] font-bold uppercase transition-colors ${
                    interval === tf
                      ? "bg-cyan-500/20 text-cyan-300 border-b-2 border-cyan-400"
                      : "text-[#7c8da6] hover:text-[#e6edf3]"
                  }`}
                >
                  {tf}
                </button>
              ))}
            </div>

            {/* Layout Mode: SINGLE vs QUAD 2x2 */}
            <div className="flex items-center border border-[#243042] bg-[#06090e]">
              <button
                type="button"
                onClick={() => setChartLayout("single")}
                className={`px-2 py-1 text-[10px] font-bold ${
                  chartLayout === "single" ? "bg-amber-500 text-[#05070a]" : "text-[#8b9bb4] hover:text-[#e6edf3]"
                }`}
              >
                1× SINGLE
              </button>
              <button
                type="button"
                onClick={() => setChartLayout("quad")}
                className={`px-2 py-1 text-[10px] font-bold ${
                  chartLayout === "quad" ? "bg-amber-500 text-[#05070a]" : "text-[#8b9bb4] hover:text-[#e6edf3]"
                }`}
              >
                2×2 QUAD
              </button>
            </div>

            {/* Live Stats */}
            <div className="flex flex-wrap items-center gap-3.5 pl-1">
              <div>
                <div className="text-[9px] text-[#7c8da6]">MARK ({selectedSymbol})</div>
                <div className="text-sm font-bold text-cyan-300">{fmtPrice(markPrice)}</div>
              </div>
              <div>
                <div className="text-[9px] text-[#7c8da6]">FUND APR</div>
                <div className={`font-bold ${(apr ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                  {apr !== null && apr !== undefined ? `${apr >= 0 ? "+" : ""}${apr.toFixed(1)}%` : "—"}
                </div>
              </div>
              <div className="hidden md:block">
                <div className="text-[9px] text-[#7c8da6]">OPEN INT</div>
                <div className="text-[#e6edf3] font-semibold">{fmtCompactUsd(openInterest)}</div>
              </div>
              <div className="hidden xl:block">
                <div className="text-[9px] text-[#7c8da6]">ADX / ER</div>
                <div className="text-[#e6edf3]">
                  {ind?.adx_14 !== null && ind?.adx_14 !== undefined ? ind.adx_14.toFixed(1) : "—"} /{" "}
                  {ind?.efficiency_ratio_20 !== null && ind?.efficiency_ratio_20 !== undefined
                    ? ind.efficiency_ratio_20.toFixed(2)
                    : "—"}
                </div>
              </div>
              <div className="hidden xl:block">
                <div className="text-[9px] text-[#7c8da6]">REGIME</div>
                <div className="text-amber-400 font-bold uppercase">
                  {(ind?.regime || dbMarket?.regime_1h || "N/A").replace("_", " ")}
                </div>
              </div>
            </div>
          </div>

          {/* Account Equity & High-Contrast Kill-Switch */}
          <div className="flex flex-wrap items-center gap-3">
            <div className="text-right">
              <div className="text-[9px] text-[#7c8da6]">PAPER EQUITY</div>
              <div className="font-bold text-[#e6edf3]">{equity !== null ? fmtUsd(equity) : "—"}</div>
            </div>
            <div className="text-right">
              <div className="text-[9px] text-[#7c8da6]">NET PNL</div>
              <div className={`font-bold ${(netPnl ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                {netPnl !== null ? `${netPnl >= 0 ? "+" : ""}${fmtUsd(netPnl)}` : "—"}
              </div>
            </div>
            <Button
              variant={killSwitch ? "destructive" : "outline"}
              size="sm"
              onClick={handleToggleKillSwitch}
              className={
                killSwitch
                  ? "bg-red-600 text-white border-red-400"
                  : "border-red-500/60 bg-[#1a0d10] text-red-300 hover:bg-red-950/80 hover:text-red-100"
              }
            >
              {killSwitch ? "KILL-SWITCH AKTIF" : "AKTIFKAN KILL-SWITCH"}
            </Button>
          </div>
        </div>

        {statusMessage && (
          <div
            className={`px-3 py-2 font-mono text-xs border ${
              statusTone === "err"
                ? "border-red-500/50 bg-red-950/40 text-red-300"
                : statusTone === "ok"
                  ? "border-emerald-500/50 bg-emerald-950/40 text-emerald-300"
                  : "border-cyan-500/50 bg-cyan-950/35 text-cyan-200"
            }`}
          >
            {statusMessage}
          </div>
        )}

        {/* Primary 12-Col Terminal Workspace */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* Left 8 Columns: Single OHLCV Chart OR 2x2 Quad Multi-Chart Split */}
          <section className="xl:col-span-8 terminal-panel flex flex-col">
            <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
              {chartLayout === "single" ? (
                <>
                  <div className="flex items-center gap-3">
                    <span>
                      {selectedSymbol}/USD PERP — {interval.toUpperCase()} OHLCV
                    </span>
                    <span className="text-[10px] font-normal text-amber-300">
                      ● EMA20: {displayEma20 !== null && displayEma20 !== undefined ? fmtPrice(displayEma20) : "—"}
                    </span>
                    <span className="text-[10px] font-normal text-cyan-300">
                      ● EMA50: {displayEma50 !== null && displayEma50 !== undefined ? fmtPrice(displayEma50) : "—"}
                    </span>
                    <span className="hidden sm:inline text-[10px] font-normal text-[#8b9bb4]">
                      ATR14%: {ind?.atr_pct !== null && ind?.atr_pct !== undefined ? `${ind.atr_pct.toFixed(2)}%` : "—"}
                    </span>
                  </div>
                  <div className="flex items-center gap-2 text-[10px] font-normal text-[#8b9bb4]">
                    {candleWsState === "live" && liveTick ? (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 border border-emerald-500/45 bg-emerald-950/40 text-emerald-300 font-bold">
                        <span className="h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />
                        WS REALTIME
                      </span>
                    ) : candleWsState === "connecting" ? (
                      <span className="px-1.5 py-0.5 border border-amber-500/40 bg-amber-950/30 text-amber-300">
                        WS CONNECTING…
                      </span>
                    ) : candleData ? (
                      <span>{candleData.candles.length} BARS (REST)</span>
                    ) : null}
                    <button
                      type="button"
                      onClick={reload}
                      className="px-1.5 py-0.5 border border-[#243042] hover:border-amber-500 text-[#cbd5e1]"
                    >
                      RELOAD
                    </button>
                  </div>
                </>
              ) : (
                <>
                  <span>MULTI-CHART 2×2 SPLIT VIEW ({quadSymbols.join(" · ")}) — {interval.toUpperCase()}</span>
                  <span className="text-[10px] font-normal text-[#8b9bb4]">Klik simbol pane untuk fokus &amp; L2 orderbook</span>
                </>
              )}
            </div>

            {chartLayout === "single" ? (
              <div className="relative p-2 bg-[#070a0f]">
                <div ref={chartContainerRef} className="w-full h-[410px]" />
                {candleLoading && !candleData && (
                  <div className="absolute inset-0 flex items-center justify-center bg-[#070a0f]/80 font-mono text-xs text-amber-400">
                    Memuat candle live Hyperliquid ({selectedSymbol} {interval})…
                  </div>
                )}
                {candleError && (
                  <div className="mt-2 p-2 border border-red-500/40 bg-red-950/30 font-mono text-xs text-red-300">
                    {candleError} (Zero synthetic candles ditampilkan.)
                  </div>
                )}
              </div>
            ) : (
              <div className="p-2 grid grid-cols-1 md:grid-cols-2 gap-2 bg-[#05070a]">
                {quadSymbols.map((sym) => (
                  <MiniCandleChart
                    key={`${sym}-${interval}`}
                    symbol={sym}
                    interval={interval}
                    active={selectedSymbol === sym}
                    onSelect={(s) => setSelectedSymbol(s)}
                  />
                ))}
              </div>
            )}
          </section>

          {/* Right 4 Columns: Live L2 Depth Ladder + 1-Click Paper Copilot Ticket */}
          <div className="xl:col-span-4 space-y-3">
            {/* Live L2 Orderbook Depth Ladder */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                <span>L2 ORDERBOOK LADDER ({selectedSymbol})</span>
                <span className="text-[10px] text-[#8b9bb4]">
                  {ob ? `${ob.spread_bps.toFixed(2)} BPS` : "—"}{" "}
                  {obSource === "hyperliquid_ws" ? (
                    <span className="text-emerald-400 font-bold">· WS LIVE</span>
                  ) : obSource === "hyperliquid_live" ? (
                    "· LIVE"
                  ) : (
                    ""
                  )}
                </span>
              </div>
              <div className="p-2.5 font-mono text-[11px] tabular-nums space-y-2">
                {ob ? (
                  <>
                    {/* Top 5 Asks Ladder */}
                    {asksLadder.length > 0 && (
                      <div className="space-y-0.5">
                        <div className="grid grid-cols-3 text-[9px] text-[#7c8da6] px-1">
                          <span>PRICE (USD)</span>
                          <span className="text-right">SIZE</span>
                          <span className="text-right">NOTIONAL</span>
                        </div>
                        {asksLadder.map((lv, idx) => {
                          const w = Math.max(4, Math.min(100, (lv.notional_usd / maxLevelNotional) * 100));
                          return (
                            <div
                              key={`ask-${idx}`}
                              className="relative grid grid-cols-3 px-1 py-0.5 overflow-hidden"
                            >
                              <div
                                className="absolute right-0 top-0 bottom-0 bg-red-500/18 pointer-events-none"
                                style={{ width: `${w}%` }}
                              />
                              <span className="relative text-red-300 font-semibold">{fmtPrice(lv.price)}</span>
                              <span className="relative text-right text-[#cbd5e1]">{lv.size.toFixed(3)}</span>
                              <span className="relative text-right text-[#9fb0c7]">
                                {fmtCompactUsd(lv.notional_usd)}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Spread / Best Bid-Ask Separator */}
                    <div className="flex items-center justify-between px-2 py-1 bg-[#0d121b] border-y border-[#1e2633] text-[10px]">
                      <span className="text-emerald-300 font-bold">BID {fmtPrice(ob.best_bid)}</span>
                      <span className="text-amber-400">SPREAD {ob.spread_bps.toFixed(2)} BPS</span>
                      <span className="text-red-300 font-bold">ASK {fmtPrice(ob.best_ask)}</span>
                    </div>

                    {/* Top 5 Bids Ladder */}
                    {bidsLadder.length > 0 && (
                      <div className="space-y-0.5">
                        {bidsLadder.map((lv, idx) => {
                          const w = Math.max(4, Math.min(100, (lv.notional_usd / maxLevelNotional) * 100));
                          return (
                            <div
                              key={`bid-${idx}`}
                              className="relative grid grid-cols-3 px-1 py-0.5 overflow-hidden"
                            >
                              <div
                                className="absolute right-0 top-0 bottom-0 bg-emerald-500/18 pointer-events-none"
                                style={{ width: `${w}%` }}
                              />
                              <span className="relative text-emerald-300 font-semibold">{fmtPrice(lv.price)}</span>
                              <span className="relative text-right text-[#cbd5e1]">{lv.size.toFixed(3)}</span>
                              <span className="relative text-right text-[#9fb0c7]">
                                {fmtCompactUsd(lv.notional_usd)}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Visual Bid/Ask Depth Imbalance Bar */}
                    <div className="pt-1">
                      <div className="flex justify-between text-[10px] mb-1">
                        <span className="text-emerald-400">
                          BID {bidPct.toFixed(1)}% ({fmtCompactUsd(bidDepth)})
                        </span>
                        <span className="text-red-400">
                          ASK {(100 - bidPct).toFixed(1)}% ({fmtCompactUsd(askDepth)})
                        </span>
                      </div>
                      <div className="h-2 w-full bg-red-500/40 overflow-hidden flex border border-[#1e2633]">
                        <div
                          className="h-full bg-emerald-500/80 transition-all"
                          style={{ width: `${Math.max(4, Math.min(96, bidPct))}%` }}
                        />
                      </div>
                    </div>
                  </>
                ) : (
                  <div className="py-4 text-center text-[#697991]">
                    Memuat orderbook L2 {selectedSymbol}…
                  </div>
                )}
              </div>
            </section>

            {/* 1-Click Paper Copilot Order Ticket */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                <span>1-CLICK PAPER COPILOT TICKET</span>
                <span className="text-[10px] text-red-400">PAPER ONLY</span>
              </div>
              <div className="p-3 font-mono text-xs space-y-2.5 tabular-nums">
                <div className="grid grid-cols-2 gap-1.5">
                  <button
                    type="button"
                    onClick={() => setOrderSide("LONG")}
                    className={`py-1.5 text-xs font-bold border transition-colors ${
                      orderSide === "LONG"
                        ? "bg-emerald-600 text-white border-emerald-400"
                        : "bg-[#0d131c] text-[#8b9bb4] border-[#243042] hover:text-emerald-300"
                    }`}
                  >
                    LONG {selectedSymbol}
                  </button>
                  <button
                    type="button"
                    onClick={() => setOrderSide("SHORT")}
                    className={`py-1.5 text-xs font-bold border transition-colors ${
                      orderSide === "SHORT"
                        ? "bg-red-600 text-white border-red-400"
                        : "bg-[#0d131c] text-[#8b9bb4] border-[#243042] hover:text-red-300"
                    }`}
                  >
                    SHORT {selectedSymbol}
                  </button>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <label className="text-[10px] text-[#8b9bb4] uppercase">LEVERAGE (1X–10X)</label>
                  <div className="flex items-center gap-1">
                    {["2", "3", "5", "10"].map((lv) => (
                      <button
                        key={lv}
                        type="button"
                        onClick={() => setOrderLeverage(lv)}
                        className={`px-2 py-0.5 text-[11px] border ${
                          orderLeverage === lv
                            ? "bg-amber-500 text-[#05070a] border-amber-400 font-bold"
                            : "bg-[#0c1118] text-[#9fb0c7] border-[#243042]"
                        }`}
                      >
                        {lv}x
                      </button>
                    ))}
                  </div>
                </div>

                <Button
                  onClick={handlePrepareTicket}
                  disabled={ticketBusy || killSwitch || !selectedSymbol || !!portfolioError}
                  className="w-full"
                >
                  {ticketBusy ? "EVALUATING RISKGATE…" : `SIAPKAN TIKET ${orderSide} ${selectedSymbol}`}
                </Button>

                {ticket && ticket.symbol === selectedSymbol && ticket.side === orderSide && (
                  <div className="p-2.5 bg-[#0f131b] border border-amber-500/50 space-y-2 text-[11px]">
                    <div className="flex items-center justify-between text-amber-400 font-bold">
                      <span>TICKET {ticket.ticket_id.slice(0, 12)}</span>
                      <span>TTL {ticket.ttl_seconds}s</span>
                    </div>
                    <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-[#cbd5e1]">
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">Mark</span>
                        <span>{fmtPrice(ticket.prepared_mark_price)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">Size</span>
                        <span>
                          {ticket.position_size_coins?.toFixed(4)} {ticket.symbol}
                        </span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-red-400">Stop Loss</span>
                        <span className="text-red-300">{fmtPrice(ticket.stop_loss)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-emerald-400">Take Profit</span>
                        <span className="text-emerald-300">{fmtPrice(ticket.take_profit)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">Margin</span>
                        <span>{fmtUsd(ticket.margin_required_usd)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">Max Risk</span>
                        <span className="text-amber-300">{fmtUsd(ticket.max_loss_usd)}</span>
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-2 pt-1">
                      <Button size="sm" onClick={handleConfirmTicket} disabled={ticketBusy}>
                        KONFIRMASI PAPER
                      </Button>
                      <Button variant="outline" size="sm" onClick={handleCancelTicket} disabled={ticketBusy}>
                        BATALKAN
                      </Button>
                    </div>
                  </div>
                )}

                <p className="text-[10px] text-[#697991] leading-snug">
                  SL/TP otomatis berbasis 2.2× ATR-14 &amp; R:R ≥ 2.8, dikunci RiskGate (risk ≤ 2%, drift ≤ 30 bps).
                </p>
              </div>
            </section>
          </div>
        </div>

        {/* Bottom Tabbed Blotter: Open Positions | Whale Radar | Closed Trades */}
        <section className="terminal-panel">
          <div className="flex items-center justify-between border-b border-[#1e2633] bg-[#0f141c] font-mono">
            <div className="flex items-center">
              {(
                [
                  { id: "positions", label: `OPEN POSITIONS (${positions.length})` },
                  { id: "whales", label: `WHALE RADAR (${overview?.whales?.length ?? 0})` },
                  { id: "trades", label: `CLOSED TRADES (${closedTrades.length})` },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setBottomTab(tab.id)}
                  className={`px-3.5 py-2 text-[11px] font-bold tracking-wider border-r border-[#18202c] ${
                    bottomTab === tab.id
                      ? "bg-[#0a0d12] text-amber-400 border-t-2 border-t-amber-500"
                      : "text-[#8b9bb4] hover:text-[#e6edf3]"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            {portfolioError && (
              <span className="px-3 text-[10px] text-amber-400 hidden sm:inline">{portfolioError}</span>
            )}
          </div>

          <div className="overflow-x-auto font-mono text-xs tabular-nums">
            {bottomTab === "positions" && (
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                    <th className="text-left px-3 py-1.5">SYMBOL</th>
                    <th className="text-left px-2 py-1.5">SIDE</th>
                    <th className="text-right px-2 py-1.5">SIZE</th>
                    <th className="text-right px-2 py-1.5">ENTRY</th>
                    <th className="text-right px-2 py-1.5">STOP LOSS</th>
                    <th className="text-right px-2 py-1.5">TAKE PROFIT</th>
                    <th className="text-right px-2 py-1.5">MARGIN</th>
                    <th className="text-right px-2 py-1.5">UNREALIZED PNL</th>
                    <th className="text-right px-3 py-1.5">ACTION</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#141a24]">
                  {positions.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="px-3 py-5 text-center text-[#697991]">
                        {portfolioError || "Tidak ada posisi paper terbuka."}
                      </td>
                    </tr>
                  ) : (
                    positions.map((pos) => (
                      <tr key={pos.id} className="hover:bg-[#111722]">
                        <td className="px-3 py-2 font-bold text-amber-400">{pos.symbol}-PERP</td>
                        <td
                          className={`px-2 py-2 font-bold ${
                            pos.side === "LONG" ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {pos.side}
                        </td>
                        <td className="px-2 py-2 text-right">
                          {pos.size_coins.toFixed(4)} {pos.symbol}
                        </td>
                        <td className="px-2 py-2 text-right">{fmtPrice(pos.entry_price)}</td>
                        <td className="px-2 py-2 text-right text-red-300">{fmtPrice(pos.stop_loss)}</td>
                        <td className="px-2 py-2 text-right text-emerald-300">{fmtPrice(pos.take_profit)}</td>
                        <td className="px-2 py-2 text-right">{fmtUsd(pos.margin_locked_usd)}</td>
                        <td
                          className={`px-2 py-2 text-right font-bold ${
                            pos.unrealized_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {pos.unrealized_pnl_usd >= 0 ? "+" : ""}
                          {fmtUsd(pos.unrealized_pnl_usd)}
                        </td>
                        <td className="px-3 py-2 text-right">
                          <Button variant="outline" size="sm" onClick={() => handleClosePosition(pos.id)}>
                            CLOSE
                          </Button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            )}

            {bottomTab === "whales" && (
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                    <th className="text-left px-3 py-1.5">LABEL</th>
                    <th className="text-left px-2 py-1.5">TYPE</th>
                    <th className="text-right px-2 py-1.5">ACCOUNT VALUE</th>
                    <th className="text-right px-2 py-1.5">NOTIONAL</th>
                    <th className="text-right px-2 py-1.5">UW LONG</th>
                    <th className="text-right px-2 py-1.5">UW SHORT</th>
                    <th className="text-center px-3 py-1.5">SIGNAL QUALITY</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#141a24]">
                  {(overview?.whales || []).length === 0 ? (
                    <tr>
                      <td colSpan={7} className="px-3 py-5 text-center text-[#697991]">
                        Belum ada snapshot whale di database.
                      </td>
                    </tr>
                  ) : (
                    (overview?.whales || []).map((w) => (
                      <tr key={w.address} className="hover:bg-[#111722]">
                        <td className="px-3 py-2 font-semibold">{w.label}</td>
                        <td className="px-2 py-2 text-[11px] text-[#9fb0c7] uppercase">
                          {w.wallet_type.replace("_", " ")}
                        </td>
                        <td className="px-2 py-2 text-right text-cyan-300">
                          {fmtCompactUsd(w.account_value_usd)}
                        </td>
                        <td className="px-2 py-2 text-right">{fmtCompactUsd(w.total_notional_usd)}</td>
                        <td className="px-2 py-2 text-right">{w.underwater_long_pct.toFixed(0)}%</td>
                        <td className="px-2 py-2 text-right">{w.underwater_short_pct.toFixed(0)}%</td>
                        <td className="px-3 py-2 text-center uppercase text-amber-300">{w.signal_quality}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            )}

            {bottomTab === "trades" && (
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                    <th className="text-left px-3 py-1.5">SYMBOL</th>
                    <th className="text-left px-2 py-1.5">SIDE</th>
                    <th className="text-right px-2 py-1.5">REALIZED PNL</th>
                    <th className="text-right px-2 py-1.5">FEE</th>
                    <th className="text-left px-2 py-1.5">REASON</th>
                    <th className="text-right px-3 py-1.5">CLOSED UTC</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#141a24]">
                  {closedTrades.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="px-3 py-5 text-center text-[#697991]">
                        Belum ada riwayat trade paper tertutup.
                      </td>
                    </tr>
                  ) : (
                    closedTrades.map((t, idx) => (
                      <tr key={`${t.symbol}-${t.closed_at_utc}-${idx}`} className="hover:bg-[#111722]">
                        <td className="px-3 py-2 font-bold text-amber-400">{t.symbol}-PERP</td>
                        <td className={t.side === "LONG" ? "px-2 py-2 text-emerald-400" : "px-2 py-2 text-red-400"}>
                          {t.side}
                        </td>
                        <td
                          className={`px-2 py-2 text-right font-bold ${
                            t.realized_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {t.realized_pnl_usd >= 0 ? "+" : ""}
                          {fmtUsd(t.realized_pnl_usd)}
                        </td>
                        <td className="px-2 py-2 text-right text-[#9fb0c7]">-{fmtUsd(t.total_fee_usd)}</td>
                        <td className="px-2 py-2 text-[#a7b7ce]">{t.close_reason}</td>
                        <td className="px-3 py-2 text-right text-[#7c8da6]">{t.closed_at_utc}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            )}
          </div>
        </section>
      </main>

      <StatusBar wsConnected={wsConnected || candleWsState === "live"} />
    </div>
  );
}
