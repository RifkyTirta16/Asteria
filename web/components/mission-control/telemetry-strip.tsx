"use client";

import type { HealthResponse, ReadyResponse } from "@/lib/api";
import {
  formatRelativeAge,
  formatUtcTimestamp,
  MISSION_CONTROL_POLL_MS,
  type BadgeTone,
  type MarketFreshnessSummary,
  type ProbePhase,
} from "@/lib/mission-control";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "./status-badge";

interface TelemetryStripProps {
  isOnline: boolean;
  isTabHidden: boolean;
  wsConnected: boolean;
  isRefreshing: boolean;
  lastCheckedAt: string | null;
  lastReadySuccessAt: string | null;
  consecutiveFailures: number;
  recoveryCount: number;
  lastDisconnectedAt: string | null;
  lastRecoveredAt: string | null;
  healthPhase: ProbePhase;
  health: HealthResponse | null;
  healthError: string | null;
  readyPhase: ProbePhase;
  ready: ReadyResponse | null;
  readyError: string | null;
  freshness: MarketFreshnessSummary;
  marketsError: string | null;
  onRetry: () => Promise<void>;
}

function freshnessTone(state: MarketFreshnessSummary["state"]): BadgeTone {
  switch (state) {
    case "fresh":
      return "healthy";
    case "stale":
    case "empty":
      return "degraded";
    case "error":
      return "error";
    case "loading":
    default:
      return "loading";
  }
}

