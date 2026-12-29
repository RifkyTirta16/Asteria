import { apiRequest } from "./client";

export type MonitoringBotState = "running" | "paused" | "degraded" | "stopped";
export type MonitoringMode = "observe" | "paper";
export type MonitoringHeartbeatState = "waiting" | "fresh" | "stale" | "inactive";
export type TelegramLinkState = "unlinked" | "pending" | "awaiting_confirmation" | "linked";

export interface MonitoringReport {
  paper_only: boolean;
  as_of: string | null;
  state: MonitoringBotState | null;
  mode: MonitoringMode | null;
  heartbeat: MonitoringHeartbeatState;
  heartbeat_at: string | null;
  stale_after_seconds: number | null;
  kill_switch_active: boolean | null;
  emergency_stop: boolean | null;
  open_positions: number | null;
}

export interface TelegramMonitoringInfo {
  state: TelegramLinkState;
  available: boolean;
  expires_at: string | null;
  linked_at: string | null;
  notifications: boolean;
  delivery_failed: boolean;
}

export interface MonitoringStatusResponse {
  report: MonitoringReport;
  telegram: TelegramMonitoringInfo;
}

export interface TelegramPairResponse {
  start_url: string;
  expires_at: string;
}

export interface TelegramConfirmResponse {
  state: "linked";
  notifications: boolean;
}

export interface TelegramPreferencesResponse {
  notifications: boolean;
}

export interface TelegramRevokeResponse {
  state: "unlinked";
}

export interface MonitoringRequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
}

export const MONITORING_REQUEST_TIMEOUT_MS = 12_000;
export const MONITORING_FUTURE_SKEW_MS = 30_000;
export const TELEGRAM_PAIR_POLL_MS = 5_000;

const TELEGRAM_LINK_STATES: ReadonlySet<string> = new Set([
  "unlinked",
  "pending",
  "awaiting_confirmation",
  "linked",
]);

const MONITORING_HEARTBEAT_STATES: ReadonlySet<string> = new Set(["waiting", "fresh", "stale", "inactive"]);

const TELEGRAM_CODE_PATTERN = /^[a-f0-9]{16}$/;
const TELEGRAM_BOT_PATH_PATTERN = /^\/[A-Za-z0-9_]{3,64}$/;

export function isMonitoringStatusResponse(value: unknown): value is MonitoringStatusResponse {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  if (!record.report || typeof record.report !== "object") return false;
  if (!record.telegram || typeof record.telegram !== "object") return false;
  const report = record.report as Record<string, unknown>;
  const telegram = record.telegram as Record<string, unknown>;
  if (typeof report.paper_only !== "boolean") return false;
  if (typeof report.heartbeat !== "string" || !MONITORING_HEARTBEAT_STATES.has(report.heartbeat)) {
    return false;
  }
  if (typeof telegram.state !== "string" || !TELEGRAM_LINK_STATES.has(telegram.state)) {
    return false;
  }
  if (typeof telegram.available !== "boolean") return false;
  return true;
}

/** Validate that a pairing link strictly targets https://t.me/<bot>?start=<token>. */
export function validateTelegramStartUrl(raw: string): string | null {
  if (typeof raw !== "string" || !raw.trim()) return null;
  let parsed: URL;
  try {
    parsed = new URL(raw.trim());
  } catch {
    return null;
  }
  if (parsed.origin !== "https://t.me") return null;
  if (parsed.username || parsed.password || parsed.hash) return null;
  if (!TELEGRAM_BOT_PATH_PATTERN.test(parsed.pathname)) return null;
  const startToken = parsed.searchParams.get("start");
  if (!startToken || startToken.trim().length < 8) return null;
  return parsed.toString();
}

export function normalizeTelegramCode(raw: string): string {
  return raw.trim().toLowerCase();
}

export function isValidTelegramCode(raw: string): boolean {
  return TELEGRAM_CODE_PATTERN.test(normalizeTelegramCode(raw));
}

export interface RecomputedMonitoringHeartbeat {
  state: MonitoringHeartbeatState;
  ageMs: number | null;
  futureSkew: boolean;
}

/**
 * Recompute heartbeat freshness in the browser as wall-clock time advances.
 * Never overrides report.state === "degraded".
 */
