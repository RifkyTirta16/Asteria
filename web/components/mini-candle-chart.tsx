"use client";

import { useEffect, useRef } from "react";
import {
  createChart,
  ColorType,
  CrosshairMode,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import { useLiveCandles, type ChartInterval } from "@/lib/use-live-candles";

interface MiniCandleChartProps {
  symbol: string;
  interval: ChartInterval;
  active?: boolean;
  onSelect?: (symbol: string) => void;
}

export function MiniCandleChart({ symbol, interval, active, onSelect }: MiniCandleChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const ema20Ref = useRef<ISeriesApi<"Line"> | null>(null);
  const lastRenderedTimeRef = useRef<number>(0);
  const baseKeyRef = useRef<string>("");

  const { data, liveTick, wsState, error } = useLiveCandles(symbol, interval, 80);
  const fitted = useRef(false);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#070a0f" },
        textColor: "#7c8da6",
        fontFamily: "var(--font-mono), ui-monospace, monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: "#111722" },
        horzLines: { color: "#111722" },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: "#18202c",
        scaleMargins: { top: 0.1, bottom: 0.14 },
      },
      timeScale: { borderColor: "#18202c", timeVisible: true, secondsVisible: false },
      width: el.clientWidth || 360,
      height: 192,
    });
    const cs = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderUpColor: "#10b981",
      borderDownColor: "#ef4444",
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });
    const ema = chart.addLineSeries({
      color: "#f59e0b",
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    chartRef.current = chart;
    candleRef.current = cs;
    ema20Ref.current = ema;

    const onResize = () => {
      if (containerRef.current && chartRef.current) {
        chartRef.current.applyOptions({ width: containerRef.current.clientWidth || 360 });
      }
    };
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      baseKeyRef.current = "";
      lastRenderedTimeRef.current = 0;
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      ema20Ref.current = null;
    };
  }, []);

  // Load initial historical bars once per symbol/interval
  useEffect(() => {
    if (!candleRef.current || !ema20Ref.current) return;
    const raw = data?.candles || [];
    if (raw.length === 0) {
      candleRef.current.setData([]);
      ema20Ref.current.setData([]);
      baseKeyRef.current = "";
      lastRenderedTimeRef.current = 0;
      return;
    }
    const sorted = [...raw].sort((a, b) => a.time - b.time);
    const seen = new Set<number>();
    const candlesOut: Array<{ time: UTCTimestamp; open: number; high: number; low: number; close: number }> = [];
    const emaOut: Array<{ time: UTCTimestamp; value: number }> = [];
    for (const c of sorted) {
      if (seen.has(c.time)) continue;
      seen.add(c.time);
      const t = c.time as UTCTimestamp;
      candlesOut.push({ time: t, open: c.open, high: c.high, low: c.low, close: c.close });
      if (c.ema_20 !== null && Number.isFinite(c.ema_20)) {
        emaOut.push({ time: t, value: c.ema_20 });
      }
    }
    candleRef.current.setData(candlesOut);
    ema20Ref.current.setData(emaOut);
    lastRenderedTimeRef.current = candlesOut.length ? Number(candlesOut[candlesOut.length - 1].time) : 0;
    baseKeyRef.current = `${data?.symbol?.toUpperCase()}/${data?.interval}`;
    if (!fitted.current) chartRef.current?.timeScale().fitContent();
    fitted.current = true;
  }, [data]);

  // Apply sub-second real-time Hyperliquid WS ticks incrementally (zero flicker)
  useEffect(() => {
    if (!liveTick || !candleRef.current || !ema20Ref.current) return;
    if (baseKeyRef.current !== `${liveTick.symbol}/${liveTick.interval}`) return;
    if (liveTick.time < lastRenderedTimeRef.current) return;

    const t = liveTick.time as UTCTimestamp;
    candleRef.current.update({
      time: t,
      open: liveTick.open,
      high: liveTick.high,
      low: liveTick.low,
      close: liveTick.close,
    });
    if (liveTick.ema_20 !== null && Number.isFinite(liveTick.ema_20)) {
      ema20Ref.current.update({ time: t, value: liveTick.ema_20 });
    }
    lastRenderedTimeRef.current = liveTick.time;
  }, [liveTick]);

  const ind = data?.indicators;
  const lastClose = liveTick?.close ?? ind?.last_close;

  return (
    <div
      className={`border bg-[#070a0f] flex flex-col transition-colors ${
        active ? "border-amber-500/80" : "border-[#1e2633] hover:border-[#34445c]"
      }`}
    >
      <div className="px-2.5 py-1 bg-[#0f141c] border-b border-[#18202c] flex items-center justify-between font-mono text-[10px] tabular-nums">
        <button
          type="button"
          onClick={() => onSelect?.(symbol)}
          className="flex items-center gap-2 hover:text-amber-300"
        >
          <span
            className={`inline-block h-1.5 w-1.5 rounded-full ${
              wsState === "live" && liveTick
                ? "bg-emerald-400 animate-pulse"
                : wsState === "connecting"
                  ? "bg-amber-400"
                  : "bg-[#55647a]"
            }`}
          />
          <span className="font-bold text-amber-400">{symbol}-PERP</span>
          <span className="text-cyan-300 font-semibold">
            {lastClose !== undefined
              ? "$" + lastClose.toLocaleString(undefined, { maximumFractionDigits: lastClose >= 1000 ? 2 : 4 })
              : "…"}
          </span>
        </button>
        <div className="flex items-center gap-2 text-[#8b9bb4]">
          <span className="uppercase text-amber-300/90">
            {(ind?.regime || "—").replace("_", " ")}
          </span>
          <span>{interval.toUpperCase()}</span>
        </div>
      </div>
      <div className="relative p-1 overflow-hidden">
        <div ref={containerRef} className="w-full h-[192px]" />
        {error && (
          <div className="absolute inset-0 flex items-center justify-center bg-[#070a0f]/85 font-mono text-[10px] text-red-400 px-2 text-center">
            {error}
          </div>
        )}
      </div>
    </div>
  );
}
