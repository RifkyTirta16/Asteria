"use client";

import { useState } from "react";
import type { AutomationAction, AutomationMode, AutomationStatusResponse } from "@/lib/api";
import {
  classifyBotOperationalStatus,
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
import { EmergencyStopDialog } from "./emergency-stop-dialog";
import { StatusBadge } from "./status-badge";
import type { ActionFeedback, PendingAutomationAction } from "./use-mission-control";

interface BotControlPanelProps {
  readyPhase: ProbePhase;
  readyOk: boolean;
  freshness: MarketFreshnessSummary;
  sessionState: SessionAccessState;
  automationPhase: AutomationPhase;
  automationStatus: AutomationStatusResponse | null;
  automationError: string | null;
  heartbeat: HeartbeatFreshnessSummary;
  openPositionsCount: number;
  isRefreshing: boolean;
  actionBusy: boolean;
  activeAction: AutomationAction | null;
  pendingAction: PendingAutomationAction | null;
  actionFeedback: ActionFeedback | null;
  forbiddenActions: readonly AutomationAction[];
  onRetry: () => Promise<void>;
  onExecuteAction: (
    action: AutomationAction,
    options?: { acknowledgeEmergencyStop?: boolean; mode?: AutomationMode },
  ) => Promise<boolean>;
  onRetryPendingAction: () => Promise<boolean>;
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
  openPositionsCount,
  isRefreshing,
  actionBusy,
  activeAction,
  pendingAction,
  actionFeedback,
  forbiddenActions,
  onRetry,
  onExecuteAction,
  onRetryPendingAction,
}: BotControlPanelProps) {
  const [emergencyDialogOpen, setEmergencyDialogOpen] = useState(false);
  const [ackCheckedVersion, setAckCheckedVersion] = useState<number | null>(null);
  const [startModeChoice, setStartModeChoice] = useState<{
    version: number;
    mode: AutomationMode;
  } | null>(null);
  const [paperConfirmVersion, setPaperConfirmVersion] = useState<number | null>(null);

  const isPrivateHidden = sessionState === "unauthenticated" || sessionState === "expired";
  const hasC2Status = !isPrivateHidden && automationPhase === "ready" && automationStatus !== null;
  const serverSupportsControls = hasC2Status && automationStatus.allowed_actions.length > 0;
  const canStart = hasC2Status && automationStatus.allowed_actions.includes("start");
  const selectedStartMode: AutomationMode =
    hasC2Status && startModeChoice !== null && startModeChoice.version === automationStatus.version
      ? startModeChoice.mode
      : "observe";
  const paperConfirmChecked =
    hasC2Status && paperConfirmVersion !== null && paperConfirmVersion === automationStatus.version;
  const requiresEmergencyAck =
    hasC2Status &&
    automationStatus.state.toLowerCase() === "stopped" &&
    (automationStatus.reason || "").toLowerCase() === "emergency_stop" &&
    automationStatus.allowed_actions.includes("start");
  const emergencyAckChecked =
    hasC2Status && ackCheckedVersion !== null && ackCheckedVersion === automationStatus.version;
  const opStatus = hasC2Status ? classifyBotOperationalStatus(automationStatus, heartbeat) : null;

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

  const allowedActionsText = serverSupportsControls
    ? automationStatus.allowed_actions.map((a) => a.replace(/_/g, " ").toUpperCase()).join(", ")
    : null;

  const handleCommandClick = (action: AutomationAction) => {
    if (actionBusy) return;
    if (action === "emergency_stop") {
      setEmergencyDialogOpen(true);
      return;
    }
    if (action === "start") {
      void onExecuteAction("start", {
        acknowledgeEmergencyStop: requiresEmergencyAck && emergencyAckChecked,
        mode: selectedStartMode,
      });
      return;
    }
    void onExecuteAction(action);
  };

  const handleConfirmEmergencyStop = async () => {
    await onExecuteAction("emergency_stop");
    setEmergencyDialogOpen(false);
  };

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
                tone={
                  serverStateBadge.label === "RUNNING" && opStatus && !opStatus.isHealthy
                    ? "degraded"
                    : serverStateBadge.tone
                }
                label={`STATE: ${serverStateBadge.label}`}
                pulse={Boolean(opStatus?.isHealthy)}
              />
              {opStatus && opStatus.badgeLabel !== heartbeat.label && (
                <StatusBadge tone={opStatus.tone} label={opStatus.badgeLabel} />
              )}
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

        {/* M6.5 Distinct Operational Worker Status Banner (start accepted/awaiting heartbeat, waiting market, HOLD, paused, degraded) */}
        {hasC2Status && opStatus && opStatus.kind !== "heartbeat_stale" && (
          <div
            role={opStatus.tone === "error" || opStatus.tone === "degraded" ? "alert" : "status"}
            data-testid="bot-operational-status-banner"
            data-status-kind={opStatus.kind}
            className={[
              "p-2.5 border space-y-1",
              opStatus.tone === "healthy"
                ? "bg-emerald-950/20 border-emerald-500/35"
                : opStatus.tone === "error"
                  ? "bg-red-950/30 border-red-500/45"
                  : opStatus.tone === "degraded"
                    ? "bg-amber-950/30 border-amber-500/45"
                    : "bg-[#080c12] border-[#1c2533]",
            ].join(" ")}
          >
            <div className="font-mono text-[11px] font-bold uppercase tracking-wider text-[#e6edf3]">
              {opStatus.headline}
            </div>
            <p className="font-sans text-xs text-[#cbd5e1] leading-relaxed">{opStatus.detail}</p>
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
                Waktu keputusan: {lastDecisionInfo.timestampUtc}
              </div>
            )}
            {lastDecisionInfo && lastDecisionInfo.candleCloseUtc !== "—" && (
              <div className="font-mono text-[10px] text-[#9fb0c7] tabular-nums">
                Tutup candle: {lastDecisionInfo.candleCloseUtc}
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

        {/* G3 Server-Confirmed Command Deck */}
        <div className="pt-2.5 border-t border-[#18202c] space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2 font-mono">
            <span className="text-[10px] font-bold uppercase tracking-wider text-[#9fb0c7]">
              {serverSupportsControls
                ? "PERINTAH BOT (TERKONFIRMASI SERVER · IDEMPOTEN)"
                : "PERINTAH BOT (TERKUNCI — TIDAK ADA TINDAKAN DIIZINKAN)"}
            </span>
            <span className="text-[10px] text-[#697991]">
              {allowedActionsText && automationStatus
                ? `Diizinkan server (v${automationStatus.version}): ${allowedActionsText}`
                : "Kontrak: POST /api/v1/automation/actions"}
            </span>
          </div>

          {/* M6.5 Mode selector before Start (observe safe default; explicit confirmation for paper) */}
          {canStart && automationStatus && (
            <div
              data-testid="start-mode-selector"
              className="p-2.5 bg-[#070a0f] border border-[#1d2736] space-y-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
                <span className="font-bold uppercase tracking-wider text-[#cbd5e1]">
                  PILIH MODE SEBELUM START
                </span>
                <span className="text-[#8b9bb4]">
                  Mode server terakhir:{" "}
                  <strong className="text-amber-300">{automationStatus.mode.toUpperCase()}</strong>
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono text-[11px]">
                <label
                  className={[
                    "flex items-start gap-2 p-2 border cursor-pointer transition-colors",
                    selectedStartMode === "observe"
                      ? "bg-emerald-950/25 border-emerald-500/55 text-[#e6edf3]"
                      : "bg-[#0a0f17] border-[#1d2736] text-[#9fb0c7]",
                  ].join(" ")}
                >
                  <input
                    type="radio"
                    name="bot-start-mode"
                    value="observe"
                    checked={selectedStartMode === "observe"}
                    disabled={actionBusy}
                    onChange={() => {
                      setStartModeChoice({ version: automationStatus.version, mode: "observe" });
                      setPaperConfirmVersion(null);
                    }}
                    className="mt-0.5 accent-emerald-400"
                  />
                  <span>
                    <strong className="block text-emerald-300">OBSERVE (AMAN · BAWAAN)</strong>
                    <span className="font-sans text-[11px] text-[#9fb0c7]">
                      Mencatat keputusan &amp; sinyal tanpa membuka order simulasi baru.
                    </span>
                  </span>
                </label>

                <label
                  className={[
                    "flex items-start gap-2 p-2 border cursor-pointer transition-colors",
                    selectedStartMode === "paper"
                      ? "bg-amber-950/30 border-amber-500/60 text-[#e6edf3]"
                      : "bg-[#0a0f17] border-[#1d2736] text-[#9fb0c7]",
                  ].join(" ")}
                >
                  <input
                    type="radio"
                    name="bot-start-mode"
                    value="paper"
                    checked={selectedStartMode === "paper"}
                    disabled={actionBusy}
                    onChange={() => setStartModeChoice({ version: automationStatus.version, mode: "paper" })}
                    className="mt-0.5 accent-amber-400"
                  />
                  <span>
                    <strong className="block text-amber-300">PAPER (ORDER SIMULASI)</strong>
                    <span className="font-sans text-[11px] text-[#9fb0c7]">
                      Membuka posisi paper otomatis melalui RiskGate. Tidak ada uang asli.
                    </span>
                  </span>
                </label>
              </div>

              {automationStatus.mode.toLowerCase() === "paper" && selectedStartMode === "observe" && (
                <p className="font-sans text-[11px] text-cyan-200">
                  Mode server terakhir adalah <strong className="font-mono">PAPER</strong>. Pilihan Start
                  otomatis diarahkan ke <strong className="font-mono">OBSERVE</strong> sebagai pengaman; pilih
                  PAPER secara eksplisit bila ingin melanjutkan order simulasi.
                </p>
              )}

              {selectedStartMode === "paper" && (
                <label
                  data-testid="paper-mode-confirm-box"
                  className="flex items-start gap-2.5 p-2 bg-amber-950/30 border border-amber-500/50 cursor-pointer"
                >
                  <input
                    type="checkbox"
                    checked={paperConfirmChecked}
                    disabled={actionBusy}
                    onChange={(e) =>
                      setPaperConfirmVersion(e.target.checked ? automationStatus.version : null)
                    }
                    className="mt-0.5 h-3.5 w-3.5 accent-amber-500"
                  />
                  <span className="font-sans text-xs text-amber-100 leading-snug">
                    Saya mengonfirmasi memulai bot pada mode{" "}
                    <strong className="font-mono text-amber-300">PAPER</strong> (order simulasi otomatis dalam
                    batas RiskGate; seluruh transaksi tetap paper-only).
                  </span>
                </label>
              )}
            </div>
          )}

          {/* Explicit acknowledgement gate before restarting after emergency_stop */}
          {requiresEmergencyAck && (
            <label
              data-testid="emergency-ack-box"
              className="flex items-start gap-2.5 p-2.5 bg-amber-950/30 border border-amber-500/45 cursor-pointer"
            >
              <input
                type="checkbox"
                checked={emergencyAckChecked}
                onChange={(e) => setAckCheckedVersion(e.target.checked ? automationStatus.version : null)}
                disabled={actionBusy}
                className="mt-0.5 h-3.5 w-3.5 accent-amber-500"
              />
              <span className="font-sans text-xs text-amber-100 leading-snug">
                Saya telah memeriksa penyebab{" "}
                <strong className="font-mono text-amber-300">emergency_stop</strong> dan menyetujui
                pengaktifan ulang bot dalam mode paper-only.
              </span>
            </label>
          )}

          {/* Command Action Feedback (200 ok / 403 forbidden / 409 conflict / 5xx-timeout unknown) */}
          {actionFeedback && (
            <div
              role={actionFeedback.tone === "ok" ? "status" : "alert"}
              data-testid="action-feedback-banner"
              className={[
                "p-2.5 border space-y-2",
                actionFeedback.tone === "ok"
                  ? "bg-emerald-950/35 border-emerald-500/45 text-emerald-200"
                  : actionFeedback.tone === "error"
                    ? "bg-red-950/35 border-red-500/45 text-red-200"
                    : "bg-amber-950/35 border-amber-500/50 text-amber-100",
              ].join(" ")}
            >
              <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] font-bold uppercase tracking-wider">
                <span>{actionFeedback.title}</span>
                {actionFeedback.requestId && (
                  <span className="text-[10px] opacity-80">REQ {actionFeedback.requestId}</span>
                )}
              </div>
              <p className="font-sans text-xs leading-relaxed">{actionFeedback.detail}</p>
              {(actionFeedback.canRetrySameId || actionFeedback.needsReload) && (
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  {actionFeedback.canRetrySameId && pendingAction && (
                    <Button size="sm" onClick={() => void onRetryPendingAction()} disabled={actionBusy}>
                      {actionBusy ? "MENGIRIM ULANG…" : "KIRIM ULANG (ID SAMA)"}
                    </Button>
                  )}
                  {actionFeedback.needsReload && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => void onRetry()}
                      disabled={isRefreshing || actionBusy}
                    >
                      MUAT ULANG STATUS
                    </Button>
                  )}
                </div>
              )}
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
            {DISABLED_BOT_COMMANDS_G1.map((cmd) => {
              const isAllowed = hasC2Status && automationStatus.allowed_actions.includes(cmd.id);
              const isForbidden = forbiddenActions.includes(cmd.id);
              const blockedByAck = cmd.id === "start" && requiresEmergencyAck && !emergencyAckChecked;
              const blockedByPaperConfirm =
                cmd.id === "start" && selectedStartMode === "paper" && !paperConfirmChecked;
              const isEnabled =
                isAllowed && !isForbidden && !actionBusy && !blockedByAck && !blockedByPaperConfirm;
              const isSubmittingThis = actionBusy && activeAction === cmd.id;

              return (
                <button
                  key={cmd.id}
                  type="button"
                  disabled={!isEnabled}
                  aria-disabled={!isEnabled}
                  aria-describedby="bot-commands-safety-note"
                  title={
                    isForbidden
                      ? "Tindakan dinonaktifkan oleh respons server (HTTP 403)."
                      : blockedByAck
                        ? "Centang pengakuan emergency_stop terlebih dahulu sebelum menyalakan ulang."
                        : blockedByPaperConfirm
                          ? "Centang konfirmasi mode PAPER terlebih dahulu sebelum menekan Start."
                          : cmd.detail
                  }
                  onClick={() => handleCommandClick(cmd.id)}
                  className={[
                    "w-full h-9 px-3 border font-mono text-[11px] font-bold uppercase tracking-wider",
                    "flex items-center justify-center gap-1.5 rounded-[2px] transition-colors",
                    "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400",
                    isEnabled
                      ? cmd.intent === "danger"
                        ? "bg-red-950/70 border-red-500/70 text-red-200 hover:bg-red-900/80 hover:border-red-400 cursor-pointer"
                        : cmd.intent === "primary"
                          ? "bg-amber-500 border-amber-400 text-[#05070a] hover:bg-amber-400 cursor-pointer"
                          : "bg-[#141c28] border-[#33445e] text-[#e6edf3] hover:bg-[#1b2636] hover:border-amber-500/60 cursor-pointer"
                      : cmd.intent === "danger"
                        ? "border-dashed bg-[#190c0f] border-red-500/40 text-red-300 cursor-not-allowed opacity-50"
                        : cmd.intent === "primary"
                          ? "border-dashed bg-[#1a150b] border-amber-500/40 text-amber-300 cursor-not-allowed opacity-50"
                          : "border-dashed bg-[#0d121a] border-[#2b384d] text-[#9fb0c7] cursor-not-allowed opacity-50",
                  ].join(" ")}
                >
                  {!isEnabled && (
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 16 16"
                      fill="none"
                      className="h-3 w-3 shrink-0 opacity-80"
                    >
                      <rect
                        x="3"
                        y="7"
                        width="10"
                        height="7"
                        rx="1"
                        stroke="currentColor"
                        strokeWidth="1.4"
                      />
                      <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" stroke="currentColor" strokeWidth="1.4" />
                    </svg>
                  )}
                  <span>{isSubmittingThis ? "MENGIRIM…" : cmd.label}</span>
                </button>
              );
            })}
          </div>

          <p
            id="bot-commands-safety-note"
            className="p-2.5 bg-[#080c12] border border-[#1c2533] font-sans text-[11px] text-[#8b9bb4] leading-relaxed"
          >
            Status baru hanya ditampilkan setelah konfirmasi server dengan{" "}
            <code className="font-mono text-[10px] text-cyan-300">request_id</code> idempoten dan{" "}
            <code className="font-mono text-[10px] text-cyan-300">expected_version</code>. Tombol
            dinonaktifkan saat permintaan berlangsung atau tidak tercantum di{" "}
            <code className="font-mono text-[10px] text-cyan-300">allowed_actions</code>, dan tidak pernah
            menggunakan reset akun atau kill-switch portofolio.
          </p>
        </div>
      </div>

      <EmergencyStopDialog
        open={emergencyDialogOpen}
        openPositionsCount={openPositionsCount}
        busy={actionBusy}
        onCancel={() => setEmergencyDialogOpen(false)}
        onConfirm={handleConfirmEmergencyStop}
      />
    </section>
  );
}