export function recomputeMonitoringHeartbeat(
  report: MonitoringReport,
  nowMs: number | null,
): RecomputedMonitoringHeartbeat {
  if (report.state !== "running" && report.state !== "degraded") {
    return {
      state: report.heartbeat === "waiting" ? "waiting" : "inactive",
      ageMs: null,
      futureSkew: false,
    };
  }
  if (!report.heartbeat_at) {
    return {
      state: report.heartbeat === "stale" ? "stale" : "waiting",
      ageMs: null,
      futureSkew: false,
    };
  }
  const hbMs = Date.parse(report.heartbeat_at);
  if (!Number.isFinite(hbMs)) {
    return {
      state: "stale",
      ageMs: null,
      futureSkew: false,
    };
  }
  if (nowMs === null || !Number.isFinite(nowMs)) {
    return {
      state: report.heartbeat,
      ageMs: null,
      futureSkew: false,
    };
  }
  const ageMs = nowMs - hbMs;
  if (ageMs < -MONITORING_FUTURE_SKEW_MS) {
    return {
      state: "stale",
      ageMs,
      futureSkew: true,
    };
  }
  const thresholdSec = report.stale_after_seconds;
  if (thresholdSec === null || !Number.isFinite(thresholdSec) || thresholdSec <= 0) {
    return {
      state: report.heartbeat,
      ageMs,
      futureSkew: false,
    };
  }
  return {
    state: ageMs > thresholdSec * 1000 ? "stale" : "fresh",
    ageMs,
    futureSkew: false,
  };
}

function withMonitoringAbort<T>(
  options: MonitoringRequestOptions,
  execute: (signal: AbortSignal) => Promise<T>,
): Promise<T> {
  const timeoutMs = options.timeoutMs ?? MONITORING_REQUEST_TIMEOUT_MS;
  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => {
    controller.abort(options.signal?.reason);
  };

  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort(options.signal.reason);
    } else {
      options.signal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  const timer = setTimeout(() => {
    timedOut = true;
    const timeoutError = new Error("Permintaan pemantauan melebihi batas waktu.");
    timeoutError.name = "TimeoutError";
    controller.abort(timeoutError);
  }, timeoutMs);

  return execute(controller.signal)
    .catch((err: unknown) => {
      if (timedOut) {
        const timeoutError = new Error("Permintaan pemantauan melebihi batas waktu.");
        timeoutError.name = "TimeoutError";
        throw timeoutError;
      }
      throw err;
    })
    .finally(() => {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", onExternalAbort);
    });
}

export function apiMonitoringStatus(
  options: MonitoringRequestOptions = {},
): Promise<MonitoringStatusResponse> {
  return withMonitoringAbort(options, (signal) =>
    apiRequest<MonitoringStatusResponse>("/api/v1/monitoring/status", { signal }),
  );
}

export function apiTelegramPair(options: MonitoringRequestOptions = {}): Promise<TelegramPairResponse> {
  return withMonitoringAbort(options, (signal) =>
    apiRequest<TelegramPairResponse>("/api/v1/monitoring/telegram/pair", {
      method: "POST",
      signal,
    }),
  );
}

export function apiTelegramConfirm(
  code: string,
  options: MonitoringRequestOptions = {},
): Promise<TelegramConfirmResponse> {
  return withMonitoringAbort(options, (signal) =>
    apiRequest<TelegramConfirmResponse>("/api/v1/monitoring/telegram/confirm", {
      method: "POST",
      body: { code: normalizeTelegramCode(code) },
      signal,
    }),
  );
}

export function apiTelegramPreferences(
  notifications: boolean,
  options: MonitoringRequestOptions = {},
): Promise<TelegramPreferencesResponse> {
  return withMonitoringAbort(options, (signal) =>
    apiRequest<TelegramPreferencesResponse>("/api/v1/monitoring/telegram/preferences", {
      method: "PUT",
      body: { notifications },
      signal,
    }),
  );
}

export function apiTelegramRevoke(options: MonitoringRequestOptions = {}): Promise<TelegramRevokeResponse> {
  return withMonitoringAbort(options, (signal) =>
    apiRequest<TelegramRevokeResponse>("/api/v1/monitoring/telegram", {
      method: "DELETE",
      signal,
    }),
  );
}
