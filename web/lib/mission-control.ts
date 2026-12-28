import type {
  AutomationEventItem,
  AutomationLastDecision,
  AutomationStatusResponse,
  HealthResponse,
  MarketQuote,
  ReadyResponse,
} from "@/lib/api";

export const MISSION_CONTROL_POLL_MS = 15_000;
export const SNAPSHOT_STALE_THRESHOLD_MS = 90_000;
export const SNAPSHOT_FUTURE_SKEW_MS = 30_000;
export const AUTOMATION_EVENTS_PAGE_LIMIT = 20;

export type ProbePhase = "loading" | "ready" | "error";
export type AutomationPhase = "idle" | "loading" | "ready" | "unavailable" | "error";
export type FreshnessState = "loading" | "fresh" | "stale" | "empty" | "error";
export type HeartbeatState = "fresh" | "stale" | "unavailable";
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

export interface HeartbeatFreshnessSummary {
  state: HeartbeatState;
  isStale: boolean;
  label: string;
  heartbeatAtUtc: string | null;
  ageMs: number | null;
  thresholdSeconds: number | null;
}

export interface BudgetMeterSummary {
  pct: number | null;
  rawPct: number | null;
  tone: BadgeTone;
  statusLabel: string;
  limitReached: boolean;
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
    detail: "Memulai siklus evaluasi candle tertutup (menunggu API C3/G3).",
  },
  {
    id: "pause",
    label: "PAUSE BOT",
    intent: "neutral",
    detail: "Menjeda entri baru sambil memantau posisi terbuka (menunggu API C3/G3).",
  },
  {
    id: "resume",
    label: "RESUME BOT",
    intent: "neutral",
    detail: "Melanjutkan evaluasi setelah data segar terverifikasi (menunggu API C3/G3).",
  },
  {
    id: "emergency_stop",
    label: "EMERGENCY STOP",
    intent: "danger",
    detail: "Menghentikan seluruh entri otomatis secara darurat (menunggu API C3/G3).",
  },
] as const;

const REASON_LABELS: Record<string, string> = {
  never_started: "Bot belum pernah dijalankan pada akun ini",
  user_paused: "Dijeda secara manual oleh pengguna — tidak membuka posisi baru",
  paused_by_user: "Dijeda secara manual oleh pengguna — tidak membuka posisi baru",
  user_stopped: "Dihentikan oleh pengguna",
  emergency_stop: "Dihentikan melalui Emergency Stop — konfirmasi eksplisit diperlukan sebelum mulai kembali",
  waiting_for_market: "Menunggu snapshot pasar dari ingestor — periksa koneksi dan proses ingestor",
  stale_market_data: "Snapshot pasar di luar jendela 0–120 detik — periksa koneksi dan ingestor",
  stale_data: "Snapshot pasar kedaluwarsa — entri baru diblokir",
  invalid_market_data:
    "Data snapshot pasar tidak valid — entri diblokir, periksa waktu UTC dan riwayat harga",
  incomplete_closed_candles:
    "Candle tertutup belum cukup atau terlambat — entri diblokir, periksa waktu UTC dan riwayat harga",
  invalid_closed_candles:
    "Candle tertutup tidak valid atau berlubang — entri diblokir, periksa waktu UTC dan riwayat harga",
  db_unavailable: "Database tidak tersedia — mutasi saldo diblokir",
  kill_switch_active: "Kill-switch akun aktif — entri baru diblokir",
  risk_limit_reached: "Batas risiko tercapai — entri baru diblokir",
  ai_budget_exhausted: "Kuota anggaran AI habis — panggilan AI ditahan",
  running: "Worker aktif mengevaluasi candle tertutup",
  healthy: "Worker berjalan normal",
};

const MARKET_BLOCKED_REASONS = new Set([
  "waiting_for_market",
  "stale_market_data",
  "stale_data",
  "invalid_market_data",
  "incomplete_closed_candles",
  "invalid_closed_candles",
]);

export type BotOperationalKind =
  | "healthy_running"
  | "running_hold"
  | "awaiting_heartbeat"
  | "heartbeat_stale"
  | "waiting_market"
  | "invalid_market"
  | "paused"
  | "degraded"
  | "stopped_emergency"
  | "stopped";

