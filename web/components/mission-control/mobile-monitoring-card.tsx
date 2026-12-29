"use client";

import Link from "next/link";
import { Button } from "@/components/ui/button";
import {
  recomputeMonitoringHeartbeat,
  type MonitoringStatusResponse,
  type TelegramLinkState,
} from "@/lib/api";
import {
  formatRelativeAge,
  formatUtcTimestamp,
  type AutomationPhase,
  type BadgeTone,
  type SessionAccessState,
} from "@/lib/mission-control";
import { StatusBadge } from "./status-badge";

interface MobileMonitoringCardProps {
  isOnline: boolean;
  isRefreshing: boolean;
  sessionState: SessionAccessState;
  monitoringPhase: AutomationPhase;
  monitoringStatus: MonitoringStatusResponse | null;
  monitoringError: string | null;
  nowMs: number | null;
  onRetry: () => Promise<void>;
}

const BOT_STATE_META: Record<string, { label: string; tone: BadgeTone }> = {
  running: { label: "RUNNING", tone: "healthy" },
  paused: { label: "PAUSED", tone: "neutral" },
  degraded: { label: "DEGRADED", tone: "degraded" },
  stopped: { label: "STOPPED", tone: "neutral" },
};

const TELEGRAM_STATE_META: Record<TelegramLinkState, { label: string; tone: BadgeTone }> = {
  unlinked: { label: "BELUM TERHUBUNG", tone: "neutral" },
  pending: { label: "MENUNGGU START", tone: "loading" },
  awaiting_confirmation: { label: "MENUNGGU KODE", tone: "degraded" },
  linked: { label: "TERHUBUNG", tone: "healthy" },
};

function formatHeartbeatBadge(
  state: "waiting" | "fresh" | "stale" | "inactive",
  futureSkew: boolean,
): { label: string; tone: BadgeTone } {
  if (state === "fresh") return { label: "HEARTBEAT FRESH", tone: "healthy" };
  if (state === "stale") {
    return { label: futureSkew ? "STALE (JAM MAJU)" : "HEARTBEAT STALE", tone: "degraded" };
  }
  if (state === "waiting") return { label: "MENUNGGU HEARTBEAT", tone: "loading" };
  return { label: "HEARTBEAT NONAKTIF", tone: "neutral" };
}

