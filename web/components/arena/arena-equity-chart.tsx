"use client";

import { useState } from "react";
import type { ArenaParticipantResult, ArenaProfile } from "@/lib/api";
import { fmtUsd } from "@/lib/formatters";
import { formatUtcTimestamp } from "@/lib/mission-control";

const PROFILE_COLORS: Record<ArenaProfile, string> = {
  baseline_legacy: "#f59e0b",
  regime_filtered: "#10b981",
  range_mean_reversion: "#22d3ee",
  structural_trend_v2: "#a78bfa",
};

interface ArenaEquityChartProps {
  participants: ArenaParticipantResult[];
  splitUtc: string;
}

export function ArenaEquityChart({ participants, splitUtc }: ArenaEquityChartProps) {
  const pointCount = participants[0]?.equity_curve.length ?? 0;
  const [cursorIdxState, setCursorIdxState] = useState<number | null>(null);
  const activeIdx =
    pointCount > 0 ? Math.min(pointCount - 1, Math.max(0, cursorIdxState ?? pointCount - 1)) : 0;

  if (participants.length === 0 || pointCount < 2) {
    return (
      <div className="p-4 bg-[#070a0f] border border-[#18202c] font-mono text-xs text-[#7c8da6]">
        Kurva ekuitas tersinkronisasi belum memiliki titik cukup untuk digambar.
      </div>
    );
  }

  let minEq = Number.POSITIVE_INFINITY;
  let maxEq = Number.NEGATIVE_INFINITY;
  for (const p of participants) {
    for (const pt of p.equity_curve) {
      if (pt.equity_usd < minEq) minEq = pt.equity_usd;
      if (pt.equity_usd > maxEq) maxEq = pt.equity_usd;
    }
  }
  const pad = Math.max(25, (maxEq - minEq) * 0.08);
  const yMin = minEq - pad;
  const yMax = maxEq + pad;
  const ySpan = Math.max(1e-6, yMax - yMin);

  const width = 920;
  const height = 240;
  const padL = 66;
  const padR = 16;
  const padT = 16;
  const padB = 26;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const xFor = (idx: number) => padL + (idx / Math.max(1, pointCount - 1)) * innerW;
  const yFor = (val: number) => padT + innerH - ((val - yMin) / ySpan) * innerH;

  const baseCurve = participants[0].equity_curve;
  const splitIndex = baseCurve.findIndex((pt) => !pt.in_sample);
  const cursorPoint = baseCurve[activeIdx];

  return (
    <div className="space-y-2.5" data-testid="arena-equity-chart">
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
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
        <span className="text-[10px] text-[#8b9bb4]">
          Batas In-Sample / Out-of-Sample: {formatUtcTimestamp(splitUtc)}
        </span>
      </div>

      <div className="w-full overflow-x-auto bg-[#070a0f] border border-[#18202c] p-2">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="w-full min-w-[540px] h-56 block"
          role="img"
          aria-label="Grafik kurva ekuitas Strategy Arena tersinkronisasi"
        >
          {/* Horizontal grid lines */}
          {[0, 0.25, 0.5, 0.75, 1].map((frac) => {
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

          {/* In-Sample / Out-of-Sample split line */}
          {splitIndex > 0 && (
            <g>
              <line
                x1={xFor(splitIndex)}
                y1={padT}
                x2={xFor(splitIndex)}
                y2={height - padB}
                stroke="#f59e0b"
                strokeWidth={1}
                strokeDasharray="4 4"
                opacity={0.75}
              />
              <text x={xFor(splitIndex) + 4} y={padT + 10} fill="#fbbf24" fontSize="9" fontFamily="monospace">
                OOS →
              </text>
            </g>
          )}

          {/* Synchronized profile equity curves */}
          {participants.map((p) => {
            const d = p.equity_curve
              .map(
                (pt, idx) =>
                  `${idx === 0 ? "M" : "L"}${xFor(idx).toFixed(1)},${yFor(pt.equity_usd).toFixed(1)}`,
              )
              .join(" ");
            return (
              <path
                key={p.profile}
                d={d}
                fill="none"
                stroke={PROFILE_COLORS[p.profile] ?? "#94a3b8"}
                strokeWidth={2}
              />
            );
          })}

          {/* Active synchronized scrub cursor */}
          <line
            x1={xFor(activeIdx)}
            y1={padT}
            x2={xFor(activeIdx)}
            y2={height - padB}
            stroke="#e6edf3"
            strokeWidth={1}
            opacity={0.45}
          />
          {participants.map((p) => {
            const pt = p.equity_curve[activeIdx];
            if (!pt) return null;
            return (
              <circle
                key={`${p.profile}-dot`}
                cx={xFor(activeIdx)}
                cy={yFor(pt.equity_usd)}
                r={3.5}
                fill={PROFILE_COLORS[p.profile] ?? "#94a3b8"}
                stroke="#05070a"
                strokeWidth={1}
              />
            );
          })}
        </svg>
      </div>

      {/* Synchronized timeline scrubber & exact timestamp readout */}
      <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2 font-mono text-[11px] tabular-nums">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label htmlFor="arena-timeline-scrubber" className="text-[10px] text-[#8b9bb4]">
            INSPEKSI BAR TERSINKRONISASI ({activeIdx + 1}/{pointCount}) ·{" "}
            <strong className="text-[#e6edf3]">
              {formatUtcTimestamp(cursorPoint?.timestamp_utc ?? null)}
            </strong>
          </label>
          <span className="text-[10px] text-amber-300 uppercase">
            {cursorPoint?.in_sample ? "IN-SAMPLE" : "OUT-OF-SAMPLE"} · REZIM{" "}
            {(cursorPoint?.regime_1h || "unknown").toUpperCase()}
          </span>
        </div>
        <input
          id="arena-timeline-scrubber"
          aria-label="Geser waktu ekuitas tersinkronisasi"
          type="range"
          min={0}
          max={Math.max(0, pointCount - 1)}
          value={activeIdx}
          onChange={(e) => setCursorIdxState(Number(e.target.value))}
          className="w-full accent-amber-400 cursor-pointer"
        />
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
          {participants.map((p) => {
            const pt = p.equity_curve[activeIdx];
            if (!pt) return null;
            return (
              <div key={p.profile} className="p-1.5 bg-[#0a0f17] border border-[#1a2433]">
                <div className="text-[10px]" style={{ color: PROFILE_COLORS[p.profile] ?? "#e6edf3" }}>
                  {p.profile}
                </div>
                <div className="text-xs font-bold text-[#e6edf3] mt-0.5">{fmtUsd(pt.equity_usd, 2)}</div>
                <div className="text-[10px] text-[#8b9bb4]">
                  DD: {pt.drawdown_pct.toFixed(2)}% · {pt.open_exposure ? "POSISI TERBUKA" : "FLAT"}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