export interface BotOperationalStatus {
  kind: BotOperationalKind;
  tone: BadgeTone;
  badgeLabel: string;
  headline: string;
  detail: string;
  isHealthy: boolean;
}

/**
 * Classifies bot operational health from `state`, `reason`, `heartbeat_at`,
 * `stale_after_seconds`, and `last_decision`. Never declares the bot healthy
 * solely because `state === "running"`.
 */
export function classifyBotOperationalStatus(
  status: AutomationStatusResponse | null,
  heartbeat: HeartbeatFreshnessSummary,
): BotOperationalStatus | null {
  if (!status) return null;
  const state = (status.state || "").trim().toLowerCase();
  const reason = (status.reason || "").trim().toLowerCase();
  const lastDecision =
    status.last_decision && typeof status.last_decision === "object" ? status.last_decision : null;
  const lastOutcome = (lastDecision?.outcome || lastDecision?.signal || "").trim().toUpperCase();

  if (state === "stopped") {
    if (reason === "emergency_stop") {
      return {
        kind: "stopped_emergency",
        tone: "error",
        badgeLabel: "EMERGENCY STOP",
        headline: "Bot berhenti darurat — entri otomatis diblokir",
        detail:
          "Emergency Stop tidak melikuidasi posisi terbuka. Periksa penyebabnya dan centang konfirmasi eksplisit sebelum memulai kembali.",
        isHealthy: false,
      };
    }
    return {
      kind: "stopped",
      tone: "neutral",
      badgeLabel: "BERHENTI",
      headline: "Bot tidak aktif",
      detail: formatAutomationReason(status.reason).summary,
      isHealthy: false,
    };
  }

  if (state === "paused") {
    return {
      kind: "paused",
      tone: "degraded",
      badgeLabel: "DIJEDA",
      headline: "Bot dijeda — tidak membuka posisi baru",
      detail: heartbeat.isStale
        ? "Bot dijeda dan heartbeat worker melewati ambang kedaluwarsa. Pemantauan SL/TP tetap memerlukan ingestor aktif."
        : "Entri baru dihentikan sementara. Gunakan Resume setelah data pasar segar terverifikasi.",
      isHealthy: false,
    };
  }

  if (state === "degraded") {
    return {
      kind: "degraded",
      tone: "error",
      badgeLabel: "TERDEGRADASI",
      headline: "Bot terdegradasi — tidak membuka posisi baru",
      detail: `${formatAutomationReason(status.reason).summary}. Untuk keluar dari degraded: gunakan Pause, tunggu data segar, lalu Resume.`,
      isHealthy: false,
    };
  }

  if (state === "running") {
    if (!status.heartbeat_at) {
      return {
        kind: "awaiting_heartbeat",
        tone: "degraded",
        badgeLabel: "MENUNGGU HEARTBEAT",
        headline: "Perintah Start/Resume diterima — worker belum memberi heartbeat",
        detail:
          "Tunggu proses runner mengirim heartbeat pertama. Bila tetap kosong, periksa proses automation_runner dan kesamaan database.",
        isHealthy: false,
      };
    }

    if (heartbeat.isStale) {
      return {
        kind: "heartbeat_stale",
        tone: "degraded",
        badgeLabel: "HEARTBEAT STALE",
        headline: "Worker belum memberi kabar (heartbeat kedaluwarsa)",
        detail: `Heartbeat terakhir ${formatRelativeAge(heartbeat.ageMs)} melewati ambang server ${heartbeat.thresholdSeconds ?? status.stale_after_seconds} detik. State server tetap RUNNING.`,
        isHealthy: false,
      };
    }

    if (reason === "waiting_for_market" || reason === "stale_market_data" || reason === "stale_data") {
      return {
        kind: "waiting_market",
        tone: "degraded",
        badgeLabel: "DATA PASAR BELUM SIAP",
        headline: "Worker aktif, tetapi data pasar belum siap atau kedaluwarsa",
        detail: formatAutomationReason(status.reason).summary,
        isHealthy: false,
      };
    }

    if (
      reason === "invalid_market_data" ||
      reason === "incomplete_closed_candles" ||
      reason === "invalid_closed_candles"
    ) {
      return {
        kind: "invalid_market",
        tone: "error",
        badgeLabel: "DATA CANDLE TIDAK VALID",
        headline: "Entri diblokir karena data pasar atau candle tertutup tidak valid",
        detail: formatAutomationReason(status.reason).summary,
        isHealthy: false,
      };
    }

    if (lastOutcome === "HOLD") {
      return {
        kind: "running_hold",
        tone: "healthy",
        badgeLabel: "AKTIF · HOLD SAH",
        headline: "Worker sehat — keputusan terakhir HOLD (sah)",
        detail:
          "HOLD adalah keputusan deterministik yang sah ketika syarat sinyal tidak terpenuhi. Heartbeat bisa lebih baru daripada waktu keputusan.",
        isHealthy: true,
      };
    }

    return {
      kind: "healthy_running",
      tone: "healthy",
      badgeLabel: "WORKER SEHAT",
      headline: "Worker aktif dengan heartbeat segar",
      detail:
        "Evaluasi berjalan satu kali per candle tertutup. Waktu keputusan dan waktu tutup candle ditampilkan terpisah.",
      isHealthy: true,
    };
  }

  return {
    kind: "stopped",
    tone: "neutral",
    badgeLabel: state.toUpperCase() || "UNKNOWN",
    headline: `Status server: ${status.state}`,
    detail: formatAutomationReason(status.reason).summary,
    isHealthy: false,
  };
}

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

