"use client";

import type { SessionAccessState } from "@/lib/mission-control";
import { StatusBadge } from "./status-badge";

interface AiBudgetPanelProps {
  sessionState: SessionAccessState;
}

export function AiBudgetPanel({ sessionState }: AiBudgetPanelProps) {
  const isPrivateHidden = sessionState === "unauthenticated" || sessionState === "expired";

  return (
    <section aria-labelledby="ai-budget-heading" className="terminal-panel" data-testid="panel-ai-budget">
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2 id="ai-budget-heading" className="text-[11px] font-bold tracking-wider uppercase text-amber-400">
          ANGGARAN &amp; KUOTA AI
        </h2>
        <StatusBadge tone="neutral" label={isPrivateHidden ? "PERLU LOGIN" : "BELUM TERSEDIA · C2/M4"} />
      </div>

      <div className="p-3 space-y-2.5">
        {sessionState === "loading" ? (
          <div className="space-y-2 py-2 animate-pulse motion-reduce:animate-none">
            <div className="h-4 w-2/3 bg-[#151c27]" />
            <div className="h-3 w-full bg-[#111722]" />
          </div>
        ) : isPrivateHidden ? (
          <div className="p-3 bg-[#070a0f] border border-[#18202c] space-y-1.5">
            <div className="font-mono text-xs font-bold text-[#e6edf3]">
              Anggaran AI per akun disembunyikan
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Kuota dan pemakaian biaya AI bersifat privat per akun dan menunggu implementasi backend C2/M4.
              Mode deterministik Asteria tetap dapat digunakan tanpa kunci AI.
            </p>
          </div>
        ) : (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono text-[11px] tabular-nums">
              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">PEMAKAIAN HARI INI</div>
                <div className="text-sm font-bold text-[#7c8da6] mt-0.5">—</div>
                <div className="text-[10px] text-[#697991]">Batas harian: —</div>
              </div>
              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">PEMAKAIAN BULAN INI</div>
                <div className="text-sm font-bold text-[#7c8da6] mt-0.5">—</div>
                <div className="text-[10px] text-[#697991]">Batas bulanan: —</div>
              </div>
            </div>
            <p className="p-2.5 bg-[#080c12] border border-[#1c2533] font-sans text-[11px] text-[#8b9bb4] leading-relaxed">
              Field <code className="font-mono text-[10px] text-cyan-300">ai_usage</code> (mata uang,
              pemakaian harian/bulanan, dan batas anggaran) belum tersedia dari backend (target C2/M4).
              Asteria tidak menaksir biaya tanpa tarif resmi server. Mode deterministik tetap berfungsi tanpa
              biaya API AI.
            </p>
          </>
        )}
      </div>
    </section>
  );
}
