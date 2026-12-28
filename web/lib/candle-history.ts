import type { CandlePoint } from "./api";

// Same SMA seed as the API. A live update always starts from the preceding
// *closed* bar, never from a previous price for the same open candle.
function emaAt(bars: CandlePoint[], index: number, period: 20 | 50): number | null {
  if (index + 1 < period) return null;
  if (index + 1 === period) {
    return bars.slice(0, period).reduce((sum, bar) => sum + bar.close, 0) / period;
  }
  const previous = bars[index - 1][period === 20 ? "ema_20" : "ema_50"];
  if (previous === null) return null;
  const alpha = 2 / (period + 1);
  return alpha * bars[index].close + (1 - alpha) * previous;
}

function withEma(bars: CandlePoint[], index: number): CandlePoint {
  return { ...bars[index], ema_20: emaAt(bars, index, 20), ema_50: emaAt(bars, index, 50) };
}

// Re-seed across page boundaries. Overlapping snapshots are keyed by open
// time, with the last argument taking precedence.
export function mergeCandles(older: CandlePoint[], newer: CandlePoint[]): CandlePoint[] {
  const byTime = new Map<number, CandlePoint>();
  for (const bar of older) byTime.set(bar.time, bar);
  for (const bar of newer) byTime.set(bar.time, bar);
  const bars = [...byTime.values()].sort((a, b) => a.time - b.time);
  for (let i = 0; i < bars.length; i++) bars[i] = withEma(bars, i);
  return bars;
}

// Only the hook's private buffer is mutable. Rendered snapshots use a copy.
export function updateLastCandle(bars: CandlePoint[], bar: CandlePoint) {
  const last = bars.at(-1);
  if (last && bar.time < last.time) return;
  const i = last?.time === bar.time ? bars.length - 1 : bars.length;
  bars[i] = bar;
  bars[i] = withEma(bars, i);
  return bars[i];
}
