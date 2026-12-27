"use client";

import type { SessionAccessState } from "@/lib/mission-control";
import { StatusBadge } from "./status-badge";

interface ActivityPanelProps {
  sessionState: SessionAccessState;
}

export function ActivityPanel({ sessionState }: ActivityPanelProps) {
  const isPrivateHidden = sessionState === "unauthenticated" || sessionState === "expired";

  return (
    <section aria-labelledby="activity-panel-heading" className="terminal-panel" data-testid="panel-activity">
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2
          id="activity-panel-heading"
          className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
        >
          AKTIVITAS &amp; TIMELINE KEPUTUSAN BOT
        </h2>
        <StatusBadge tone="neutral" label={isPrivateHidden ? "PERLU LOGIN" : "KOSONG · MENUNGGU C2"} />
      </div>

      <div className="p-3 space-y-2.5">
        {sessionState === "loading" ? (
          <div className="space-y-2 py-3 animate-pulse motion-reduce:animate-none">
            <div className="h-4 w-1/2 bg-[#151c27]" />
            <div className="h-3 w-full bg-[#111722]" />
          </div>
        ) : isPrivateHidden ? (
          <div className="p-3 bg-[#070a0f] border border-[#18202c] space-y-1.5">
            <div className="font-mono text-xs font-bold text-[#e6edf3]">
              Aktivitas per akun disembunyikan saat sesi tidak aktif
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Timeline keputusan otomatis bersifat privat per akun. Login diperlukan setelah endpoint{" "}
              <code className="font-mono text-[11px] text-cyan-300">GET /api/v1/automation/events</code>{" "}
              tersedia pada tahap C2/G2.
            </p>
          </div>
        ) : (
          <div className="p-3.5 bg-[#070a0f] border border-[#18202c] space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
              <span className="text-xs font-bold text-[#e6edf3]">Belum ada aktivitas evaluasi otonom</span>
              <span className="text-[10px] text-[#697991]">0 EVENT TERCATAT</span>
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Aliran kejadian keputusan bot (
              <code className="font-mono text-[11px] text-cyan-300">GET /api/v1/automation/events</code>)
              belum tersedia di backend pada tahap G1. Tidak ada log contoh yang ditampilkan; riwayat nyata
              akan muncul setelah Autonomous Core (C2) dan integrasi G2 aktif.
            </p>
            <div className="pt-2 border-t border-[#141a24] grid grid-cols-1 sm:grid-cols-3 gap-2 font-mono text-[10px] text-[#7c8da6]">
              <div>URUTAN: TERBARU DAHULU</div>
              <div>PAGINASI: CURSOR (C2/G2)</div>
              <div>REDACTION: TANPA PROMPT MENTAH</div>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
