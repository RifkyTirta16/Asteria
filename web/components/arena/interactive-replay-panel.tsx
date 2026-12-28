"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ColorType,
  CrosshairMode,
  createChart,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import {
  apiArenaReplayFrame,
  apiErrorDetail,
  apiErrorStatus,
  type ArenaProfile,
  type ReplayCandlePoint,
  type ReplayChartMarker,
  type ReplayParticipantSnapshot,
  type ReplaySnapshotResponse,
} from "@/lib/api";
import { fmtUsd } from "@/lib/formatters";
import { formatUtcTimestamp } from "@/lib/mission-control";
import { StatusBadge } from "@/components/mission-control/status-badge";
import { Button } from "@/components/ui/button";

interface InteractiveReplayPanelProps {
  runId: string;
  symbols: string[];
  totalBarsHint: number;
  hasReplayDataset: boolean;
  sessionGeneration: number;
  onUnauthorized: () => void;
  onFocusLauncher: () => void;
}

interface ScopedFrameRecord {
  runId: string;
  sessionGeneration: number;
  data: ReplaySnapshotResponse;
}

interface ScopedErrorRecord {
  runId: string;
  sessionGeneration: number;
  statusCode?: number;
  title: string;
  detail: string;
  offerNewRun?: boolean;
}

const SPEED_OPTIONS: readonly { label: string; ms: number }[] = [
  { label: "0.5×", ms: 2000 },
  { label: "1×", ms: 1000 },
  { label: "2×", ms: 500 },
  { label: "4×", ms: 250 },
  { label: "8×", ms: 125 },
];

const PROFILE_COLORS: Record<ArenaProfile, string> = {
  baseline_legacy: "#f59e0b",
  regime_filtered: "#10b981",
  range_mean_reversion: "#22d3ee",
  structural_trend_v2: "#a78bfa",
};

function fmtSignedPct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const normalized = Object.is(v, -0) || Math.abs(v) < 1e-9 ? 0 : v;
  return `${normalized >= 0 ? "+" : ""}${normalized.toFixed(2)}%`;
}

function fmtSignedUsd(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const normalized = Object.is(v, -0) || Math.abs(v) < 1e-9 ? 0 : v;
  const prefix = normalized > 0 ? "+" : normalized < 0 ? "-" : "";
  return `${prefix}${fmtUsd(Math.abs(normalized), 2)}`;
}

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}

