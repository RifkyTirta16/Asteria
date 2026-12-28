import { CandleChart } from "./candle-chart";
import type { ChartInterval, useLiveCandles } from "@/lib/use-live-candles";
import type { OverviewMarketItem } from "@/lib/api";
import { fmtPrice } from "@/lib/formatters";
import { MiniCandleChart } from "@/components/mini-candle-chart";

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
  const ind = candleData?.indicators || dbMarket?.timeframes?.[interval];
  const displayEma20 = liveTick?.ema_20 ?? candleData?.candles.at(-1)?.ema_20 ?? ind?.ema_20;
  const displayEma50 = liveTick?.ema_50 ?? candleData?.candles.at(-1)?.ema_50 ?? ind?.ema_50;
  const quadSymbols: string[] = ["BTC", "ETH", "SOL"].includes(selectedSymbol)
    ? ["BTC", "ETH", "SOL", "HYPE"]
    : ["BTC", "ETH", "SOL", selectedSymbol];

  return (
    <section className="xl:col-span-8 min-w-0 terminal-panel flex flex-col">
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        {chartLayout === "single" ? (
          <>
            <div className="flex flex-wrap items-center gap-3">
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
          <CandleChart key={`${selectedSymbol}-${interval}`} stream={candles} />
          {candleLoading && !candleData && (
            <div className="absolute inset-0 flex items-center justify-center bg-[#070a0f]/80 font-mono text-xs text-amber-400">
              Memuat candle live Hyperliquid ({selectedSymbol} {interval})…
            </div>
          )}
          {candleError && (
            <div className="mt-2 p-2 border border-red-500/40 bg-red-950/30 font-mono text-xs text-red-300">
              {candleError}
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