export function MobileMonitoringCard({
  isOnline,
  isRefreshing,
  sessionState,
  monitoringPhase,
  monitoringStatus,
  monitoringError,
  nowMs,
  onRetry,
}: MobileMonitoringCardProps) {
  const report = monitoringStatus?.report ?? null;
  const telegram = monitoringStatus?.telegram ?? null;
  const hb = report ? recomputeMonitoringHeartbeat(report, nowMs) : null;

  const botMeta =
    report?.state && BOT_STATE_META[report.state]
      ? BOT_STATE_META[report.state]
      : { label: "BELUM ADA DATA", tone: "neutral" as BadgeTone };

  const hbMeta = hb
    ? formatHeartbeatBadge(hb.state, hb.futureSkew)
    : { label: "BELUM ADA DATA", tone: "neutral" as BadgeTone };

  const tgMeta = telegram
    ? TELEGRAM_STATE_META[telegram.state]
    : { label: "BELUM ADA DATA", tone: "neutral" as BadgeTone };

  return (
    <section
      aria-labelledby="mobile-monitoring-title"
      data-testid="mobile-monitoring-card"
      className="terminal-panel overflow-hidden"
    >
      <div className="terminal-panel-header px-3 py-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <h2
            id="mobile-monitoring-title"
            className="font-mono text-[11px] font-bold uppercase tracking-wider text-amber-400"
          >
            RINGKASAN PEMANTAUAN SELULER
          </h2>
          <StatusBadge tone="paper" label="PAPER ONLY" />
          <StatusBadge tone="neutral" label="BACA-SAJA" />
        </div>
        <Link
          href="/settings#telegram"
          prefetch={false}
          className="inline-flex items-center justify-center min-h-[34px] px-2.5 border border-amber-500/50 bg-[#0d121b] hover:bg-amber-500/15 text-amber-300 font-mono text-[10px] font-bold uppercase tracking-wider whitespace-nowrap transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400"
        >
          ATUR TELEGRAM
        </Link>
      </div>

      <div className="p-3 space-y-2.5">
        {!isOnline && (
          <div
            role="alert"
            data-testid="mobile-monitoring-offline"
            className="p-2.5 border border-red-500/50 bg-red-950/35 font-mono text-[11px] text-red-200 leading-relaxed"
          >
            KONEKSI TERPUTUS — DATA PEMANTAUAN DIJEDA. Status lama tidak dianggap sehat saat offline.
          </div>
        )}

        {sessionState === "unauthenticated" ? (
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5 p-2.5 bg-[#070a0f] border border-[#1a2230]">
            <p className="font-sans text-xs text-[#9fb0c7] leading-relaxed">
              Sesi tamu aktif. Masuk ke akun Asteria untuk melihat ringkasan bot paper dan status tautan
              Telegram pribadi.
            </p>
            <Link
              href="/login"
              prefetch={false}
              className="inline-flex items-center justify-center min-h-[36px] px-3 bg-amber-500 text-[#05070a] hover:bg-amber-400 font-mono text-[10px] font-bold uppercase tracking-wider shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300"
            >
              LOGIN
            </Link>
          </div>
        ) : sessionState === "expired" ? (
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5 p-2.5 bg-amber-950/25 border border-amber-500/45">
            <p className="font-sans text-xs text-amber-200 leading-relaxed">
              Sesi akun telah berakhir. Data pemantauan privat telah dikosongkan demi keamanan.
            </p>
            <Link
              href="/login"
              prefetch={false}
              className="inline-flex items-center justify-center min-h-[36px] px-3 bg-amber-500 text-[#05070a] hover:bg-amber-400 font-mono text-[10px] font-bold uppercase tracking-wider shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300"
            >
              LOGIN ULANG
            </Link>
          </div>
        ) : !isOnline ? (
          <p className="font-sans text-xs text-[#8b9bb4]">
            Menunggu koneksi kembali sebelum meminta ulang status dari server.
          </p>
        ) : sessionState === "loading" || monitoringPhase === "loading" || monitoringPhase === "idle" ? (
          <div
            data-testid="mobile-monitoring-loading"
            className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2"
            aria-live="polite"
          >
            {Array.from({ length: 6 }).map((_, idx) => (
              <div key={idx} className="h-16 bg-[#070a0f] border border-[#18202c] animate-pulse" />
            ))}
          </div>
        ) : monitoringPhase === "unavailable" ? (
          <div
            data-testid="mobile-monitoring-unavailable"
            className="p-2.5 bg-[#070a0f] border border-[#1a2230] font-sans text-xs text-[#8b9bb4] leading-relaxed"
          >
            Ringkasan pemantauan M8 belum tersedia pada server aktif (endpoint{" "}
            <code className="font-mono text-[#a7b7ce]">/api/v1/monitoring/status</code> belum aktif).
          </div>
        ) : monitoringPhase === "error" || !report || !telegram ? (
          <div
            role="alert"
            data-testid="mobile-monitoring-error"
            className="p-2.5 border border-red-500/45 bg-red-950/30 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5"
          >
            <div className="space-y-0.5 min-w-0">
              <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-red-300">
                GAGAL MEMUAT PEMANTAUAN
              </div>
              <p className="font-sans text-xs text-red-100 leading-relaxed break-words">
                {monitoringError || "Status pemantauan tidak dapat diverifikasi dari server."}
              </p>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => void onRetry()}
              disabled={isRefreshing || !isOnline}
              className="shrink-0 self-start sm:self-center"
            >
              COBA LAGI
            </Button>
          </div>
        ) : (
          <>
            {/* Status summary badges */}
            <div className="flex flex-wrap items-center gap-1.5" aria-live="polite">
              <StatusBadge tone={botMeta.tone} label={`BOT: ${botMeta.label}`} />
              <StatusBadge
                tone={report.mode ? "neutral" : "neutral"}
                label={`MODE: ${report.mode ? report.mode.toUpperCase() : "BELUM ADA DATA"}`}
              />
              <StatusBadge tone={hbMeta.tone} label={hbMeta.label} pulse={hb?.state === "fresh"} />
              {report.state === "degraded" && hb?.state === "fresh" && (
                <StatusBadge tone="degraded" label="DEGRADED MESKI HEARTBEAT FRESH" />
              )}
            </div>

            {/* Responsive 2/3/6-col telemetry grid */}
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 font-mono tabular-nums">
              <div className="p-2 bg-[#070a0f] border border-[#1a2230] min-w-0">
                <div className="text-[10px] text-[#7c8da6] uppercase truncate">Worker Otomasi</div>
                <div className="mt-1 text-xs font-bold text-[#e6edf3] break-words">
                  {report.state ? report.state.toUpperCase() : "BELUM ADA DATA"}
                </div>
                <div className="text-[10px] text-[#697991] truncate">
                  Mode: {report.mode ? report.mode.toUpperCase() : "—"}
                </div>
              </div>

              <div className="p-2 bg-[#070a0f] border border-[#1a2230] min-w-0">
                <div className="text-[10px] text-[#7c8da6] uppercase truncate">Heartbeat Worker</div>
                <div
                  className={`mt-1 text-xs font-bold break-words ${
                    hb?.state === "fresh"
                      ? "text-emerald-300"
                      : hb?.state === "stale"
                        ? "text-amber-300"
                        : "text-[#c8d4e3]"
                  }`}
                >
                  {hb?.state === "fresh"
                    ? "FRESH"
                    : hb?.state === "stale"
                      ? "STALE"
                      : hb?.state === "waiting"
                        ? "MENUNGGU"
                        : "NONAKTIF"}
                </div>
                <div className="text-[10px] text-[#697991] leading-snug break-words">
                  {hb?.ageMs !== null && hb?.ageMs !== undefined
                    ? hb.futureSkew
                      ? "Waktu perangkat tertinggal"
                      : formatRelativeAge(hb.ageMs)
                    : report.heartbeat_at
                      ? formatUtcTimestamp(report.heartbeat_at)
                      : "Belum tercatat"}
                  {report.stale_after_seconds ? ` · ambang ${report.stale_after_seconds}d` : ""}
                </div>
              </div>

              <div className="p-2 bg-[#070a0f] border border-[#1a2230] min-w-0">
                <div className="text-[10px] text-[#7c8da6] uppercase truncate">Waktu Proyeksi</div>
                <div className="mt-1 text-[11px] font-bold text-[#e6edf3] break-words">
                  {formatUtcTimestamp(report.as_of)}
                </div>
                <div className="text-[10px] text-[#697991] leading-snug">as_of server (bukan heartbeat)</div>
              </div>

              <div className="p-2 bg-[#070a0f] border border-[#1a2230] min-w-0">
                <div className="text-[10px] text-[#7c8da6] uppercase truncate">Kill Switch</div>
                <div
                  className={`mt-1 text-xs font-bold break-words ${
                    report.kill_switch_active === true
                      ? "text-red-300"
                      : report.kill_switch_active === false
                        ? "text-emerald-300"
                        : "text-[#8b9bb4]"
                  }`}
                >
                  {report.kill_switch_active === true
                    ? "AKTIF"
                    : report.kill_switch_active === false
                      ? "NONAKTIF"
                      : "BELUM ADA"}
                </div>
                <div className="text-[10px] text-[#697991] leading-snug">
                  {report.kill_switch_active === true ? "Entri baru diblokir" : "Pengaman akun"}
                </div>
              </div>

              <div className="p-2 bg-[#070a0f] border border-[#1a2230] min-w-0">
                <div className="text-[10px] text-[#7c8da6] uppercase truncate">Emergency Stop</div>
                <div
                  className={`mt-1 text-xs font-bold break-words ${
                    report.emergency_stop === true
                      ? "text-red-300"
                      : report.emergency_stop === false
                        ? "text-emerald-300"
                        : "text-[#8b9bb4]"
                  }`}
                >
                  {report.emergency_stop === true
                    ? "PERLU ACK"
                    : report.emergency_stop === false
                      ? "TIDAK AKTIF"
                      : "BELUM ADA"}
                </div>
                <div className="text-[10px] text-[#697991] leading-snug">
                  {report.emergency_stop === true ? "Konfirmasi ulang di C3" : "Status darurat"}
                </div>
              </div>

              <div className="p-2 bg-[#070a0f] border border-[#1a2230] min-w-0">
                <div className="text-[10px] text-[#7c8da6] uppercase truncate">Posisi Terbuka</div>
                <div
                  data-testid="mobile-monitoring-open-positions"
                  className="mt-1 text-xs font-bold text-[#e6edf3] break-words"
                >
                  {report.open_positions === null ? "Belum ada akun" : String(report.open_positions)}
                </div>
                <div className="text-[10px] text-[#697991] leading-snug">
                  {report.open_positions === null
                    ? "Akun paper belum ada"
                    : report.open_positions === 0
                      ? "Akun aktif tanpa posisi"
                      : "Posisi paper terbuka"}
                </div>
              </div>
            </div>

            {/* Separate Telegram Worker Strip (explicitly decoupled from automation worker) */}
            <div
              data-testid="mobile-monitoring-telegram-strip"
              className="p-2.5 bg-[#070a0f] border border-[#1f2a3a] flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
            >
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-[#9fb0c7]">
                    WORKER TELEGRAM (TERPISAH)
                  </span>
                  <StatusBadge
                    tone={telegram.available ? "healthy" : "degraded"}
                    label={telegram.available ? "WORKER TELEGRAM SIAP" : "WORKER TELEGRAM BELUM SIAP"}
                  />
                  <StatusBadge tone={tgMeta.tone} label={tgMeta.label} />
                  {telegram.state === "linked" && (
                    <StatusBadge
                      tone={telegram.notifications ? "healthy" : "neutral"}
                      label={telegram.notifications ? "NOTIFIKASI: AKTIF" : "NOTIFIKASI: MATI"}
                    />
                  )}
                  {telegram.delivery_failed && <StatusBadge tone="error" label="GANGGUAN PENGIRIMAN" />}
                </div>
                <p className="font-sans text-[11px] text-[#8b9bb4] leading-snug">
                  {!telegram.available
                    ? "Worker Telegram tidak sedang melakukan polling (terpisah dari worker otomasi). Laporan /status tidak akan terjawab hingga worker aktif."
                    : telegram.delivery_failed
                      ? "Pengiriman laporan terakhir gagal. Periksa chat pribadi atau cabut tautan di Pengaturan."
                      : telegram.state === "linked"
                        ? telegram.notifications
                          ? "Notifikasi perubahan status aktif (opt-in). Laporan manual tetap tersedia lewat /status."
                          : "Notifikasi otomatis mati (default). Laporan manual tetap dapat diminta lewat /status."
                        : "Hubungkan chat pribadi Telegram dari menu Pengaturan untuk membaca laporan status paper."}
                </p>
              </div>
              <span className="font-mono text-[10px] text-[#697991] shrink-0">
                Kontrol bot tetap di panel C3 di bawah
              </span>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