/**
 * Evaluates worker heartbeat staleness strictly from the server-supplied
 * `stale_after_seconds` threshold without ever mutating or overriding `state`.
 */
export function evaluateHeartbeatFreshness(
  status: AutomationStatusResponse | null,
  nowMs: number | null,
): HeartbeatFreshnessSummary {
  if (!status) {
    return {
      state: "unavailable",
      isStale: false,
      label: "BELUM TERSEDIA",
      heartbeatAtUtc: null,
      ageMs: null,
      thresholdSeconds: null,
    };
  }

  const thresholdSeconds =
    Number.isFinite(status.stale_after_seconds) && status.stale_after_seconds > 0
      ? status.stale_after_seconds
      : null;

  const hbMs = parseUtcMs(status.heartbeat_at);
  if (hbMs === null || thresholdSeconds === null) {
    return {
      state: "unavailable",
      isStale: false,
      label: "BELUM ADA HEARTBEAT",
      heartbeatAtUtc: status.heartbeat_at,
      ageMs: null,
      thresholdSeconds,
    };
  }

  const referenceMs = nowMs ?? Date.now();
  const ageMs = referenceMs - hbMs;
  const thresholdMs = thresholdSeconds * 1000;
  const isStale = ageMs > thresholdMs || ageMs < -SNAPSHOT_FUTURE_SKEW_MS;

  return {
    state: isStale ? "stale" : "fresh",
    isStale,
    label: isStale ? "HEARTBEAT STALE" : "HEARTBEAT SEGAR",
    heartbeatAtUtc: status.heartbeat_at,
    ageMs,
    thresholdSeconds,
  };
}

/**
 * Deduplicates automation events strictly by `id` and sorts newest first.
 */
export function mergeAutomationEvents(
  existing: readonly AutomationEventItem[],
  incoming: readonly AutomationEventItem[],
): AutomationEventItem[] {
  const byId = new Map<string, AutomationEventItem>();
  for (const item of existing) {
    const key = item.id?.trim();
    if (!key) continue;
    byId.set(key, item);
  }
  for (const item of incoming) {
    const key = item.id?.trim();
    if (!key) continue;
    byId.set(key, item);
  }
  return Array.from(byId.values()).sort((a, b) => {
    const aMs = parseUtcMs(a.occurred_at) ?? -Infinity;
    const bMs = parseUtcMs(b.occurred_at) ?? -Infinity;
    if (bMs !== aMs) return bMs - aMs;
    return b.id.localeCompare(a.id);
  });
}

export function formatCurrencyAmount(amount: number | null | undefined, currency: string): string {
  if (amount === null || amount === undefined || !Number.isFinite(amount)) return "—";
  const code = (currency || "USD").trim().toUpperCase();
  const abs = Math.abs(amount);
  const digits = code === "IDR" || code === "JPY" ? 0 : abs > 0 && abs < 0.01 ? 4 : 2;
  const sign = amount < 0 ? "-" : "";
  const formatted = abs.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  if (code === "USD") return `${sign}$${formatted}`;
  if (code === "EUR") return `${sign}€${formatted}`;
  return `${sign}${code} ${formatted}`;
}

