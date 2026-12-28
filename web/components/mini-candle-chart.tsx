"use client";

import { CandleChart } from "./terminal/candle-chart";
import { useLiveCandles, type ChartInterval } from "@/lib/use-live-candles";

interface MiniCandleChartProps {
  symbol: string;
  interval: ChartInterval;
  active?: boolean;
  onSelect?: (symbol: string) => void;
}

export function MiniCandleChart({ symbol, interval, active, onSelect }: MiniCandleChartProps) {
  const stream = useLiveCandles(symbol, interval, 80);
  const { data, liveTick, wsState, error } = stream;
  const ind = data?.indicators;
  const lastClose = liveTick?.close ?? ind?.last_close;

  return (
    <div
      className={`min-w-0 border bg-[#070a0f] flex flex-col transition-colors ${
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
              ? "$" +
                lastClose.toLocaleString(undefined, { maximumFractionDigits: lastClose >= 1000 ? 2 : 4 })
              : "…"}
          </span>
        </button>
        <div className="flex items-center gap-2 text-[#8b9bb4]">
          <span className="uppercase text-amber-300/90">{(ind?.regime || "—").replace("_", " ")}</span>
          <span>{interval.toUpperCase()}</span>
        </div>
      </div>
      <div className="relative p-1 overflow-hidden">
        <CandleChart stream={stream} compact />
        {error && <div className="font-mono text-[10px] text-red-400 px-2 text-center">{error}</div>}
      </div>
    </div>
  );
}
