"use client";

import { useMemo, useState } from "react";
import type { AutomationEventItem } from "@/lib/api";
import {
  formatEventKind,
  formatRelativeAge,
  formatUtcTimestamp,
  parseUtcMs,
  type AutomationPhase,
  type SessionAccessState,
} from "@/lib/mission-control";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "./status-badge";

interface ActivityPanelProps {
  sessionState: SessionAccessState;
  eventsPhase: AutomationPhase;
  events: AutomationEventItem[];
  nextCursor: string | null;
  eventsError: string | null;
  isLoadingMore: boolean;
  loadMoreError: string | null;
  isRefreshing: boolean;
  nowMs: number | null;
  onRetry: () => Promise<void>;
  onLoadMore: () => Promise<void>;
}

export function ActivityPanel({
  sessionState,
  eventsPhase,
  events,
  nextCursor,
  eventsError,
  isLoadingMore,
  loadMoreError,
  isRefreshing,
  nowMs,
  onRetry,
  onLoadMore,
}: ActivityPanelProps) {
  const [selectedKind, setSelectedKind] = useState("ALL");
  const [selectedSymbol, setSelectedSymbol] = useState("ALL");

  const isPrivateHidden = sessionState === "unauthenticated" || sessionState === "expired";

  const availableKinds = useMemo(() => Array.from(new Set(events.map((item) => item.kind))).sort(), [events]);
  const availableSymbols = useMemo(
    () =>
      Array.from(
        new Set(
          events
            .map((item) => item.symbol?.trim().toUpperCase())
            .filter((sym): sym is string => Boolean(sym)),
        ),
      ).sort(),
    [events],
  );

  const activeKind = selectedKind === "ALL" || availableKinds.includes(selectedKind) ? selectedKind : "ALL";
  const activeSymbol =
    selectedSymbol === "ALL" || availableSymbols.includes(selectedSymbol) ? selectedSymbol : "ALL";

  const filteredEvents = useMemo(
    () =>
      events.filter((item) => {
        if (activeKind !== "ALL" && item.kind !== activeKind) return false;
        if (activeSymbol !== "ALL" && (item.symbol?.trim().toUpperCase() || "") !== activeSymbol) {
          return false;
        }
        return true;
      }),
    [events, activeKind, activeSymbol],
  );

  const badgeTone = isPrivateHidden
    ? "neutral"
    : eventsPhase === "loading" || sessionState === "loading"
      ? "loading"
      : eventsPhase === "error"
        ? "error"
        : eventsPhase === "ready"
          ? events.length > 0
            ? "healthy"
            : "neutral"
          : "neutral";

  const badgeLabel = isPrivateHidden
    ? "PERLU LOGIN"
    : eventsPhase === "loading" || sessionState === "loading"
      ? "MEMUAT"
      : eventsPhase === "error"
        ? "GAGAL MEMUAT"
        : eventsPhase === "ready"
          ? `${events.length} EVENT`
          : "KOSONG · MENUNGGU C2";

  return (
    <section aria-labelledby="activity-panel-heading" className="terminal-panel" data-testid="panel-activity">
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2
          id="activity-panel-heading"
          className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
        >
          AKTIVITAS &amp; TIMELINE KEPUTUSAN BOT
        </h2>
        <StatusBadge tone={badgeTone} label={badgeLabel} />
      </div>

      <div className="p-3 space-y-2.5">
        {sessionState === "loading" || eventsPhase === "loading" ? (
          <div className="space-y-2 py-3 animate-pulse motion-reduce:animate-none">
            <div className="h-4 w-1/2 bg-[#151c27]" />
            <div className="h-10 w-full bg-[#111722]" />
            <div className="h-10 w-full bg-[#111722]" />
          </div>
        ) : isPrivateHidden ? (
          <div className="p-3 bg-[#070a0f] border border-[#18202c] space-y-1.5">
            <div className="font-mono text-xs font-bold text-[#e6edf3]">
              Aktivitas per akun disembunyikan saat sesi tidak aktif
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Timeline keputusan otomatis bersifat privat per akun. Login diperlukan untuk memuat riwayat dari{" "}
              <code className="font-mono text-[11px] text-cyan-300">GET /api/v1/automation/events</code>.
            </p>
          </div>
        ) : eventsPhase === "error" ? (
          <div role="alert" className="p-3 bg-red-950/25 border border-red-500/40 space-y-2.5">
            <div className="font-mono text-xs font-bold text-red-300">Timeline aktivitas gagal dimuat</div>
            <p className="font-sans text-xs text-[#cbd5e1]">
              {eventsError || "Endpoint /api/v1/automation/events gagal merespons."}
            </p>
            <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
              COBA LAGI
            </Button>
          </div>
        ) : eventsPhase === "unavailable" || eventsPhase === "idle" ? (
          <div className="p-3.5 bg-[#070a0f] border border-[#18202c] space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
              <span className="text-xs font-bold text-[#e6edf3]">Belum ada aktivitas evaluasi otonom</span>
              <span className="text-[10px] text-[#697991]">0 EVENT TERCATAT</span>
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Aliran kejadian keputusan bot (
              <code className="font-mono text-[11px] text-cyan-300">GET /api/v1/automation/events</code>)
              belum tersedia di backend (menunggu C2). Tidak ada log contoh yang ditampilkan; riwayat nyata
              akan terhubung otomatis saat endpoint C2 aktif.
            </p>
            <div className="pt-2 border-t border-[#141a24] grid grid-cols-1 sm:grid-cols-3 gap-2 font-mono text-[10px] text-[#7c8da6]">
              <div>URUTAN: TERBARU DAHULU</div>
              <div>PAGINASI: CURSOR (DEDUP ID)</div>
              <div>REDACTION: TANPA PROMPT MENTAH</div>
            </div>
          </div>
        ) : events.length === 0 ? (
          <div className="p-3.5 bg-[#070a0f] border border-[#18202c] space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
              <span className="text-xs font-bold text-[#e6edf3]">
                Belum ada aktivitas evaluasi otonom pada akun ini
              </span>
              <span className="text-[10px] text-[#697991]">0 EVENT TERCATAT</span>
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Endpoint C2 terhubung, tetapi belum ada event observasi atau keputusan yang dicatat untuk akun
              ini.
            </p>
          </div>
        ) : (
          <div className="space-y-2.5">
            {/* Filter Controls & Ordering Metadata */}
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 pb-2 border-b border-[#18202c] font-mono text-[11px]">
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1.5 text-[10px] text-[#8b9bb4]">
                  <span>JENIS</span>
                  <select
                    aria-label="Filter jenis aktivitas"
                    value={activeKind}
                    onChange={(e) => setSelectedKind(e.target.value)}
                    className="h-7 px-2 bg-[#070a0f] border border-[#243042] text-[11px] text-[#e6edf3] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500"
                  >
                    <option value="ALL">SEMUA ({events.length})</option>
                    {availableKinds.map((kind) => (
                      <option key={kind} value={kind}>
                        {kind.replace(/_/g, " ").toUpperCase()}
                      </option>
                    ))}
                  </select>
                </label>

                {availableSymbols.length > 0 && (
                  <label className="flex items-center gap-1.5 text-[10px] text-[#8b9bb4]">
                    <span>SIMBOL</span>
                    <select
                      aria-label="Filter simbol aktivitas"
                      value={activeSymbol}
                      onChange={(e) => setSelectedSymbol(e.target.value)}
                      className="h-7 px-2 bg-[#070a0f] border border-[#243042] text-[11px] text-[#e6edf3] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500"
                    >
                      <option value="ALL">SEMUA</option>
                      {availableSymbols.map((sym) => (
                        <option key={sym} value={sym}>
                          {sym}
                        </option>
                      ))}
                    </select>
                  </label>
                )}

                {(activeKind !== "ALL" || activeSymbol !== "ALL") && (
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedKind("ALL");
                      setSelectedSymbol("ALL");
                    }}
                    className="h-7 px-2 border border-[#243042] bg-[#111722] text-[10px] text-amber-300 hover:border-amber-500/60 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500"
                  >
                    RESET FILTER
                  </button>
                )}
              </div>

              <span className="text-[10px] text-[#7c8da6] tabular-nums">
                {filteredEvents.length}/{events.length} TAMPIL · TERBARU DAHULU
              </span>
            </div>

            {/* Event List */}
            {filteredEvents.length === 0 ? (
              <div className="p-3 bg-[#070a0f] border border-[#18202c] font-sans text-xs text-[#8b9bb4]">
                Tidak ada aktivitas yang cocok dengan filter yang dipilih.
              </div>
            ) : (
              <ol className="space-y-2" data-testid="automation-events-list">
                {filteredEvents.map((item) => {
                  const kindMeta = formatEventKind(item.kind);
                  const occurredMs = parseUtcMs(item.occurred_at);
                  const ageMs = occurredMs !== null && nowMs !== null ? nowMs - occurredMs : null;
                  return (
                    <li
                      key={item.id}
                      data-testid="automation-event-item"
                      data-event-id={item.id}
                      className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <StatusBadge tone={kindMeta.tone} label={kindMeta.label} />
                          {item.symbol && (
                            <span className="px-1.5 py-0.5 bg-[#111722] border border-[#243042] font-mono text-[10px] font-bold text-amber-400">
                              {item.symbol.toUpperCase()}-PERP
                            </span>
                          )}
                          {item.decision_id && (
                            <span className="px-1.5 py-0.5 bg-[#0d131d] border border-[#1e2a3b] font-mono text-[10px] text-cyan-300">
                              DEC {item.decision_id}
                            </span>
                          )}
                        </div>
                        <div className="font-mono text-[10px] text-[#8b9bb4] tabular-nums">
                          <span>{formatUtcTimestamp(item.occurred_at)}</span>
                          {ageMs !== null && (
                            <span className="text-[#697991]"> · {formatRelativeAge(ageMs)}</span>
                          )}
                        </div>
                      </div>
                      <p className="font-sans text-xs text-[#d8e1ec] leading-relaxed break-words">
                        {item.reason || "Ringkasan kejadian tidak tersedia."}
                      </p>
                    </li>
                  );
                })}
              </ol>
            )}

            {/* Cursor Pagination Controls */}
            {loadMoreError && (
              <div
                role="alert"
                className="p-2 bg-red-950/30 border border-red-500/40 flex flex-wrap items-center justify-between gap-2 font-sans text-xs text-red-300"
              >
                <span>Gagal memuat halaman berikutnya: {loadMoreError}</span>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void onLoadMore()}
                  disabled={isLoadingMore}
                >
                  COBA LAGI
                </Button>
              </div>
            )}

            <div className="pt-1 flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
              <span className="text-[#697991]">Ringkasan aman tanpa prompt mentah · bebas duplikat ID</span>
              {nextCursor ? (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void onLoadMore()}
                  disabled={isLoadingMore}
                >
                  {isLoadingMore ? "MEMUAT…" : "MUAT LEBIH BANYAK"}
                </Button>
              ) : (
                <span className="text-[#7c8da6]">Semua aktivitas telah dimuat</span>
              )}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