export function evaluateBudgetMeter(spent: number, limit: number | null): BudgetMeterSummary {
  if (limit === null || !Number.isFinite(limit) || limit < 0 || !Number.isFinite(spent)) {
    return {
      pct: null,
      rawPct: null,
      tone: "neutral",
      statusLabel: "TANPA BATAS",
      limitReached: false,
    };
  }
  if (limit === 0) {
    return {
      pct: 100,
      rawPct: null,
      tone: "error",
      statusLabel: "BATAS NOL (DIBLOKIR)",
      limitReached: true,
    };
  }
  const rawPct = (Math.max(0, spent) / limit) * 100;
  const pct = Math.min(100, Math.max(0, rawPct));
  if (rawPct >= 100) {
    return {
      pct,
      rawPct,
      tone: "error",
      statusLabel: "BATAS TERCAPAI",
      limitReached: true,
    };
  }
  if (rawPct >= 80) {
    return {
      pct,
      rawPct,
      tone: "degraded",
      statusLabel: "MENDEKATI BATAS",
      limitReached: false,
    };
  }
  return {
    pct,
    rawPct,
    tone: "healthy",
    statusLabel: "AMAN",
    limitReached: false,
  };
}

export function formatBotServerState(state: string): { label: string; tone: BadgeTone } {
  const key = state.trim().toLowerCase();
  switch (key) {
    case "running":
      return { label: "RUNNING", tone: "healthy" };
    case "paused":
      return { label: "PAUSED", tone: "degraded" };
    case "degraded":
      return { label: "DEGRADED", tone: "error" };
    case "stopped":
      return { label: "STOPPED", tone: "neutral" };
    default:
      return { label: (state || "UNKNOWN").toUpperCase(), tone: "neutral" };
  }
}

export function formatAutomationReason(reason: string | null | undefined): {
  summary: string;
  rawCode: string | null;
} {
  const trimmed = (reason || "").trim();
  if (!trimmed) {
    return { summary: "Tidak ada alasan khusus yang dilaporkan server.", rawCode: null };
  }
  const normalized = trimmed.toLowerCase();
  const mapped = REASON_LABELS[normalized];
  if (mapped) {
    return { summary: mapped, rawCode: trimmed };
  }
  return { summary: trimmed, rawCode: null };
}

export function formatAutomationStrategy(strategy: AutomationStatusResponse["strategy"]): string {
  if (!strategy) return "Belum dikonfigurasi";
  if (typeof strategy === "string") return strategy;
  const parts = [strategy.name];
  if (strategy.version) parts.push(`v${strategy.version}`);
  if (strategy.symbol) parts.push(strategy.symbol.toUpperCase());
  if (strategy.timeframe) parts.push(strategy.timeframe);
  return parts.join(" · ");
}

export function formatLastDecisionSummary(lastDecision: AutomationLastDecision | string | null): {
  timestampUtc: string;
  candleCloseUtc: string;
  detail: string;
  decisionId: string | null;
  outcome: string | null;
} {
  if (!lastDecision) {
    return {
      timestampUtc: "—",
      candleCloseUtc: "—",
      detail: "Belum ada keputusan tercatat pada akun ini.",
      decisionId: null,
      outcome: null,
    };
  }
  if (typeof lastDecision === "string") {
    const parsed = parseUtcMs(lastDecision);
    if (parsed !== null) {
      return {
        timestampUtc: formatUtcTimestamp(lastDecision),
        candleCloseUtc: "—",
        detail: `Keputusan terakhir pada ${formatUtcTimestamp(lastDecision)}.`,
        decisionId: null,
        outcome: null,
      };
    }
    return {
      timestampUtc: "—",
      candleCloseUtc: "—",
      detail: lastDecision,
      decisionId: null,
      outcome: null,
    };
  }
  const decidedIso =
    lastDecision.occurred_at ?? lastDecision.decided_at ?? lastDecision.candle_close_at ?? null;
  const tsFormatted = formatUtcTimestamp(decidedIso);
  const candleCloseFormatted = formatUtcTimestamp(lastDecision.candle_close_at ?? null);
  const parts: string[] = [];
  if (lastDecision.symbol) parts.push(lastDecision.symbol.toUpperCase());
  const actionOrSignal = lastDecision.signal ?? lastDecision.action ?? lastDecision.outcome;
  if (actionOrSignal) parts.push(actionOrSignal.toUpperCase());
  if (lastDecision.reason) parts.push(lastDecision.reason);
  const resolvedOutcome =
    (lastDecision.outcome ?? lastDecision.signal ?? lastDecision.action ?? null)?.trim().toUpperCase() ||
    null;
  return {
    timestampUtc: tsFormatted,
    candleCloseUtc: candleCloseFormatted,
    detail:
      parts.length > 0
        ? parts.join(" · ")
        : tsFormatted !== "—"
          ? `Keputusan terakhir tercatat pada ${tsFormatted}.`
          : "Keputusan tercatat tanpa ringkasan tambahan.",
    decisionId: lastDecision.decision_id ?? lastDecision.id ?? null,
    outcome: resolvedOutcome,
  };
}