function ReplayCandleChart({
  candles,
  markers,
  symbol,
}: {
  candles: ReplayCandlePoint[];
  markers: ReplayChartMarker[];
  symbol: string;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<ReturnType<typeof createChart> | null>(null);
  const seriesRef = useRef<ReturnType<ReturnType<typeof createChart>["addCandlestickSeries"]> | null>(null);
  const precisionAppliedRef = useRef<string | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#070a0f" },
        textColor: "#8b9bb4",
        fontFamily: "var(--font-mono), ui-monospace, monospace",
        fontSize: 10,
      },
      grid: {
        vertLines: { color: "#131924" },
        horzLines: { color: "#131924" },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: "#22d3ee", width: 1, style: 2, labelBackgroundColor: "#1a2230" },
        horzLine: { color: "#22d3ee", width: 1, style: 2, labelBackgroundColor: "#1a2230" },
      },
      rightPriceScale: {
        borderColor: "#1e2633",
        scaleMargins: { top: 0.1, bottom: 0.12 },
      },
      timeScale: { borderColor: "#1e2633", timeVisible: true, secondsVisible: false, fixLeftEdge: true },
      autoSize: true,
    });
    const series = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });
    chartRef.current = chart;
    seriesRef.current = series;
    precisionAppliedRef.current = null;
    return () => {
      seriesRef.current = null;
      chartRef.current = null;
      chart.remove();
    };
  }, [symbol]);

  useEffect(() => {
    const series = seriesRef.current;
    const chart = chartRef.current;
    if (!series || !chart || candles.length === 0) return;

    if (precisionAppliedRef.current !== symbol) {
      const lastClose = candles[candles.length - 1].close;
      const precision = lastClose >= 1000 ? 2 : lastClose >= 1 ? 4 : 6;
      series.applyOptions({
        priceFormat: { type: "price", precision, minMove: 10 ** -precision },
      });
      precisionAppliedRef.current = symbol;
    }

    series.setData(
      candles.map((c) => ({
        time: c.time as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );

    const chartMarkers: SeriesMarker<Time>[] = [...markers]
      .sort((a, b) => a.time - b.time)
      .map((m) => {
        if (m.kind === "entry") {
          const isLong = m.side.toUpperCase() === "LONG";
          return {
            time: m.time as UTCTimestamp,
            position: isLong ? "belowBar" : "aboveBar",
            color: isLong ? "#10b981" : "#ef4444",
            shape: isLong ? "arrowUp" : "arrowDown",
            text: m.label,
          };
        }
        return {
          time: m.time as UTCTimestamp,
          position: "aboveBar",
          color: "#f59e0b",
          shape: "circle",
          text: m.label,
        };
      });

    series.setMarkers(chartMarkers);
    chart.timeScale().fitContent();
  }, [candles, markers, symbol]);

  return (
    <div
      ref={containerRef}
      data-testid="replay-candlestick-chart"
      aria-label={`Grafik candle replay ${symbol} hingga bar saat ini`}
      className="w-full h-[260px] bg-[#070a0f] border border-[#18202c]"
    />
  );
}

function ReplayEquityProgressChart({
  participants,
  totalBars,
  initialBalance,
  splitIndex,
}: {
  participants: ReplayParticipantSnapshot[];
  totalBars: number;
  initialBalance: number;
  splitIndex: number | null;
}) {
  const width = 920;
  const height = 180;
  const padL = 64;
  const padR = 16;
  const padT = 14;
  const padB = 22;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  let minEq = initialBalance;
  let maxEq = initialBalance;
  for (const p of participants) {
    for (const pt of p.equity_curve) {
      if (pt.equity_usd < minEq) minEq = pt.equity_usd;
      if (pt.equity_usd > maxEq) maxEq = pt.equity_usd;
    }
  }
  const pad = Math.max(25, (maxEq - minEq) * 0.12);
  const yMin = minEq - pad;
  const yMax = maxEq + pad;
  const ySpan = Math.max(1e-6, yMax - yMin);

  const maxXIdx = Math.max(1, totalBars - 1);
  const xFor = (idx: number) => padL + (idx / maxXIdx) * innerW;
  const yFor = (val: number) => padT + innerH - ((val - yMin) / ySpan) * innerH;

  return (
    <div className="space-y-1.5" data-testid="replay-equity-progress-chart">
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-[#8b9bb4]">
        <div className="flex flex-wrap items-center gap-3">
          {participants.map((p) => (
            <span key={p.profile} className="inline-flex items-center gap-1.5">
              <span
                className="inline-block w-2.5 h-2.5"
                style={{ backgroundColor: PROFILE_COLORS[p.profile] ?? "#94a3b8" }}
              />
              <span className="text-[#e6edf3]">{p.profile}</span>
            </span>
          ))}
        </div>
        <span>Progres anti-lookahead (bar masa depan tidak digambar)</span>
      </div>

      <div className="w-full overflow-x-auto bg-[#070a0f] border border-[#18202c] p-2">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="w-full min-w-[460px] h-44 block"
          role="img"
          aria-label="Kurva ekuitas replay progresif tanpa data masa depan"
        >
          {[0, 0.5, 1].map((frac) => {
            const val = yMin + frac * ySpan;
            const y = yFor(val);
            return (
              <g key={frac}>
                <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="#16202e" strokeWidth={1} />
                <text
                  x={padL - 6}
                  y={y + 3}
                  textAnchor="end"
                  fill="#7c8da6"
                  fontSize="10"
                  fontFamily="monospace"
                >
                  {fmtUsd(val, 0)}
                </text>
              </g>
            );
          })}

          {splitIndex !== null && splitIndex > 0 && splitIndex < totalBars && (
            <g>
              <line
                x1={xFor(splitIndex)}
                y1={padT}
                x2={xFor(splitIndex)}
                y2={height - padB}
                stroke="#f59e0b"
                strokeWidth={1}
                strokeDasharray="4 4"
                opacity={0.7}
              />
              <text x={xFor(splitIndex) + 4} y={padT + 9} fill="#fbbf24" fontSize="9" fontFamily="monospace">
                OOS
              </text>
            </g>
          )}

          {participants.map((p) => {
            if (p.equity_curve.length === 0) return null;
            const pathD = p.equity_curve
              .map(
                (pt, idx) =>
                  `${idx === 0 ? "M" : "L"}${xFor(idx).toFixed(1)},${yFor(pt.equity_usd).toFixed(1)}`,
              )
              .join(" ");
            const lastIdx = p.equity_curve.length - 1;
            const lastPt = p.equity_curve[lastIdx];
            return (
              <g key={p.profile}>
                {p.equity_curve.length >= 2 && (
                  <path
                    d={pathD}
                    fill="none"
                    stroke={PROFILE_COLORS[p.profile] ?? "#94a3b8"}
                    strokeWidth={2}
                  />
                )}
                <circle
                  cx={xFor(lastIdx)}
                  cy={yFor(lastPt.equity_usd)}
                  r={3.5}
                  fill={PROFILE_COLORS[p.profile] ?? "#94a3b8"}
                />
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

export function InteractiveReplayPanel({
  runId,
  symbols,
  totalBarsHint,
  hasReplayDataset,
  sessionGeneration,
  onUnauthorized,
  onFocusLauncher,
}: InteractiveReplayPanelProps) {
  const [frameRecord, setFrameRecord] = useState<ScopedFrameRecord | null>(null);
  const [errorRecord, setErrorRecord] = useState<ScopedErrorRecord | null>(null);
  const [loadingKey, setLoadingKey] = useState<string | null>(null);
  const [playingKey, setPlayingKey] = useState<string | null>(null);
  const [speedMs, setSpeedMs] = useState<number>(1000);
  const [overlayState, setOverlayState] = useState<{ runId: string; profile: string | null }>({
    runId,
    profile: null,
  });
  const [symbolState, setSymbolState] = useState<{ runId: string; symbol: string }>({
    runId,
    symbol: symbols[0] || "BTC",
  });

  const currentTargetKey = `${sessionGeneration}:${runId}`;
  const requestSeqRef = useRef(0);
  const inFlightControllerRef = useRef<AbortController | null>(null);
  const activeTargetRef = useRef<{ runId: string; sessionGeneration: number }>({
    runId,
    sessionGeneration,
  });
  const playTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearPlayTimer = useCallback(() => {
    if (playTimerRef.current !== null) {
      clearTimeout(playTimerRef.current);
      playTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    activeTargetRef.current = { runId, sessionGeneration };
    clearPlayTimer();
    if (inFlightControllerRef.current) {
      inFlightControllerRef.current.abort();
      inFlightControllerRef.current = null;
    }
  }, [runId, sessionGeneration, clearPlayTimer]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden) {
        clearPlayTimer();
        setPlayingKey(null);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      clearPlayTimer();
      if (inFlightControllerRef.current) {
        inFlightControllerRef.current.abort();
        inFlightControllerRef.current = null;
      }
    };
  }, [clearPlayTimer]);

  const frame =
    frameRecord !== null && frameRecord.runId === runId && frameRecord.sessionGeneration === sessionGeneration
      ? frameRecord.data
      : null;
  const error =
    errorRecord !== null && errorRecord.runId === runId && errorRecord.sessionGeneration === sessionGeneration
      ? errorRecord
      : null;
  const loading = loadingKey === currentTargetKey;
  const isPlaying = playingKey === currentTargetKey;
  const activeSymbol = symbolState.runId === runId ? symbolState.symbol : symbols[0] || "BTC";

  const fetchFrame = useCallback(
    async (cursor: number, overrideSymbol?: string) => {
      if (typeof navigator !== "undefined" && !navigator.onLine) {
        clearPlayTimer();
        setPlayingKey(null);
        setErrorRecord({
          runId,
          sessionGeneration,
          title: "PERANGKAT OFFLINE",
          detail: "Koneksi terputus. Frame replay tidak dapat dimuat saat perangkat offline.",
        });
        return;
      }

      if (inFlightControllerRef.current) {
        inFlightControllerRef.current.abort();
      }
      const controller = new AbortController();
      inFlightControllerRef.current = controller;
      const seq = ++requestSeqRef.current;
      const targetRunId = runId;
      const targetSessionGen = sessionGeneration;
      const targetKey = `${targetSessionGen}:${targetRunId}`;
      const sym = overrideSymbol ?? activeSymbol;

      setLoadingKey(targetKey);
      setErrorRecord(null);

      try {
        const res = await apiArenaReplayFrame(
          targetRunId,
          { cursor: Math.max(0, Math.floor(cursor)), symbol: sym },
          { signal: controller.signal },
        );
        if (
          seq !== requestSeqRef.current ||
          activeTargetRef.current.runId !== targetRunId ||
          activeTargetRef.current.sessionGeneration !== targetSessionGen
        ) {
          return;
        }
        setFrameRecord({
          runId: targetRunId,
          sessionGeneration: targetSessionGen,
          data: res,
        });
        if (res.is_final_bar) {
          clearPlayTimer();
          setPlayingKey((prev) => (prev === targetKey ? null : prev));
        }
      } catch (err) {
        if (isAbortError(err)) return;
        if (
          seq !== requestSeqRef.current ||
          activeTargetRef.current.runId !== targetRunId ||
          activeTargetRef.current.sessionGeneration !== targetSessionGen
        ) {
          return;
        }
        clearPlayTimer();
        setPlayingKey((prev) => (prev === targetKey ? null : prev));
        const code = apiErrorStatus(err);
        if (code === 401) {
          setFrameRecord(null);
          setErrorRecord(null);
          onUnauthorized();
          return;
        }
        const detail = apiErrorDetail(err);
        if (code === 409) {
          setErrorRecord({
            runId: targetRunId,
            sessionGeneration: targetSessionGen,
            statusCode: 409,
            title: "HTTP 409 · DATASET BEKU TIDAK TERSEDIA / TIDAK KONSISTEN",
            detail:
              detail ||
              "Run ini tidak memiliki dataset beku yang konsisten untuk replay interaktif. Buat run baru yang lengkap.",
            offerNewRun: true,
          });
        } else if (code === 404) {
          setErrorRecord({
            runId: targetRunId,
            sessionGeneration: targetSessionGen,
            statusCode: 404,
            title: "HTTP 404 · RUN TIDAK DITEMUKAN",
            detail: detail || "Run Arena tidak ditemukan pada akun aktif.",
          });
        } else if (code === 400) {
          setErrorRecord({
            runId: targetRunId,
            sessionGeneration: targetSessionGen,
            statusCode: 400,
            title: "HTTP 400 · POSISI / SIMBOL REPLAY TIDAK VALID",
            detail: detail || "Indeks candle atau simbol replay di luar rentang run terpilih.",
          });
        } else {
          setErrorRecord({
            runId: targetRunId,
            sessionGeneration: targetSessionGen,
            statusCode: code,
            title: code ? `HTTP ${code} · GAGAL MEMUAT FRAME` : "GANGGUAN JARINGAN",
            detail:
              detail || "Tidak dapat menghubungi endpoint replay interaktif M7. Periksa koneksi lalu ulangi.",
          });
        }
      } finally {
        if (inFlightControllerRef.current === controller) {
          inFlightControllerRef.current = null;
        }
        setLoadingKey((prev) => (prev === targetKey ? null : prev));
      }
    },
    [runId, sessionGeneration, activeSymbol, clearPlayTimer, onUnauthorized],
  );

  // Non-overlapping auto-playback loop: schedules next step strictly AFTER current frame finishes loading.
  useEffect(() => {
    clearPlayTimer();
    if (!isPlaying || !frame || loading || frame.is_final_bar) return;
    const nextCursor = frame.cursor + 1;
    playTimerRef.current = setTimeout(() => {
      void fetchFrame(nextCursor);
    }, speedMs);
    return clearPlayTimer;
  }, [isPlaying, frame, loading, speedMs, fetchFrame, clearPlayTimer]);

  const stopPlayback = () => {
    clearPlayTimer();
    setPlayingKey(null);
  };

  const handleSeek = (targetCursor: number) => {
    stopPlayback();
    void fetchFrame(targetCursor);
  };

  const handleTogglePlay = () => {
    if (!frame) return;
    if (isPlaying) {
      stopPlayback();
      return;
    }
    if (frame.is_final_bar) {
      setPlayingKey(currentTargetKey);
      void fetchFrame(0);
      return;
    }
    setPlayingKey(currentTargetKey);
  };

  const handleToolbarKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const tag = (e.target as HTMLElement | null)?.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA" || !frame) return;
    if (e.key === " ") {
      e.preventDefault();
      handleTogglePlay();
    } else if (e.key === "ArrowLeft" && frame.cursor > 0) {
      e.preventDefault();
      handleSeek(frame.cursor - 1);
    } else if (e.key === "ArrowRight" && frame.cursor < frame.total_bars - 1) {
      e.preventDefault();
      handleSeek(frame.cursor + 1);
    }
  };

  const activeOverlayProfile =
    frame && overlayState.runId === runId && overlayState.profile
      ? overlayState.profile
      : (frame?.participants[0]?.profile ?? "");
  const overlayParticipant =
    frame?.participants.find((p) => p.profile === activeOverlayProfile) ?? frame?.participants[0] ?? null;

  return (
    <section
      aria-labelledby="interactive-replay-heading"
      data-testid="panel-interactive-replay"
      className="terminal-panel border-amber-500/40"
    >
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2
            id="interactive-replay-heading"
            className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
          >
            REPLAY INTERAKTIF PER CANDLE (M7)
          </h2>
          <StatusBadge tone="paper" label="PAPER ONLY · ANTI-LOOKAHEAD" />
          <StatusBadge tone="neutral" label="TANPA PROMOSI" />
        </div>
        {!frame && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => void fetchFrame(0)}
            disabled={loading}
            data-testid="btn-open-interactive-replay"
          >
            {loading ? "MEMUAT FRAME AWAL…" : "BUKA REPLAY INTERAKTIF"}
          </Button>
        )}
      </div>

      <div className="p-3 space-y-3">
        {!frame && !error && (
          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] font-sans text-xs text-[#9fb0c7] leading-relaxed space-y-1">
            <p>
              Telusuri eksekusi run <strong className="font-mono text-amber-300">{runId}</strong> satu candle
              demi satu candle ({totalBarsHint > 0 ? `${totalBarsHint} bar evaluasi` : "run tersimpan"}).
              Server hanya mengirim candle, kurva ekuitas, keputusan, dan posisi terbuka hingga posisi kursor
              — <strong className="text-[#e6edf3]">tanpa data masa depan</strong>.
            </p>
            <p className="text-[11px] text-[#8b9bb4]">
              Mengubah kecepatan atau melangkah maju/mundur tidak pernah mengubah hasil simulasi beku maupun
              portofolio akun Anda.
            </p>
          </div>
        )}

        {!hasReplayDataset && !frame && !error && (
          <div
            role="status"
            data-testid="replay-missing-dataset-warning"
            className="p-2.5 bg-amber-950/25 border border-amber-500/45 flex flex-wrap items-center justify-between gap-2"
          >
            <p className="font-sans text-xs text-amber-200">
              Run terpilih tidak menyimpan dataset beku — server akan menolak replay interaktif dengan HTTP
              409.
            </p>
            <Button variant="outline" size="sm" onClick={onFocusLauncher}>
              BUAT RUN BARU
            </Button>
          </div>
        )}

        {error && (
          <div
            role="alert"
            data-testid="replay-error-banner"
            className="p-3 bg-red-950/30 border border-red-500/45 space-y-2"
          >
            <div className="font-mono text-[11px] font-bold uppercase text-red-300">{error.title}</div>
            <p className="font-sans text-xs text-[#e6edf3]">{error.detail}</p>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => void fetchFrame(frame?.cursor ?? 0)}
                disabled={loading}
              >
                COBA LAGI
              </Button>
              {error.offerNewRun && (
                <Button variant="default" size="sm" onClick={onFocusLauncher}>
                  BUAT RUN BARU
                </Button>
              )}
            </div>
          </div>
        )}

        {frame && (
          <div className="space-y-3" data-testid="replay-active-cockpit">
            {/* Transport controls & scrubber */}
            <div
              data-testid="replay-controls"
              onKeyDown={handleToolbarKeyDown}
              className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleSeek(0)}
                    disabled={frame.cursor === 0}
                    aria-label="Lompat ke candle awal"
                    data-testid="btn-replay-start"
                  >
                    |&lt;
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleSeek(frame.cursor - 1)}
                    disabled={frame.cursor === 0}
                    aria-label="Mundur 1 candle"
                    data-testid="btn-replay-prev"
                  >
                    ← -1
                  </Button>
                  <Button
                    variant="default"
                    size="sm"
                    onClick={handleTogglePlay}
                    aria-label={isPlaying ? "Jeda replay" : "Putar replay"}
                    data-testid="btn-replay-play-pause"
                  >
                    {isPlaying ? "JEDA" : frame.is_final_bar ? "ULANGI" : "PUTAR"}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleSeek(frame.cursor + 1)}
                    disabled={frame.is_final_bar}
                    aria-label="Maju 1 candle"
                    data-testid="btn-replay-next"
                  >
                    +1 →
                  </Button>
                  {frame.split_index !== null && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => handleSeek(frame.split_index as number)}
                      aria-label="Lompat ke batas Out-of-Sample"
                      data-testid="btn-replay-oos"
                    >
                      OOS
                    </Button>
                  )}
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handleSeek(frame.total_bars - 1)}
                    disabled={frame.is_final_bar}
                    aria-label="Lompat ke candle akhir"
                    data-testid="btn-replay-end"
                  >
                    &gt;|
                  </Button>
                </div>

                <div className="flex flex-wrap items-center gap-2 font-mono text-[10px]">
                  <label className="inline-flex items-center gap-1.5 text-[#8b9bb4]">
                    <span>KECEPATAN</span>
                    <select
                      aria-label="Kecepatan replay"
                      data-testid="select-replay-speed"
                      value={speedMs}
                      onChange={(e) => setSpeedMs(Number(e.target.value))}
                      className="bg-[#0a0f17] border border-[#1d2736] px-1.5 py-1 text-[#e6edf3] text-[10px]"
                    >
                      {SPEED_OPTIONS.map((opt) => (
                        <option key={opt.ms} value={opt.ms}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </label>

                  <label className="inline-flex items-center gap-1.5 text-[#8b9bb4]">
                    <span>MARKER</span>
                    <select
                      aria-label="Profil marker grafik replay"
                      value={activeOverlayProfile}
                      onChange={(e) => setOverlayState({ runId, profile: e.target.value })}
                      className="bg-[#0a0f17] border border-[#1d2736] px-1.5 py-1 text-[#e6edf3] text-[10px]"
                    >
                      {frame.participants.map((p) => (
                        <option key={p.profile} value={p.profile}>
                          {p.profile}
                        </option>
                      ))}
                    </select>
                  </label>

                  {frame.symbols.length > 1 && (
                    <label className="inline-flex items-center gap-1.5 text-[#8b9bb4]">
                      <span>SIMBOL</span>
                      <select
                        aria-label="Simbol grafik replay"
                        value={frame.active_symbol}
                        onChange={(e) => {
                          const nextSym = e.target.value;
                          stopPlayback();
                          setSymbolState({ runId, symbol: nextSym });
                          void fetchFrame(frame.cursor, nextSym);
                        }}
                        className="bg-[#0a0f17] border border-[#1d2736] px-1.5 py-1 text-[#e6edf3] text-[10px]"
                      >
                        {frame.symbols.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                      </select>
                    </label>
                  )}
                </div>
              </div>

              <div className="space-y-1 font-mono text-[10px] tabular-nums">
                <input
                  type="range"
                  aria-label="Scrubber posisi candle replay"
                  data-testid="replay-scrubber"
                  min={0}
                  max={Math.max(0, frame.total_bars - 1)}
                  value={frame.cursor}
                  onChange={(e) => handleSeek(Number(e.target.value))}
                  className="w-full accent-amber-400 cursor-pointer"
                />
                <div className="flex flex-wrap items-center justify-between gap-2 text-[#9fb0c7]">
                  <span data-testid="replay-position-label">
                    Bar <strong className="text-[#e6edf3]">{frame.cursor + 1}</strong> / {frame.total_bars} ·{" "}
                    <strong className="text-amber-300">{formatUtcTimestamp(frame.bar_close_utc)}</strong>
                  </span>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {loading && <StatusBadge tone="loading" label="MEMUAT BAR" />}
                    <StatusBadge
                      tone={frame.in_sample ? "neutral" : "paper"}
                      label={frame.in_sample ? "IN-SAMPLE" : "OUT-OF-SAMPLE"}
                    />
                    <span className="text-[#7c8da6]" title="Shortcut keyboard pada panel kontrol">
                      Space/←/→
                    </span>
                  </div>
                </div>
              </div>
            </div>

            {/* Final-bar invariance verification banner (ONLY at final bar) */}
            {frame.is_final_bar && (
              <div
                role="status"
                data-testid="replay-final-verification"
                className={`p-2.5 border font-mono text-[10px] ${
                  frame.final_matches_frozen_run
                    ? "bg-emerald-950/25 border-emerald-500/45 text-emerald-200"
                    : "bg-red-950/30 border-red-500/45 text-red-200"
                }`}
              >
                <strong>
                  {frame.final_matches_frozen_run
                    ? "VERIFIED BIT-FOR-BIT IDENTIK DENGAN MANIFEST BEKU"
                    : "PERINGATAN: METRIK AKHIR BERBEDA DARI MANIFEST BEKU"}
                </strong>{" "}
                · State Hash: {frame.replay_state_hash.slice(0, 16)}
              </div>
            )}

            {/* Point-in-time candlestick chart (strictly <= cursor) */}
            <ReplayCandleChart
              candles={frame.candles}
              markers={overlayParticipant?.markers ?? []}
              symbol={frame.active_symbol}
            />

            {/* Progressive equity curve (strictly 0..cursor) */}
            <ReplayEquityProgressChart
              participants={frame.participants}
              totalBars={frame.total_bars}
              initialBalance={frame.initial_balance_usd}
              splitIndex={frame.split_index}
            />

            {/* Per-participant running state cards */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              {frame.participants.map((p) => (
                <div
                  key={p.profile}
                  data-testid={`replay-participant-${p.profile}`}
                  className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2.5 font-mono text-[10px] tabular-nums"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 pb-1.5 border-b border-[#141c28]">
                    <div className="flex items-center gap-2">
                      <span
                        className="inline-block w-2 h-2"
                        style={{ backgroundColor: PROFILE_COLORS[p.profile] ?? "#94a3b8" }}
                      />
                      <span className="text-[11px] font-bold text-[#e6edf3]">{p.profile}</span>
                      {p.is_baseline && <span className="text-[9px] text-amber-300">[ACUAN]</span>}
                    </div>
                    <div className="flex items-center gap-1.5">
                      <StatusBadge tone="neutral" label={p.current_regime_1h.toUpperCase()} />
                      <StatusBadge
                        tone={p.open_exposure ? "paper" : "neutral"}
                        label={p.open_exposure ? "POSISI TERBUKA" : "FLAT"}
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                    <div className="p-1.5 bg-[#0a0f17] border border-[#141c28]">
                      <div className="text-[9px] text-[#7c8da6]">EKUITAS SAAT INI</div>
                      <div className="text-xs font-bold text-[#e6edf3]">
                        {fmtUsd(p.running_metrics.current_equity_usd, 2)}
                      </div>
                    </div>
                    <div className="p-1.5 bg-[#0a0f17] border border-[#141c28]">
                      <div className="text-[9px] text-[#7c8da6]">RETURN NETO</div>
                      <div
                        className={`text-xs font-bold ${
                          p.running_metrics.running_net_return_pct >= 0 ? "text-emerald-400" : "text-red-400"
                        }`}
                      >
                        {fmtSignedPct(p.running_metrics.running_net_return_pct)}
                      </div>
                    </div>
                    <div className="p-1.5 bg-[#0a0f17] border border-[#141c28]">
                      <div className="text-[9px] text-[#7c8da6]">MAX DRAWDOWN</div>
                      <div className="text-xs font-bold text-amber-300">
                        {p.running_metrics.running_max_drawdown_pct.toFixed(2)}%
                      </div>
                    </div>
                    <div className="p-1.5 bg-[#0a0f17] border border-[#141c28]">
                      <div className="text-[9px] text-[#7c8da6]">TRANSAKSI DITUTUP</div>
                      <div className="text-[#e6edf3]">
                        {p.running_metrics.closed_trades_count} ({p.running_metrics.wins}W/
                        {p.running_metrics.losses}L)
                      </div>
                    </div>
                    <div className="p-1.5 bg-[#0a0f17] border border-[#141c28]">
                      <div className="text-[9px] text-[#7c8da6]">BIAYA KUMULATIF</div>
                      <div className="text-[#cbd5e1]">{fmtUsd(p.running_metrics.cumulative_fees_usd, 2)}</div>
                    </div>
                    <div className="p-1.5 bg-[#0a0f17] border border-[#141c28]">
                      <div className="text-[9px] text-[#7c8da6]">FUNDING KUMULATIF</div>
                      <div
                        className={
                          p.running_metrics.cumulative_funding_usd > 0
                            ? "text-emerald-400"
                            : p.running_metrics.cumulative_funding_usd < 0
                              ? "text-red-400"
                              : "text-[#8b9bb4]"
                        }
                      >
                        {fmtSignedUsd(p.running_metrics.cumulative_funding_usd)}
                      </div>
                    </div>
                  </div>

                  {/* Open Positions (strictly zero-lookahead — no future exit info) */}
                  <div className="space-y-1">
                    <div className="text-[9px] uppercase text-[#7c8da6]">
                      POSISI TERBUKA ({p.open_positions.length})
                    </div>
                    {p.open_positions.length === 0 ? (
                      <div className="text-[#697991]">Tidak ada posisi terbuka pada bar ini.</div>
                    ) : (
                      p.open_positions.map((pos) => (
                        <div
                          key={pos.order_key}
                          data-testid={`replay-open-pos-${pos.order_key}`}
                          className="p-1.5 bg-[#0a0f17] border border-cyan-500/35 flex flex-wrap items-center justify-between gap-2"
                        >
                          <div className="flex flex-wrap items-center gap-1.5">
                            <strong className="text-amber-300">{pos.symbol}</strong>
                            <StatusBadge
                              tone={pos.side.toUpperCase() === "LONG" ? "healthy" : "error"}
                              label={pos.side.toUpperCase()}
                            />
                            <span className="text-[#9fb0c7]">
                              Entry {fmtUsd(pos.entry_price, 2)} → Mark {fmtUsd(pos.mark_price, 2)}
                            </span>
                          </div>
                          <span
                            className={`font-bold ${
                              pos.unrealized_return_pct >= 0 ? "text-emerald-400" : "text-red-400"
                            }`}
                          >
                            {fmtSignedPct(pos.unrealized_return_pct)}
                          </span>
                        </div>
                      ))
                    )}
                  </div>

                  {/* Current bar decisions */}
                  <div className="space-y-1">
                    <div className="text-[9px] uppercase text-[#7c8da6]">
                      KEPUTUSAN PADA BAR INI ({p.current_bar_decisions.length})
                    </div>
                    {p.current_bar_decisions.length === 0 ? (
                      <div className="text-[#697991]">Tidak ada evaluasi keputusan pada bar ini.</div>
                    ) : (
                      p.current_bar_decisions.map((d) => (
                        <div
                          key={d.decision_key}
                          className="p-1.5 bg-[#0a0f17] border border-[#1a2433] space-y-0.5"
                        >
                          <div className="flex flex-wrap items-center gap-1.5">
                            <StatusBadge
                              tone={d.opened_order_key ? "healthy" : "neutral"}
                              label={d.proposal_side}
                            />
                            <span className="text-amber-300">{d.symbol}</span>
                            <span className="text-[#7c8da6]">{d.regime_1h.toUpperCase()}</span>
                          </div>
                          <div className="font-sans text-[11px] text-[#cbd5e1] leading-snug">{d.reason}</div>
                        </div>
                      ))
                    )}
                  </div>

                  {/* Closed trades up to cursor */}
                  <div className="space-y-1">
                    <div className="text-[9px] uppercase text-[#7c8da6]">
                      TRANSAKSI DITUTUP HINGGA BAR INI ({p.closed_trades.length})
                    </div>
                    {p.closed_trades.length === 0 ? (
                      <div className="text-[#697991]">Belum ada transaksi yang ditutup hingga bar ini.</div>
                    ) : (
                      <div className="space-y-1 max-h-28 overflow-y-auto pr-0.5">
                        {[...p.closed_trades]
                          .reverse()
                          .slice(0, 5)
                          .map((tr) => (
                            <div
                              key={tr.order_key}
                              className="p-1.5 bg-[#0a0f17] border border-[#141c28] flex flex-wrap items-center justify-between gap-2"
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-[#cbd5e1]">{tr.symbol}</span>
                                <span className="text-[#8b9bb4]">{tr.side}</span>
                                <span className="text-[#7c8da6]">{tr.close_reason}</span>
                              </div>
                              <span
                                className={`font-bold ${
                                  tr.net_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                                }`}
                              >
                                {fmtSignedUsd(tr.net_pnl_usd)}
                              </span>
                            </div>
                          ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
