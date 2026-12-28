import { useEffect, useRef, useState } from "react";
import {
  ColorType,
  CrosshairMode,
  createChart,
  type LogicalRangeChangeEventHandler,
  type Time,
  type TimeRangeChangeEventHandler,
  type UTCTimestamp,
} from "lightweight-charts";
import type { CandlePoint } from "@/lib/api";
import type { useLiveCandles } from "@/lib/use-live-candles";

type Stream = ReturnType<typeof useLiveCandles>;

function price(bar: CandlePoint) {
  const { time, open, high, low, close } = bar;
  return { time: time as UTCTimestamp, open, high, low, close };
}

function volume(bar: CandlePoint) {
  return {
    time: bar.time as UTCTimestamp,
    value: bar.volume,
    color: bar.close >= bar.open ? "rgba(16, 185, 129, 0.32)" : "rgba(239, 68, 68, 0.32)",
  };
}

function ema(bar: CandlePoint, field: "ema_20" | "ema_50") {
  const value = bar[field];
  return value === null ? [] : [{ time: bar.time as UTCTimestamp, value }];
}

const dateFormat = new Intl.DateTimeFormat("id-ID", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZone: "UTC",
});

function mountChart(
  container: HTMLDivElement,
  compact: boolean,
  loadOlder: Stream["loadOlder"],
  setRange: (text: string) => void,
) {
  const chart = createChart(container, {
    layout: {
      background: { type: ColorType.Solid, color: "#070a0f" },
      textColor: "#8b9bb4",
      fontFamily: "var(--font-mono), ui-monospace, monospace",
      fontSize: compact ? 10 : 11,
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
      scaleMargins: { top: 0.08, bottom: compact ? 0.14 : 0.24 },
    },
    timeScale: { borderColor: "#1e2633", timeVisible: true, secondsVisible: false, fixLeftEdge: true },
    autoSize: true,
  });

  const candles = chart.addCandlestickSeries({
    upColor: "#10b981",
    downColor: "#ef4444",
    borderVisible: false,
    wickUpColor: "#10b981",
    wickDownColor: "#ef4444",
  });
  const line = { priceLineVisible: false, lastValueVisible: false };
  const ema20 = chart.addLineSeries({ ...line, color: "#f59e0b", lineWidth: compact ? 1 : 2 });
  const ema50 = compact ? null : chart.addLineSeries({ ...line, color: "#22d3ee", lineWidth: 2 });
  const volumes = compact
    ? null
    : chart.addHistogramSeries({
        priceFormat: { type: "volume" },
        priceScaleId: "volume",
      });
  volumes?.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });

  const scale = chart.timeScale();
  let oldest: number | undefined;
  let newest = 0;
  let count = 0;
  let replacing = false;
  let pendingFrames = 0;
  const rafIds = new Set<number>();
  const deferSyncRelease = () => {
    pendingFrames++;
    const id = requestAnimationFrame(() => {
      rafIds.delete(id);
      const id2 = requestAnimationFrame(() => {
        rafIds.delete(id2);
        pendingFrames = Math.max(0, pendingFrames - 1);
      });
      rafIds.add(id2);
    });
    rafIds.add(id);
  };
  const showLatest = () => {
    if (!count) return;
    const visible = Math.min(compact ? 48 : 88, Math.max(20, Math.floor(container.clientWidth / 7)));
    const prevReplacing = replacing;
    replacing = true;
    try {
      scale.setVisibleLogicalRange({ from: Math.max(0, count - visible), to: count + 2 });
    } finally {
      replacing = prevReplacing;
    }
    deferSyncRelease();
  };
  const onPan: LogicalRangeChangeEventHandler = (range) => {
    // Request the next page before the longest visible EMA runs out of history.
    if (!replacing && pendingFrames === 0 && count && range && range.from < (compact ? 24 : 55)) loadOlder();
  };
  const onTime: TimeRangeChangeEventHandler<Time> = (range) => {
    if (range && typeof range.from === "number" && typeof range.to === "number") {
      setRange(`${dateFormat.format(range.from * 1000)} – ${dateFormat.format(range.to * 1000)} UTC`);
    }
  };
  scale.subscribeVisibleLogicalRangeChange(onPan);
  if (!compact) scale.subscribeVisibleTimeRangeChange(onTime);

  return {
    showLatest,
    replace(bars: CandlePoint[]) {
      if (!bars.length) return;
      const range = scale.getVisibleLogicalRange();
      const viewingHistory = range && range.to < count - 1;
      const added = oldest === undefined ? 0 : bars.findIndex((bar) => bar.time === oldest);
      replacing = true;
      try {
        if (oldest === undefined) {
          const close = bars[bars.length - 1].close;
          const precision = close >= 1000 ? 2 : close >= 1 ? 4 : 6;
          const priceFormat = { type: "price" as const, precision, minMove: 10 ** -precision };
          candles.applyOptions({ priceFormat });
          ema20.applyOptions({ priceFormat });
          ema50?.applyOptions({ priceFormat });
        }
        candles.setData(bars.map(price));
        ema20.setData(bars.flatMap((bar) => ema(bar, "ema_20")));
        ema50?.setData(bars.flatMap((bar) => ema(bar, "ema_50")));
        volumes?.setData(bars.map(volume));
        count = bars.length;
        newest = bars[count - 1].time;
        if (oldest === undefined) {
          showLatest();
        } else if (range && (added > 0 || viewingHistory)) {
          // Anchor by candle time: the same pixels now have larger logical indices.
          scale.setVisibleLogicalRange({ from: range.from + added, to: range.to + added });
          deferSyncRelease();
        }
        oldest = bars[0].time;
      } finally {
        replacing = false;
      }
    },
    tick(bar: CandlePoint) {
      if (!count || bar.time < newest) return;
      // At the left edge the chart library clamps the offset before it
      // appends a new bar. Keep the old window when the user is looking back.
      const range = bar.time > newest ? scale.getVisibleLogicalRange() : null;
      const viewingHistory = range && range.to < count - 1;
      if (bar.time > newest) count++;
      newest = bar.time;
      const prevReplacing = replacing;
      replacing = true;
      try {
        candles.update(price(bar));
        volumes?.update(volume(bar));
        if (bar.ema_20 !== null) ema20.update({ time: bar.time as UTCTimestamp, value: bar.ema_20 });
        if (bar.ema_50 !== null) ema50?.update({ time: bar.time as UTCTimestamp, value: bar.ema_50 });
        if (viewingHistory) {
          scale.setVisibleLogicalRange(range);
          deferSyncRelease();
        }
      } finally {
        replacing = prevReplacing;
      }
    },
    dispose() {
      for (const id of rafIds) cancelAnimationFrame(id);
      rafIds.clear();
      scale.unsubscribeVisibleLogicalRangeChange(onPan);
      if (!compact) scale.unsubscribeVisibleTimeRangeChange(onTime);
      chart.remove();
    },
  };
}

