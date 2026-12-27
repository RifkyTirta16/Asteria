"use client";

import Link from "next/link";
import { fmtCompactUsd, fmtPrice } from "@/lib/formatters";
import {
  formatRelativeAge,
  formatUtcTimestamp,
  type BadgeTone,
  type MarketFreshnessSummary,
  type SymbolFreshnessItem,
} from "@/lib/mission-control";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "./status-badge";

interface SnapshotFreshnessPanelProps {
  freshness: MarketFreshnessSummary;
  error: string | null;
  isRefreshing: boolean;
  onRetry: () => Promise<void>;
}

function itemBadge(status: SymbolFreshnessItem["status"]): { tone: BadgeTone; label: string } {
  if (status === "fresh") return { tone: "healthy", label: "SEGAR" };
  if (status === "stale") return { tone: "degraded", label: "KEDALUWARSA" };
  return { tone: "neutral", label: "TANPA WAKTU" };
}

function regimeBadgeClass(regime: string | null): string {
  const key = (regime || "").toLowerCase();
  if (key === "trending") return "bg-emerald-950/60 text-emerald-300 border-emerald-500/40";
  if (key === "ranging") return "bg-cyan-950/60 text-cyan-300 border-cyan-500/40";
  if (key === "volatile_chop") return "bg-amber-950/60 text-amber-300 border-amber-500/40";
  return "bg-[#111722] text-[#8b9bb4] border-[#243042]";
}

export function SnapshotFreshnessPanel({
  freshness,
  error,
  isRefreshing,
  onRetry,
}: SnapshotFreshnessPanelProps) {
  return (
    <section
      aria-labelledby="snapshot-freshness-heading"
      className="terminal-panel"
      data-testid="panel-snapshot-freshness"
    >
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2
          id="snapshot-freshness-heading"
          className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
        >
          KESEGARAN SNAPSHOT PER KONTRAK · /API/V1/MARKETS/LATEST
        </h2>
        <span className="text-[10px] text-[#8b9bb4] font-mono tabular-nums">
          {freshness.state === "fresh" || freshness.state === "stale"
            ? `${freshness.freshSymbolCount}/${freshness.symbolCount} SEGAR`
            : freshness.label}
        </span>
      </div>

      <div className="p-3">
        {freshness.state === "loading" ? (
          <div className="space-y-2 py-3 animate-pulse motion-reduce:animate-none">
            <div className="h-7 bg-[#111722]" />
            <div className="h-7 bg-[#111722]" />
            <div className="h-7 bg-[#111722]" />
          </div>
        ) : freshness.state === "error" ? (
          <div className="p-3 bg-red-950/25 border border-red-500/40 space-y-2.5">
            <div className="font-mono text-xs font-bold text-red-300">Snapshot pasar gagal dimuat</div>
            <p className="font-sans text-xs text-[#cbd5e1]">
              {error || "Gagal membaca endpoint /api/v1/markets/latest."}
            </p>
            <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
              COBA LAGI
            </Button>
          </div>
        ) : freshness.state === "empty" ? (
          <div className="p-4 bg-[#070a0f] border border-[#18202c] space-y-1.5">
            <div className="font-mono text-xs font-bold text-amber-300">DATA SNAPSHOT PASAR KOSONG</div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Belum ada baris kuotasi pasar tersimpan di database. Asteria tidak menampilkan harga sintetis;
              jalankan worker pengumpul pasar untuk mengisi snapshot nyata.
            </p>
          </div>
        ) : (
          <>
            {/* Mobile single-column card list */}
            <div className="grid grid-cols-1 gap-2 md:hidden font-mono text-xs tabular-nums">
              {freshness.items.map((item) => {
                const badge = itemBadge(item.status);
                return (
                  <div key={item.symbol} className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <Link
                        href={`/terminal?symbol=${encodeURIComponent(item.symbol)}`}
                        className="font-bold text-amber-400 hover:text-amber-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500"
                      >
                        {item.symbol}-PERP
                      </Link>
                      <StatusBadge tone={badge.tone} label={badge.label} />
                    </div>
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="text-[#7c8da6]">Mark / OI</span>
                      <span className="text-cyan-300">
                        {fmtPrice(item.markPrice)} · {fmtCompactUsd(item.openInterestUsd)}
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="text-[#7c8da6]">Snapshot UTC</span>
                      <span className="text-[#cbd5e1]">{formatUtcTimestamp(item.recordedAtUtc)}</span>
                    </div>
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="text-[#7c8da6]">Umur / Rezim 1H</span>
                      <span className="text-[#9fb0c7]">
                        {formatRelativeAge(item.ageMs)} · {(item.regime1h || "N/A").toUpperCase()}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Desktop & tablet dense table */}
            <div className="hidden md:block overflow-x-auto font-mono text-xs tabular-nums">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                    <th className="text-left px-2.5 py-1.5">KONTRAK</th>
                    <th className="text-right px-2 py-1.5">MARK</th>
                    <th className="text-right px-2 py-1.5">FUND APR</th>
                    <th className="text-center px-2 py-1.5">REZIM 1H</th>
                    <th className="text-right px-2 py-1.5">SNAPSHOT UTC</th>
                    <th className="text-right px-2 py-1.5">UMUR</th>
                    <th className="text-right px-2.5 py-1.5">STATUS</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#141a24]">
                  {freshness.items.map((item) => {
                    const badge = itemBadge(item.status);
                    return (
                      <tr key={item.symbol} className="hover:bg-[#111722] transition-colors">
                        <td className="px-2.5 py-2 font-bold">
                          <Link
                            href={`/terminal?symbol=${encodeURIComponent(item.symbol)}`}
                            className="text-amber-400 hover:text-amber-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500"
                          >
                            {item.symbol}-PERP
                          </Link>
                        </td>
                        <td className="px-2 py-2 text-right text-cyan-300 font-semibold">
                          {fmtPrice(item.markPrice)}
                        </td>
                        <td
                          className={`px-2 py-2 text-right ${
                            (item.fundingAprPct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {item.fundingAprPct !== null
                            ? `${item.fundingAprPct >= 0 ? "+" : ""}${item.fundingAprPct.toFixed(1)}%`
                            : "—"}
                        </td>
                        <td className="px-2 py-2 text-center">
                          <span
                            className={`inline-block px-1.5 py-0.5 border text-[10px] font-bold uppercase ${regimeBadgeClass(
                              item.regime1h,
                            )}`}
                          >
                            {(item.regime1h || "N/A").replace("_", " ")}
                          </span>
                        </td>
                        <td className="px-2 py-2 text-right text-[#cbd5e1]">
                          {formatUtcTimestamp(item.recordedAtUtc)}
                        </td>
                        <td
                          className={`px-2 py-2 text-right ${
                            item.status === "fresh" ? "text-emerald-400" : "text-amber-300"
                          }`}
                        >
                          {formatRelativeAge(item.ageMs)}
                        </td>
                        <td className="px-2.5 py-2 text-right">
                          <StatusBadge tone={badge.tone} label={badge.label} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
