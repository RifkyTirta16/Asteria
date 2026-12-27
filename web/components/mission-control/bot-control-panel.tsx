"use client";

import type { AutomationStatusResponse } from "@/lib/api";
import {
  DISABLED_BOT_COMMANDS_G1,
  formatAutomationReason,
  formatAutomationStrategy,
  formatBotServerState,
  formatLastDecisionSummary,
  formatRelativeAge,
  formatUtcTimestamp,
  type AutomationPhase,
  type BadgeTone,
  type HeartbeatFreshnessSummary,
  type MarketFreshnessSummary,
  type ProbePhase,
  type SessionAccessState,
} from "@/lib/mission-control";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "./status-badge";

interface BotControlPanelProps {
  readyPhase: ProbePhase;
  readyOk: boolean;
  freshness: MarketFreshnessSummary;
  sessionState: SessionAccessState;
  automationPhase: AutomationPhase;
  automationStatus: AutomationStatusResponse | null;
  automationError: string | null;
  heartbeat: HeartbeatFreshnessSummary;
  isRefreshing: boolean;
  onRetry: () => Promise<void>;
}

function heartbeatTone(state: HeartbeatFreshnessSummary["state"]): BadgeTone {
  if (state === "fresh") return "healthy";
  if (state === "stale") return "degraded";
  return "neutral";
}