export function CandleChart({ stream, compact = false }: { stream: Stream; compact?: boolean }) {
  const { data, liveTick, historyStatus, loadOlder } = stream;
  const container = useRef<HTMLDivElement>(null);
  const chart = useRef<ReturnType<typeof mountChart> | null>(null);
  const [range, setRange] = useState("");

  useEffect(() => {
    if (!container.current) return;
    chart.current = mountChart(container.current, compact, loadOlder, setRange);
    return () => {
      chart.current?.dispose();
      chart.current = null;
    };
  }, [compact, loadOlder]);
  useEffect(() => {
    if (data) chart.current?.replace(data.candles);
  }, [data]);
  useEffect(() => {
    if (liveTick) chart.current?.tick(liveTick);
  }, [liveTick]);

  const button =
    "px-2 py-1 border border-[#243042] text-cyan-300 hover:border-cyan-500 disabled:text-[#8b9bb4]";
  return (
    <>
      <div ref={container} className={compact ? "w-full h-[192px]" : "w-full h-[410px]"} />
      {data && (
        <div className="mt-1 flex flex-wrap items-center justify-between gap-1 font-mono text-[10px] tabular-nums text-[#8b9bb4]">
          <div className="flex items-center gap-2" role="status">
            {historyStatus === "end" ? (
              <span>Awal riwayat</span>
            ) : (
              <button
                className={button}
                type="button"
                title="Geser grafik ke kanan untuk melihat candle sebelumnya"
                disabled={historyStatus === "loading"}
                onClick={() => loadOlder(true)}
              >
                {historyStatus === "loading"
                  ? "Memuat…"
                  : historyStatus === "error"
                    ? "Gagal · Coba lagi"
                    : "← Muat riwayat"}
              </button>
            )}
            <span>{data.candles.length} candle</span>
          </div>
          {!compact && (
            <span className="order-last w-full sm:order-none sm:w-auto" aria-label="Rentang terlihat">
              {range}
            </span>
          )}
          <button className={button} type="button" onClick={() => chart.current?.showLatest()}>
            Terkini →
          </button>
        </div>
      )}
    </>
  );
}
