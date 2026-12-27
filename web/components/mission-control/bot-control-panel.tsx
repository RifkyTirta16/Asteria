"use client";

import {
  DISABLED_BOT_COMMANDS_G1,
  type MarketFreshnessSummary,
  type ProbePhase,
} from "@/lib/mission-control";
import { StatusBadge } from "./status-badge";

interface BotControlPanelProps {
  readyPhase: ProbePhase;
  readyOk: boolean;
  freshness: MarketFreshnessSummary;
}

export function BotControlPanel({ readyPhase, readyOk, freshness }: BotControlPanelProps) {
  const dataFreshAnswer =
    freshness.state === "loading" || readyPhase === "loading"
      ? "Memeriksa kesegaran snapshot dan kesiapan database…"
      : !readyOk
        ? "Belum terverifikasi — kesiapan database (/readyz) gagal."
        : freshness.state === "fresh"
          ? `Ya, segar (${freshness.freshSymbolCount}/${freshness.symbolCount} kontrak dalam ambang 90 dtk).`
          : freshness.state === "stale"
            ? "Kedaluwarsa — snapshot terbaru melewati ambang 90 detik."
            : freshness.state === "empty"
              ? "Belum tersedia — belum ada snapshot pasar di database."
              : "Tidak dapat dipastikan — pembacaan snapshot pasar gagal.";

  return (
    <section aria-labelledby="bot-panel-heading" className="terminal-panel" data-testid="panel-bot-controls">
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2 id="bot-panel-heading" className="text-[11px] font-bold tracking-wider uppercase text-amber-400">
          STATUS BOT OTONOM &amp; KONTROL EKSEKUSI
        </h2>
        <div className="flex items-center gap-2">
          <StatusBadge tone="neutral" label="MENUNGGU API C2/C3" />
          <StatusBadge tone="paper" label="PAPER ONLY" />
        </div>
      </div>

      <div className="p-3 space-y-3">
        {/* Operational 3-Question Summary */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5 font-mono text-xs">
          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1">
            <div className="text-[10px] text-[#7c8da6] uppercase tracking-wider">
              1. Apakah data masih segar?
            </div>
            <div className="font-sans text-xs text-[#e6edf3] leading-snug">{dataFreshAnswer}</div>
          </div>

          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1">
            <div className="text-[10px] text-[#7c8da6] uppercase tracking-wider">
              2. Mengapa bot berhenti?
            </div>
            <div className="font-sans text-xs text-amber-200/95 leading-snug">
              Autonomous Core (C2) belum terpasang. Endpoint status bot belum tersedia pada tahap G1.
            </div>
          </div>

          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1">
            <div className="text-[10px] text-[#7c8da6] uppercase tracking-wider">
              3. Keputusan terakhir dibuat?
            </div>
            <div className="font-sans text-xs text-[#9fb0c7] leading-snug">
              Belum tersedia — riwayat keputusan otomatis akan aktif setelah integrasi C2/G2.
            </div>
          </div>
        </div>

        {/* Bot State Metadata (honest G1 placeholders, zero synthetic values) */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 font-mono text-[11px] tabular-nums">
          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">STATE SERVER</div>
            <div className="font-bold text-[#9fb0c7] mt-0.5">BELUM TERSEDIA</div>
          </div>
          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">MODE OPERASI</div>
            <div className="font-bold text-amber-300 mt-0.5">PAPER ONLY</div>
          </div>
          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">HEARTBEAT WORKER</div>
            <div className="font-bold text-[#7c8da6] mt-0.5">—</div>
          </div>
          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">EVALUASI BERIKUTNYA</div>
            <div className="font-bold text-[#7c8da6] mt-0.5">—</div>
          </div>
        </div>

        {/* Strictly Disabled Command Deck */}
        <div className="pt-2.5 border-t border-[#18202c] space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
            <span className="text-[10px] font-bold uppercase tracking-wider text-[#9fb0c7]">
              PERINTAH BOT (TERKUNCI PADA G1)
            </span>
            <span className="text-[10px] text-[#697991]">
              Target kontrak: POST /api/v1/automation/actions (C3)
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
            {DISABLED_BOT_COMMANDS_G1.map((cmd) => (
              <button
                key={cmd.id}
                type="button"
                disabled
                aria-disabled="true"
                aria-describedby="bot-commands-disabled-note"
                title={cmd.detail}
                className={[
                  "w-full h-9 px-3 border border-dashed font-mono text-[11px] font-bold uppercase tracking-wider",
                  "flex items-center justify-center gap-1.5 rounded-[2px] cursor-not-allowed opacity-55",
                  cmd.intent === "danger"
                    ? "bg-[#190c0f] border-red-500/45 text-red-300"
                    : cmd.intent === "primary"
                      ? "bg-[#1a150b] border-amber-500/45 text-amber-300"
                      : "bg-[#0d121a] border-[#2b384d] text-[#9fb0c7]",
                ].join(" ")}
              >
                <svg
                  aria-hidden="true"
                  viewBox="0 0 16 16"
                  fill="none"
                  className="h-3 w-3 shrink-0 opacity-80"
                >
                  <rect x="3" y="7" width="10" height="7" rx="1" stroke="currentColor" strokeWidth="1.4" />
                  <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" stroke="currentColor" strokeWidth="1.4" />
                </svg>
                <span>{cmd.label}</span>
              </button>
            ))}
          </div>

          <p
            id="bot-commands-disabled-note"
            className="p-2.5 bg-[#080c12] border border-[#1c2533] font-sans text-[11px] text-[#8b9bb4] leading-relaxed"
          >
            Seluruh perintah bot dinonaktifkan pada tahap G1 karena endpoint kontrol server (C3) belum
            tersedia. Tombol ini tidak memanggil endpoint usulan dan tidak menggunakan reset akun atau
            kill-switch portofolio sebagai pengganti.
          </p>
        </div>
      </div>
    </section>
  );
}