export function formatEventKind(kind: string): { label: string; tone: BadgeTone } {
  const key = kind.trim().toLowerCase();
  if (key.includes("order") || key.includes("filled") || key.includes("executed")) {
    return { label: kind.replace(/_/g, " ").toUpperCase(), tone: "healthy" };
  }
  if (key.includes("emergency") || key.includes("error") || key.includes("degraded")) {
    return { label: kind.replace(/_/g, " ").toUpperCase(), tone: "error" };
  }
  if (key.includes("reject") || key.includes("stale") || key.includes("pause") || key.includes("budget")) {
    return { label: kind.replace(/_/g, " ").toUpperCase(), tone: "degraded" };
  }
  if (key.includes("observ") || key.includes("decision") || key.includes("hold")) {
    return { label: kind.replace(/_/g, " ").toUpperCase(), tone: "loading" };
  }
  return { label: (kind || "EVENT").replace(/_/g, " ").toUpperCase(), tone: "neutral" };
}

export function deriveOverallPosture(params: {
  isOnline: boolean;
  healthPhase: ProbePhase;
  health: HealthResponse | null;
  readyPhase: ProbePhase;
  ready: ReadyResponse | null;
  freshness: MarketFreshnessSummary;
  automationPhase?: AutomationPhase;
  automationStatus?: AutomationStatusResponse | null;
  heartbeat?: HeartbeatFreshnessSummary;
}): OverallPosture {
  const {
    isOnline,
    healthPhase,
    health,
    readyPhase,
    ready,
    freshness,
    automationPhase,
    automationStatus,
    heartbeat,
  } = params;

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

  if (automationPhase === "ready" && automationStatus) {
    const botState = automationStatus.state.toLowerCase();
    const botReason = (automationStatus.reason || "").trim().toLowerCase();
    if (botState === "running" && !automationStatus.heartbeat_at) {
      return {
        level: "degraded",
        tone: "degraded",
        label: "MENUNGGU HEARTBEAT",
        summary: "Perintah Start/Resume diterima server, tetapi worker belum mengirim heartbeat pertama.",
      };
    }
    if (heartbeat?.isStale) {
      return {
        level: "degraded",
        tone: "degraded",
        label: "HEARTBEAT STALE",
        summary: `Heartbeat worker melewati ambang ${heartbeat.thresholdSeconds} detik (state server tetap ${automationStatus.state.toUpperCase()}).`,
      };
    }
    if (botState === "running" && MARKET_BLOCKED_REASONS.has(botReason)) {
      return {
        level: "degraded",
        tone: "degraded",
        label: "DATA PASAR BELUM SIAP",
        summary: formatAutomationReason(automationStatus.reason).summary,
      };
    }
    if (botState === "degraded") {
      return {
        level: "degraded",
        tone: "degraded",
        label: "BOT TERDEGRADASI",
        summary: formatAutomationReason(automationStatus.reason).summary,
      };
    }
  }

  return {
    level: "healthy",
    tone: "healthy",
    label: "OPERASIONAL",
    summary: "API sehat, database siap, dan snapshot pasar segar dalam mode paper-only.",
  };
}
