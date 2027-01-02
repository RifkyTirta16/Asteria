"use client";

import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { formatUtcTimestamp } from "@/lib/mission-control";
import { ActivityPanel } from "./activity-panel";
import { AiBudgetPanel } from "./ai-budget-panel";
import { BotControlPanel } from "./bot-control-panel";
import { DecisionJournalPanel } from "./decision-journal-panel";
import { ForwardPaperPanel } from "./forward-paper-panel";
import { MobileMonitoringCard } from "./mobile-monitoring-card";
import { PerformancePanel } from "./performance-panel";
import { SnapshotFreshnessPanel } from "./snapshot-freshness-panel";
import { StatusBadge } from "./status-badge";
import { TelemetryStrip } from "./telemetry-strip";
import { useMissionControl } from "./use-mission-control";

export function MissionControlView() {
  const mc = useMissionControl();
  const readyOk = mc.readyPhase === "ready" && mc.ready?.status === "ready";
  const hasSystemAlert =
    !mc.isOnline ||
    mc.healthPhase === "error" ||
    mc.readyPhase === "error" ||
    mc.freshness.state === "error" ||
    mc.freshness.state === "stale" ||
    mc.posture.level === "degraded" ||
    mc.posture.level === "error";

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Top Institutional Command Strip */}
        <section
          aria-labelledby="mission-control-title"
          className="terminal-panel px-3 py-2.5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3"
        >
          <div className="space-y-1 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1
                id="mission-control-title"
                className="font-mono text-xs sm:text-sm font-bold tracking-widest uppercase text-amber-400"
              >
                MISSION CONTROL · OPERATIONAL TELEMETRY
              </h1>
              <StatusBadge
                tone={mc.posture.tone}
                label={mc.posture.label}
                pulse={mc.posture.level === "healthy"}
              />
              <StatusBadge tone="paper" label="PAPER ONLY · LIVE DISABLED" />
            </div>
            <p className="font-sans text-xs text-[#9fb0c7] leading-snug" aria-live="polite">
              {mc.posture.summary}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 font-mono text-[11px] tabular-nums shrink-0">
            <div className="px-2.5 py-1 bg-[#070a0f] border border-[#1a2230] text-[#8b9bb4]">
              CEK TERAKHIR: <strong className="text-[#e6edf3]">{formatUtcTimestamp(mc.lastCheckedAt)}</strong>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void mc.refreshNow()}
              disabled={mc.isRefreshing}
            >
              {mc.isRefreshing ? "MEMERIKSA…" : "PERIKSA ULANG"}
            </Button>
          </div>
        </section>

        {/* Conditional System Degraded / Error Alert */}
        {hasSystemAlert && (
          <div
            role="alert"
            data-testid="system-alert-banner"
            className="p-3 border border-amber-500/50 bg-amber-950/30 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5"
          >
            <div className="space-y-0.5 min-w-0">
              <div className="font-mono text-xs font-bold uppercase tracking-wider text-amber-300">
                PERHATIAN OPERASIONAL · {mc.posture.label}
              </div>
              <p className="font-sans text-xs text-[#e6edf3] leading-relaxed">
                {!mc.isOnline
                  ? "Koneksi jaringan perangkat terputus. Pemeriksaan otomatis akan dilanjutkan saat koneksi kembali."
                  : mc.healthError
                    ? mc.healthError
                    : mc.readyPhase === "error"
                      ? "Kesiapan belum terverifikasi — pemeriksaan /readyz gagal."
                      : mc.marketsError
                        ? mc.marketsError
                        : mc.freshness.state === "stale"
                          ? "Snapshot pasar melebihi ambang 90 detik (kedaluwarsa). Snapshot lama tidak membuktikan worker mati."
                          : mc.posture.summary}
              </p>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void mc.refreshNow()}
              disabled={mc.isRefreshing}
              className="shrink-0 self-start sm:self-center"
            >
              COBA LAGI
            </Button>
          </div>
        )}

        {/* M8-UI-1: Read-only Mobile Monitoring Summary (prioritized near top for small screens) */}
        <MobileMonitoringCard
          isOnline={mc.isOnline}
          isRefreshing={mc.isRefreshing}
          sessionState={mc.sessionState}
          monitoringPhase={mc.monitoringPhase}
          monitoringStatus={mc.monitoringStatus}
          monitoringError={mc.monitoringError}
          nowMs={mc.nowMs}
          onRetry={mc.refreshNow}
        />

        {/* Row 1: 4-Card Live System Telemetry Strip */}
        <TelemetryStrip
          isOnline={mc.isOnline}
          isTabHidden={mc.isTabHidden}
          wsConnected={mc.wsConnected}
          isRefreshing={mc.isRefreshing}
          lastCheckedAt={mc.lastCheckedAt}
          lastReadySuccessAt={mc.lastReadySuccessAt}
          consecutiveFailures={mc.consecutiveFailures}
          recoveryCount={mc.recoveryCount}
          lastDisconnectedAt={mc.lastDisconnectedAt}
          lastRecoveredAt={mc.lastRecoveredAt}
          healthPhase={mc.healthPhase}
          health={mc.health}
          healthError={mc.healthError}
          readyPhase={mc.readyPhase}
          ready={mc.ready}
          readyError={mc.readyError}
          freshness={mc.freshness}
          marketsError={mc.marketsError}
          onRetry={mc.refreshNow}
        />

        {mc.sessionState === "authenticated" && mc.portfolio?.user_id != null && (
          <ForwardPaperPanel key={mc.portfolio.user_id} userId={mc.portfolio.user_id} online={mc.isOnline} />
        )}

        {/* Row 2: Institutional 12-Col Workspace (1 col on mobile/tablet, 7+5 on xl desktop) */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
          {/* Primary Operations & Telemetry Column (7 cols on xl) */}
          <div className="xl:col-span-7 space-y-3">
            <BotControlPanel
              readyPhase={mc.readyPhase}
              readyOk={readyOk}
              freshness={mc.freshness}
              sessionState={mc.sessionState}
              automationPhase={mc.automationPhase}
              automationStatus={mc.automationStatus}
              automationError={mc.automationError}
              heartbeat={mc.heartbeat}
              openPositionsCount={mc.portfolio?.positions?.length ?? 0}
              isRefreshing={mc.isRefreshing}
              actionBusy={mc.actionBusy}
              activeAction={mc.activeAction}
              pendingAction={mc.pendingAction}
              actionFeedback={mc.actionFeedback}
              forbiddenActions={mc.forbiddenActions}
              onRetry={mc.refreshNow}
              onExecuteAction={mc.executeAction}
              onRetryPendingAction={mc.retryPendingAction}
            />
            <SnapshotFreshnessPanel
              freshness={mc.freshness}
              error={mc.marketsError}
              isRefreshing={mc.isRefreshing}
              onRetry={mc.refreshNow}
            />
            <ActivityPanel
              sessionState={mc.sessionState}
              eventsPhase={mc.eventsPhase}
              events={mc.events}
              nextCursor={mc.eventsNextCursor}
              eventsError={mc.eventsError}
              isLoadingMore={mc.isLoadingMoreEvents}
              loadMoreError={mc.loadMoreEventsError}
              isRefreshing={mc.isRefreshing}
              nowMs={mc.nowMs}
              onRetry={mc.refreshNow}
              onLoadMore={mc.loadMoreEvents}
            />
            <DecisionJournalPanel
              sessionState={mc.sessionState}
              userId={mc.portfolio?.user_id ?? null}
              refreshSignal={mc.lastCheckedAt}
            />
          </div>

          {/* Account Performance & AI Budget Column (5 cols on xl) */}
          <div className="xl:col-span-5 space-y-3">
            <PerformancePanel
              sessionState={mc.sessionState}
              portfolioPhase={mc.portfolioPhase}
              portfolio={mc.portfolio}
              portfolioError={mc.portfolioError}
              portfolioVerifiedAt={mc.portfolioVerifiedAt}
              accountSwitchedNotice={mc.accountSwitchedNotice}
              isRefreshing={mc.isRefreshing}
              onRetry={mc.refreshNow}
            />
            <AiBudgetPanel
              sessionState={mc.sessionState}
              isOnline={mc.isOnline}
              userId={mc.portfolio?.user_id ?? null}
              refreshSignal={mc.lastCheckedAt}
              automationPhase={mc.automationPhase}
              automationStatus={mc.automationStatus}
              automationError={mc.automationError}
              isRefreshing={mc.isRefreshing}
              onRetry={mc.refreshNow}
            />
          </div>
        </div>
      </main>

      <StatusBar wsConnected={mc.wsConnected} />
    </div>
  );
}
