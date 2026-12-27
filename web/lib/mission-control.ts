import type { HealthResponse, MarketQuote, ReadyResponse } from "@/lib/api";

export const MISSION_CONTROL_POLL_MS = 15_000;
export const SNAPSHOT_STALE_THRESHOLD_MS = 90_000;
export const SNAPSHOT_FUTURE_SKEW_MS = 30_000;

export type ProbePhase = "loading" | "ready" | "error";
export type FreshnessState = "loading" | "fresh" | "stale" | "empty" | "error";
export type PostureLevel = "loading" | "healthy" | "degraded" | "error";
export type SessionAccessState = "loading" | "authenticated" | "unauthenticated" | "expired";
export type BadgeTone = "healthy" | "degraded" | "error" | "neutral" | "loading" | "paper";

export interface SymbolFreshnessItem {
  symbol: string;
  markPrice: number;
  fundingAprPct: number | null;
  openInterestUsd: number;
  regime1h: string | null;
  recordedAtUtc: string | null;
  ageMs: number | null;
  status: "fresh" | "stale" | "unknown";
}

export interface MarketFreshnessSummary {
  state: FreshnessState;
  label: string;
  latestRecordedAtUtc: string | null;
  latestAgeMs: number | null;
  symbolCount: number;
  freshSymbolCount: number;
  staleSymbolCount: number;
  items: SymbolFreshnessItem[];
}

export interface OverallPosture {
  level: PostureLevel;
  tone: BadgeTone;
  label: string;
  summary: string;
}

export interface DisabledBotCommand {
  id: "start" | "pause" | "resume" | "emergency_stop";
  label: string;
  intent: "primary" | "neutral" | "danger";
  detail: string;
}

export const DISABLED_BOT_COMMANDS_G1: readonly DisabledBotCommand[] = [
  {
    id: "start",
    label: "START BOT",
    intent: "primary",
    detail: "Memulai siklus evaluasi candle tertutup (menunggu API C3).",
  },
  {
    id: "pause",
    label: "PAUSE BOT",
    intent: "neutral",
    detail: "Menjeda entri baru sambil memantau posisi terbuka (menunggu API C3).",
  },
  {
    id: "resume",
    label: "RESUME BOT",
    intent: "neutral",
    detail: "Melanjutkan evaluasi setelah data segar terverifikasi (menunggu API C3).",
  },
  {
    id: "emergency_stop",
    label: "EMERGENCY STOP",
    intent: "danger",
    detail: "Menghentikan seluruh entri otomatis secara darurat (menunggu API C3).",
  },
] as const;

export function parseUtcMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const parsed = Date.parse(iso);
  return Number.isFinite(parsed) ? parsed : null;
}

