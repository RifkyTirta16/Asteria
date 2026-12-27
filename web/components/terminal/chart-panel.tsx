import { useEffect, useRef } from "react";
import type { ChartInterval, useLiveCandles } from "@/lib/use-live-candles";
import type { OverviewMarketItem } from "@/lib/api";
import { fmtPrice } from "@/lib/formatters";
import { MiniCandleChart } from "@/components/mini-candle-chart";
import {
  createChart,
  ColorType,
  CrosshairMode,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";

interface ChartPanelProps {
  selectedSymbol: string;
  setSelectedSymbol: (symbol: string) => void;
  chartLayout: "single" | "quad";
  interval: ChartInterval;
  candles: ReturnType<typeof useLiveCandles>;
  dbMarket?: OverviewMarketItem;
}

export function ChartPanel({
  selectedSymbol,
  setSelectedSymbol,
  chartLayout,
  interval,
  candles,
  dbMarket,
}: ChartPanelProps) {
  const {
    data: candleData,
    liveTick,
    wsState: candleWsState,
    loading: candleLoading,
    error: candleError,
    reload,
  } = candles;
  const fittedChart = useRef("");
  const lastRenderedTimeRef = useRef<number>(0);
  const baseChartKeyRef = useRef<string>("");
  // Chart refs (cleaned up strictly on unmount / layout toggle)
  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const ema20SeriesRef = useRef<ISeriesApi<"Line"> | null>(null);
  const ema50SeriesRef = useRef<ISeriesApi<"Line"> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<"Histogram"> | null>(null);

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
    const candlesOut: Array<{ time: UTCTimestamp; open: number; high: number; low: number; close: number }> =
      [];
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

  const ind = candleData?.indicators || dbMarket?.timeframes?.[interval];
  const displayEma20 = liveTick?.ema_20 ?? ind?.ema_20;
  const displayEma50 = liveTick?.ema_50 ?? ind?.ema_50;
  const quadSymbols: string[] = ["BTC", "ETH", "SOL"].includes(selectedSymbol)
    ? ["BTC", "ETH", "SOL", "HYPE"]
    : ["BTC", "ETH", "SOL", selectedSymbol];

  return (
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
                ATR14%:{" "}
                {ind?.atr_pct !== null && ind?.atr_pct !== undefined ? `${ind.atr_pct.toFixed(2)}%` : "—"}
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
            <span>
              MULTI-CHART 2×2 SPLIT VIEW ({quadSymbols.join(" · ")}) — {interval.toUpperCase()}
            </span>
            <span className="text-[10px] font-normal text-[#8b9bb4]">
              Klik simbol pane untuk fokus &amp; L2 orderbook
            </span>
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
  );
}