export function BotControlPanel({
  readyPhase,
  readyOk,
  freshness,
  sessionState,
  automationPhase,
  automationStatus,
  automationError,
  heartbeat,
  isRefreshing,
  onRetry,
}: BotControlPanelProps) {
  const isPrivateHidden = sessionState === "unauthenticated" || sessionState === "expired";
  const hasC2Status = !isPrivateHidden && automationPhase === "ready" && automationStatus !== null;

  const dataFreshAnswer =
    freshness.state === "loading" || readyPhase === "loading"
      ? "Memeriksa kesegaran snapshot dan kesiapan database…"
      : !readyOk
        ? "Belum terverifikasi — kesiapan database (/readyz) gagal."
        : freshness.state === "fresh"
          ? heartbeat.isStale
            ? `Snapshot pasar segar (${freshness.freshSymbolCount}/${freshness.symbolCount}), tetapi heartbeat worker terlambat.`
            : `Ya, segar (${freshness.freshSymbolCount}/${freshness.symbolCount} kontrak dalam ambang 90 dtk).`
          : freshness.state === "stale"
            ? "Kedaluwarsa — snapshot terbaru melewati ambang 90 detik."
            : freshness.state === "empty"
              ? "Belum tersedia — belum ada snapshot pasar di database."
              : "Tidak dapat dipastikan — pembacaan snapshot pasar gagal.";

  const reasonInfo = hasC2Status ? formatAutomationReason(automationStatus.reason) : null;
  const lastDecisionInfo = hasC2Status ? formatLastDecisionSummary(automationStatus.last_decision) : null;
  const serverStateBadge = hasC2Status ? formatBotServerState(automationStatus.state) : null;

  const botWhyAnswer = isPrivateHidden
    ? "Login diperlukan untuk membaca status dan alasan jeda bot pada akun Anda."
    : automationPhase === "loading"
      ? "Memuat status bot dari server…"
      : automationPhase === "error"
        ? "Status bot gagal dimuat dari server."
        : hasC2Status && reasonInfo
          ? reasonInfo.summary
          : "Autonomous Core (C2) belum terpasang. Endpoint status bot belum tersedia di backend.";

  const lastDecisionAnswer = isPrivateHidden
    ? "Riwayat keputusan per akun disembunyikan saat sesi tidak aktif."
    : automationPhase === "loading"
      ? "Memeriksa keputusan terakhir…"
      : automationPhase === "error"
        ? "Tidak tersedia — pembacaan status bot gagal."
        : hasC2Status && lastDecisionInfo
          ? lastDecisionInfo.detail
          : "Belum tersedia — riwayat keputusan otomatis akan aktif setelah integrasi C2.";

  const allowedActionsText =
    hasC2Status && automationStatus.allowed_actions.length > 0
      ? automationStatus.allowed_actions.map((a) => a.replace(/_/g, " ").toUpperCase()).join(", ")
      : null;

  return (
    <section aria-labelledby="bot-panel-heading" className="terminal-panel" data-testid="panel-bot-controls">
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2 id="bot-panel-heading" className="text-[11px] font-bold tracking-wider uppercase text-amber-400">
          STATUS BOT OTONOM &amp; KONTROL EKSEKUSI
        </h2>
        <div className="flex flex-wrap items-center gap-1.5">
          {hasC2Status && serverStateBadge ? (
            <>
              <StatusBadge
                tone={serverStateBadge.tone}
                label={`STATE: ${serverStateBadge.label}`}
                pulse={serverStateBadge.tone === "healthy" && !heartbeat.isStale}
              />
              <StatusBadge tone={heartbeatTone(heartbeat.state)} label={heartbeat.label} />
            </>
          ) : (
            <StatusBadge
              tone={automationPhase === "error" ? "error" : "neutral"}
              label={
                isPrivateHidden
                  ? "PERLU LOGIN"
                  : automationPhase === "loading"
                    ? "MEMUAT C2"
                    : automationPhase === "error"
                      ? "STATUS GAGAL"
                      : "MENUNGGU API C2/C3"
              }
            />
          )}
          <StatusBadge tone="paper" label="PAPER ONLY" />
        </div>
      </div>

      <div className="p-3 space-y-3">
        {/* Heartbeat Stale Warning (never overwrites server state) */}
        {hasC2Status && heartbeat.isStale && (
          <div
            role="alert"
            data-testid="heartbeat-stale-banner"
            className="p-2.5 bg-amber-950/35 border border-amber-500/50 space-y-1"
          >
            <div className="font-mono text-[11px] font-bold uppercase tracking-wider text-amber-300">
              HEARTBEAT WORKER KEDALUWARSA (STALE)
            </div>
            <p className="font-sans text-xs text-[#e6edf3] leading-relaxed">
              Heartbeat terakhir tercatat {formatRelativeAge(heartbeat.ageMs)} (melebihi ambang server{" "}
              {heartbeat.thresholdSeconds} detik). Status ditandai{" "}
              <strong className="font-mono text-amber-300">STALE</strong> tanpa menimpa state server (
              <strong className="font-mono text-[#e6edf3]">{automationStatus.state.toUpperCase()}</strong>).
            </p>
          </div>
        )}

        {/* Automation status error */}
        {!isPrivateHidden && automationPhase === "error" && (
          <div role="alert" className="p-2.5 bg-red-950/30 border border-red-500/45 space-y-2">
            <div className="font-mono text-xs font-bold text-red-300">
              Gagal membaca status bot (/api/v1/automation/status)
            </div>
            <p className="font-sans text-xs text-[#cbd5e1]">
              {automationError || "Endpoint status otomasi gagal merespons."}
            </p>
            <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
              COBA LAGI
            </Button>
          </div>
        )}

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
              2. Status &amp; alasan bot?
            </div>
            <div className="font-sans text-xs text-amber-200/95 leading-snug">{botWhyAnswer}</div>
            {reasonInfo?.rawCode && (
              <div className="font-mono text-[10px] text-[#7c8da6]">kode: {reasonInfo.rawCode}</div>
            )}
          </div>

          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1">
            <div className="text-[10px] text-[#7c8da6] uppercase tracking-wider">
              3. Keputusan terakhir dibuat?
            </div>
            <div className="font-sans text-xs text-[#cbd5e1] leading-snug">{lastDecisionAnswer}</div>
            {lastDecisionInfo && lastDecisionInfo.timestampUtc !== "—" && (
              <div className="font-mono text-[10px] text-cyan-300 tabular-nums">
                {lastDecisionInfo.timestampUtc}
              </div>
            )}
            {lastDecisionInfo?.decisionId && (
              <div className="font-mono text-[10px] text-[#7c8da6]">ID: {lastDecisionInfo.decisionId}</div>
            )}
          </div>
        </div>

        {/* Bot State Metadata (server truth when C2 is active, honest placeholders otherwise) */}
        <div
          className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 font-mono text-[11px] tabular-nums"
          data-testid="bot-state-metadata"
        >
          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">STATE SERVER</div>
            <div className="font-bold text-[#e6edf3] mt-0.5">
              {hasC2Status
                ? `${automationStatus.state.toUpperCase()} · v${automationStatus.version}`
                : "BELUM TERSEDIA"}
            </div>
          </div>

          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">MODE &amp; STRATEGI</div>
            <div className="font-bold text-amber-300 mt-0.5">
              {hasC2Status ? `${automationStatus.mode.toUpperCase()} (PAPER)` : "PAPER ONLY"}
            </div>
            {hasC2Status && (
              <div className="text-[10px] text-[#8b9bb4] truncate mt-0.5">
                {formatAutomationStrategy(automationStatus.strategy)}
              </div>
            )}
          </div>

          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">HEARTBEAT WORKER</div>
            <div
              className={`font-bold mt-0.5 ${
                heartbeat.state === "fresh"
                  ? "text-emerald-400"
                  : heartbeat.state === "stale"
                    ? "text-amber-300"
                    : "text-[#7c8da6]"
              }`}
            >
              {hasC2Status ? formatUtcTimestamp(automationStatus.heartbeat_at) : "—"}
            </div>
            {hasC2Status && (
              <div className="text-[10px] text-[#8b9bb4] mt-0.5">
                {heartbeat.ageMs !== null
                  ? `${formatRelativeAge(heartbeat.ageMs)} (batas ${heartbeat.thresholdSeconds} dtk)`
                  : heartbeat.thresholdSeconds !== null
                    ? `Belum ada · batas ${heartbeat.thresholdSeconds} dtk`
                    : "Belum ada"}
              </div>
            )}
          </div>

          <div className="px-2.5 py-2 bg-[#080b10] border border-[#161e2b]">
            <div className="text-[9px] text-[#7c8da6]">EVALUASI BERIKUTNYA</div>
            <div className="font-bold text-cyan-300 mt-0.5">
              {hasC2Status ? formatUtcTimestamp(automationStatus.next_evaluation_at) : "—"}
            </div>
          </div>
        </div>

        {/* Strictly Disabled Command Deck (G3/C3 pending) */}
        <div className="pt-2.5 border-t border-[#18202c] space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
            <span className="text-[10px] font-bold uppercase tracking-wider text-[#9fb0c7]">
              PERINTAH BOT (TERKUNCI HINGGA G3/C3)
            </span>
            <span className="text-[10px] text-[#697991]">
              {allowedActionsText
                ? `Diizinkan server (pratinjau G3): ${allowedActionsText}`
                : "Target kontrak: POST /api/v1/automation/actions (C3)"}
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
            Seluruh perintah bot dinonaktifkan hingga tahap G3/C3 (idempotensi{" "}
            <code className="font-mono text-[10px] text-cyan-300">request_id</code>, penguncian versi, dan
            konfirmasi server). Tombol ini tidak memanggil endpoint mutasi dan tidak menggunakan reset akun
            atau kill-switch portofolio sebagai pengganti.
          </p>
        </div>
      </div>
    </section>
  );
}