export function formatUtcTimestamp(iso: string | null | undefined): string {
  const ms = parseUtcMs(iso);
  if (ms === null) return "—";
  return new Date(ms).toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function formatRelativeAge(ageMs: number | null): string {
  if (ageMs === null || !Number.isFinite(ageMs)) return "—";
  if (ageMs < -SNAPSHOT_FUTURE_SKEW_MS) return "Selisih jam perangkat";
  const clampedSec = Math.max(0, Math.floor(ageMs / 1000));
  if (clampedSec < 60) return `${clampedSec} dtk lalu`;
  const mins = Math.floor(clampedSec / 60);
  const remSec = clampedSec % 60;
  if (mins < 60) return remSec > 0 ? `${mins} mnt ${remSec} dtk lalu` : `${mins} mnt lalu`;
  const hours = Math.floor(mins / 60);
  const remMin = mins % 60;
  if (hours < 24) return remMin > 0 ? `${hours} jam ${remMin} mnt lalu` : `${hours} jam lalu`;
  const days = Math.floor(hours / 24);
  return `${days} hari lalu`;
}

export function evaluateMarketFreshness(
  markets: Record<string, MarketQuote> | null,
  nowMs: number | null,
  phase: ProbePhase,
): MarketFreshnessSummary {
  if (phase === "loading") {
    return {
      state: "loading",
      label: "MEMUAT",
      latestRecordedAtUtc: null,
      latestAgeMs: null,
      symbolCount: 0,
      freshSymbolCount: 0,
      staleSymbolCount: 0,
      items: [],
    };
  }

  if (phase === "error" || markets === null) {
    return {
      state: "error",
      label: "GAGAL",
      latestRecordedAtUtc: null,
      latestAgeMs: null,
      symbolCount: 0,
      freshSymbolCount: 0,
      staleSymbolCount: 0,
      items: [],
    };
  }

  const quotes = Object.values(markets);
  if (quotes.length === 0) {
    return {
      state: "empty",
      label: "KOSONG",
      latestRecordedAtUtc: null,
      latestAgeMs: null,
      symbolCount: 0,
      freshSymbolCount: 0,
      staleSymbolCount: 0,
      items: [],
    };
  }

  const referenceMs = nowMs ?? Date.now();
  let latestMs: number | null = null;
  let latestIso: string | null = null;
  let freshCount = 0;
  let staleCount = 0;

  const items: SymbolFreshnessItem[] = quotes
    .map((quote): SymbolFreshnessItem => {
      const recordedMs = parseUtcMs(quote.recorded_at_utc);
      const ageMs = recordedMs !== null ? referenceMs - recordedMs : null;
      let status: SymbolFreshnessItem["status"] = "unknown";
      if (ageMs !== null) {
        if (ageMs >= -SNAPSHOT_FUTURE_SKEW_MS && ageMs <= SNAPSHOT_STALE_THRESHOLD_MS) {
          status = "fresh";
          freshCount += 1;
        } else {
          status = "stale";
          staleCount += 1;
        }
      } else {
        staleCount += 1;
      }

      if (recordedMs !== null && (latestMs === null || recordedMs > latestMs)) {
        latestMs = recordedMs;
        latestIso = quote.recorded_at_utc ?? null;
      }

      const apr = Number.isFinite(quote.funding_rate_hourly)
        ? quote.funding_rate_hourly * 24 * 365 * 100
        : null;

      return {
        symbol: quote.symbol.toUpperCase(),
        markPrice: quote.mark_price,
        fundingAprPct: apr,
        openInterestUsd: quote.open_interest_usd,
        regime1h: quote.regime_1h ?? null,
        recordedAtUtc: quote.recorded_at_utc ?? null,
        ageMs,
        status,
      };
    })
    .sort((a, b) => a.symbol.localeCompare(b.symbol));

  const latestAgeMs = latestMs !== null ? referenceMs - latestMs : null;
  const isFresh =
    latestAgeMs !== null &&
    latestAgeMs >= -SNAPSHOT_FUTURE_SKEW_MS &&
    latestAgeMs <= SNAPSHOT_STALE_THRESHOLD_MS;

  return {
    state: isFresh ? "fresh" : "stale",
    label: isFresh ? "SEGAR" : "KEDALUWARSA",
    latestRecordedAtUtc: latestIso,
    latestAgeMs,
    symbolCount: items.length,
    freshSymbolCount: freshCount,
    staleSymbolCount: staleCount,
    items,
  };
}

export function deriveOverallPosture(params: {
  isOnline: boolean;
  healthPhase: ProbePhase;
  health: HealthResponse | null;
  readyPhase: ProbePhase;
  ready: ReadyResponse | null;
  freshness: MarketFreshnessSummary;
}): OverallPosture {
  const { isOnline, healthPhase, health, readyPhase, ready, freshness } = params;

  if (!isOnline) {
    return {
      level: "error",
      tone: "error",
      label: "KONEKSI TERPUTUS",
      summary: "Perangkat sedang offline. Penyegaran otomatis menunggu jaringan pulih.",
    };
  }

  if (healthPhase === "loading" && readyPhase === "loading") {
    return {
      level: "loading",
      tone: "loading",
      label: "MEMUAT TELEMETRI",
      summary: "Memeriksa status API, kesiapan database, dan kesegaran snapshot pasar.",
    };
  }

  if (healthPhase === "error" || !health) {
    return {
      level: "error",
      tone: "error",
      label: "API TIDAK TERJANGKAU",
      summary: "Endpoint kesehatan API gagal dijangkau. Periksa layanan backend atau proxy web.",
    };
  }

  const healthOk = health.status === "ok";
  const readyOk = readyPhase === "ready" && ready?.status === "ready";

  if (!healthOk || !readyOk) {
    return {
      level: "degraded",
      tone: "degraded",
      label: "TERDEGRADASI",
      summary: !readyOk
        ? "Kesiapan database belum terverifikasi. Data mungkin belum sinkron."
        : "API merespons dalam kondisi terdegradasi.",
    };
  }

  if (freshness.state === "error") {
    return {
      level: "degraded",
      tone: "degraded",
      label: "SNAPSHOT GAGAL DIMUAT",
      summary: "API dan DB siap, tetapi endpoint snapshot pasar gagal dijangkau.",
    };
  }

  if (freshness.state === "empty") {
    return {
      level: "degraded",
      tone: "degraded",
      label: "MENUNGGU SNAPSHOT",
      summary: "API dan DB siap, tetapi belum ada snapshot pasar tersimpan.",
    };
  }

  if (freshness.state === "stale") {
    return {
      level: "degraded",
      tone: "degraded",
      label: "DATA KEDALUWARSA",
      summary: "API dan DB siap, tetapi snapshot pasar melebihi ambang 90 detik.",
    };
  }

  return {
    level: "healthy",
    tone: "healthy",
    label: "OPERASIONAL",
    summary: "API sehat, database siap, dan snapshot pasar segar dalam mode paper-only.",
  };
}