export function TelemetryStrip({
  isOnline,
  isTabHidden,
  wsConnected,
  isRefreshing,
  lastCheckedAt,
  lastReadySuccessAt,
  consecutiveFailures,
  recoveryCount,
  lastDisconnectedAt,
  lastRecoveredAt,
  healthPhase,
  health,
  healthError,
  readyPhase,
  ready,
  readyError,
  freshness,
  marketsError,
  onRetry,
}: TelemetryStripProps) {
  const apiTone: BadgeTone =
    healthPhase === "loading"
      ? "loading"
      : healthPhase === "ready" && health?.status === "ok"
        ? "healthy"
        : healthPhase === "ready"
          ? "degraded"
          : "error";

  const apiLabel =
    healthPhase === "loading"
      ? "MEMUAT"
      : healthPhase === "ready" && health?.status === "ok"
        ? "SEHAT (OK)"
        : healthPhase === "ready"
          ? `DEGRADED (${health?.status?.toUpperCase() || "UNKNOWN"})`
          : "TIDAK TERSEDIA";

  const readyTone: BadgeTone =
    readyPhase === "loading"
      ? "loading"
      : readyPhase === "ready" && ready?.status === "ready"
        ? "healthy"
        : "error";

  const readyLabel =
    readyPhase === "loading"
      ? "MEMERIKSA"
      : readyPhase === "ready" && ready?.status === "ready"
        ? "SIAP (SELECT 1)"
        : "BELUM TERVERIFIKASI";

  const connTone: BadgeTone = !isOnline
    ? "error"
    : isTabHidden
      ? "neutral"
      : wsConnected
        ? "healthy"
        : "degraded";

  const connLabel = !isOnline
    ? "OFFLINE"
    : isTabHidden
      ? "JEDA (TAB TERSEMBUNYI)"
      : wsConnected
        ? "WS TERHUBUNG"
        : "HTTP POLLING";

  const paperOnlyText =
    health?.paper_trading_only === true
      ? "AKTIF (TRUE)"
      : health?.paper_trading_only === false
        ? "NONAKTIF (FALSE)"
        : "TERKUNCI (PAPER ONLY)";

  const liveDisabledText =
    health?.live_execution_hard_disabled === true
      ? "DIBLOKIR KERAS"
      : health?.live_execution_hard_disabled === false
        ? "PERIKSA SERVER"
        : "TERKUNCI";

  return (
    <section aria-labelledby="telemetry-heading">
      <h2 id="telemetry-heading" className="sr-only">
        Telemetri Kesehatan Sistem dan Koneksi
      </h2>
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
        {/* 1. API Status (/healthz) */}
        <article className="terminal-panel flex flex-col justify-between" data-testid="card-api-health">
          <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
            <span>STATUS API · /HEALTHZ</span>
            <StatusBadge tone={apiTone} label={apiLabel} pulse={apiTone === "healthy"} />
          </div>
          <div className="p-3 font-mono text-xs tabular-nums space-y-2.5 flex-1 flex flex-col justify-between">
            {healthPhase === "loading" ? (
              <div className="space-y-2 py-2 animate-pulse motion-reduce:animate-none">
                <div className="h-4 w-2/3 bg-[#151c27]" />
                <div className="h-3 w-full bg-[#111722]" />
                <div className="h-3 w-4/5 bg-[#111722]" />
              </div>
            ) : healthPhase === "error" || !health ? (
              <div className="space-y-2.5">
                <p className="text-red-300 font-sans text-xs leading-relaxed">
                  {healthError || "Status API tidak tersedia."}
                </p>
                <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
                  COBA LAGI
                </Button>
              </div>
            ) : (
              <dl className="space-y-1.5 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Jenis Database</dt>
                  <dd className="font-bold text-[#e6edf3] uppercase">{health.database_backend || "—"}</dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Listener Redis</dt>
                  <dd className={health.redis_connected ? "text-emerald-400 font-bold" : "text-[#a7b7ce]"}>
                    {health.redis_connected ? "TERHUBUNG" : "MODE LOKAL (OPSIONAL)"}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Mode Paper-Only</dt>
                  <dd className="text-amber-300 font-bold">{paperOnlyText}</dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Eksekusi Live</dt>
                  <dd className="text-red-300 font-bold">{liveDisabledText}</dd>
                </div>
              </dl>
            )}
            <p className="pt-2 border-t border-[#161e2b] font-sans text-[11px] text-[#7c8da6] leading-snug">
              Jenis DB tidak membuktikan koneksi aktif. Redis bersifat opsional pada mode lokal.
            </p>
          </div>
        </article>

        {/* 2. Database Readiness (/readyz) */}
        <article className="terminal-panel flex flex-col justify-between" data-testid="card-db-readiness">
          <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
            <span>KESIAPAN DB · /READYZ</span>
            <StatusBadge tone={readyTone} label={readyLabel} pulse={readyTone === "healthy"} />
          </div>
          <div className="p-3 font-mono text-xs tabular-nums space-y-2.5 flex-1 flex flex-col justify-between">
            {readyPhase === "loading" ? (
              <div className="space-y-2 py-2 animate-pulse motion-reduce:animate-none">
                <div className="h-4 w-3/4 bg-[#151c27]" />
                <div className="h-3 w-full bg-[#111722]" />
                <div className="h-3 w-2/3 bg-[#111722]" />
              </div>
            ) : readyPhase === "ready" && ready?.status === "ready" ? (
              <dl className="space-y-1.5 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Verifikasi Kueri</dt>
                  <dd className="text-emerald-400 font-bold">TERVERIFIKASI</dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Sukses Terakhir</dt>
                  <dd className="text-cyan-300">{formatUtcTimestamp(lastReadySuccessAt)}</dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Pemeriksaan Terakhir</dt>
                  <dd className="text-[#cbd5e1]">{formatUtcTimestamp(lastCheckedAt)}</dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Guardrail Paper-Only</dt>
                  <dd className="text-amber-300 font-bold">
                    {ready.paper_trading_only === false ? "PERIKSA SERVER" : "AKTIF (TRUE)"}
                  </dd>
                </div>
              </dl>
            ) : (
              <div className="space-y-2">
                <div className="text-red-300 font-bold text-xs">Kesiapan belum terverifikasi</div>
                <p className="font-sans text-[11px] text-[#9fb0c7] leading-snug">
                  {readyError || "Pemeriksaan kesiapan database gagal."}
                </p>
                <div className="text-[11px] text-[#8b9bb4]">
                  Waktu sukses terakhir:{" "}
                  <span className="text-[#e6edf3]">
                    {lastReadySuccessAt
                      ? formatUtcTimestamp(lastReadySuccessAt)
                      : "Belum pernah berhasil pada sesi ini"}
                  </span>
                </div>
                <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
                  COBA LAGI
                </Button>
              </div>
            )}
            <p className="pt-2 border-t border-[#161e2b] font-sans text-[11px] text-[#7c8da6] leading-snug">
              Mengonfirmasi koneksi database aktif melalui kueri ringan di server.
            </p>
          </div>
        </article>

        {/* 3. Market Snapshot Freshness (/api/v1/markets/latest) */}
        <article className="terminal-panel flex flex-col justify-between" data-testid="card-market-freshness">
          <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
            <span>SNAPSHOT PASAR</span>
            <StatusBadge
              tone={freshnessTone(freshness.state)}
              label={freshness.label}
              pulse={freshness.state === "fresh"}
            />
          </div>
          <div className="p-3 font-mono text-xs tabular-nums space-y-2.5 flex-1 flex flex-col justify-between">
            {freshness.state === "loading" ? (
              <div className="space-y-2 py-2 animate-pulse motion-reduce:animate-none">
                <div className="h-4 w-2/3 bg-[#151c27]" />
                <div className="h-3 w-full bg-[#111722]" />
                <div className="h-3 w-3/4 bg-[#111722]" />
              </div>
            ) : freshness.state === "error" ? (
              <div className="space-y-2">
                <p className="font-sans text-xs text-red-300 leading-snug">
                  {marketsError || "Gagal memuat snapshot pasar terbaru."}
                </p>
                <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
                  COBA LAGI
                </Button>
              </div>
            ) : freshness.state === "empty" ? (
              <div className="space-y-1.5">
                <div className="text-amber-300 font-bold text-xs">Belum ada snapshot tersimpan</div>
                <p className="font-sans text-[11px] text-[#8b9bb4] leading-snug">
                  Database belum berisi kuotasi pasar. Jalankan worker pengumpul pasar atau tunggu siklus
                  pertama.
                </p>
              </div>
            ) : (
              <dl className="space-y-1.5 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Waktu Snapshot</dt>
                  <dd className="text-cyan-300">{formatUtcTimestamp(freshness.latestRecordedAtUtc)}</dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Umur Data</dt>
                  <dd
                    className={
                      freshness.state === "fresh" ? "text-emerald-400 font-bold" : "text-amber-300 font-bold"
                    }
                  >
                    {formatRelativeAge(freshness.latestAgeMs)}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-[#7c8da6]">Simbol Terpantau</dt>
                  <dd className="text-[#e6edf3]">
                    {freshness.symbolCount} kontrak
                    {freshness.staleSymbolCount > 0 ? ` (${freshness.staleSymbolCount} lama)` : ""}
                  </dd>
                </div>
              </dl>
            )}
            <p className="pt-2 border-t border-[#161e2b] font-sans text-[11px] text-[#7c8da6] leading-snug">
              Snapshot lama tidak membuktikan worker mati. Ambang kesegaran tampilan: 90 detik.
            </p>
          </div>
        </article>

        {/* 4. Connection & Refresh Telemetry */}
        <article
          className="terminal-panel flex flex-col justify-between"
          data-testid="card-connection-status"
        >
          <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
            <span>KONEKSI &amp; SINKRONISASI</span>
            <StatusBadge tone={connTone} label={connLabel} pulse={connTone === "healthy"} />
          </div>
          <div className="p-3 font-mono text-xs tabular-nums space-y-2.5 flex-1 flex flex-col justify-between">
            <dl className="space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#7c8da6]">Jaringan Browser</dt>
                <dd className={isOnline ? "text-emerald-400 font-bold" : "text-red-400 font-bold"}>
                  {isOnline ? "ONLINE" : "OFFLINE"}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#7c8da6]">Status Tab</dt>
                <dd className={isTabHidden ? "text-amber-300" : "text-[#cbd5e1]"}>
                  {isTabHidden ? "TERSEMBUNYI (POLLING JEDA)" : "AKTIF"}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#7c8da6]">Waktu Pemeriksaan</dt>
                <dd className="text-[#e6edf3]">{formatUtcTimestamp(lastCheckedAt)}</dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#7c8da6]">Interval Polling</dt>
                <dd className="text-[#9fb0c7]">
                  {Math.round(MISSION_CONTROL_POLL_MS / 1000)} dtk (non-tumpang tindih)
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#7c8da6]">Gangguan Beruntun</dt>
                <dd
                  data-testid="connection-consecutive-failures"
                  className={
                    consecutiveFailures > 0 ? "text-amber-300 font-bold" : "text-emerald-400 font-bold"
                  }
                  title={
                    lastDisconnectedAt
                      ? `Terakhir putus: ${formatUtcTimestamp(lastDisconnectedAt)}`
                      : undefined
                  }
                >
                  {consecutiveFailures > 0 ? `${consecutiveFailures}×` : "0"}
                </dd>
              </div>
              <div className="flex items-center justify-between gap-2">
                <dt className="text-[#7c8da6]">Pemulihan Sesi</dt>
                <dd
                  data-testid="connection-recovery-count"
                  className="text-[#cbd5e1] text-right"
                  title={
                    lastRecoveredAt ? `Pulih terakhir: ${formatUtcTimestamp(lastRecoveredAt)}` : undefined
                  }
                >
                  <span className={recoveryCount > 0 ? "text-cyan-300 font-bold" : "text-[#a7b7ce]"}>
                    {recoveryCount}×
                  </span>
                  {lastRecoveredAt && (
                    <span className="block text-[10px] text-[#7c8da6]">
                      {formatUtcTimestamp(lastRecoveredAt)}
                    </span>
                  )}
                </dd>
              </div>
            </dl>
            <p className="pt-2 border-t border-[#161e2b] font-sans text-[11px] text-[#7c8da6] leading-snug">
              Penyegaran berkala berhenti otomatis saat tab tidak terlihat dan dilanjutkan saat aktif kembali.
            </p>
          </div>
        </article>
      </div>
    </section>
  );
}
