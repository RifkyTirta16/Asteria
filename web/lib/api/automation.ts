import { apiRequest } from "./client";

export type AutomationBotState = "stopped" | "running" | "paused" | "degraded";
export type AutomationMode = "observe" | "paper";
export type AutomationAction = "start" | "pause" | "resume" | "emergency_stop";

export interface AutomationAiUsage {
  currency: string;
  spent_today: number;
  spent_month: number;
  daily_limit: number | null;
  monthly_limit: number | null;
}

export interface AutomationStrategyInfo {
  name: string;
  version?: string | null;
  symbol?: string | null;
  timeframe?: string | null;
}

export interface AutomationLastDecision {
  id?: string | null;
  decision_id?: string | null;
  occurred_at?: string | null;
  decided_at?: string | null;
  candle_close_at?: string | null;
  symbol?: string | null;
  timeframe?: string | null;
  signal?: string | null;
  action?: string | null;
  outcome?: string | null;
  reason?: string | null;
  strategy_version?: string | null;
  order_id?: string | null;
}

export interface AutomationStatusResponse {
  state: AutomationBotState | string;
  mode: AutomationMode | string;
  version: number;
  heartbeat_at: string | null;
  stale_after_seconds: number;
  strategy: string | AutomationStrategyInfo | null;
  next_evaluation_at: string | null;
  last_decision: AutomationLastDecision | string | null;
  reason: string | null;
  allowed_actions: AutomationAction[];
  ai_usage: AutomationAiUsage | null;
}

export interface AutomationEventItem {
  id: string;
  occurred_at: string;
  kind: string;
  symbol: string | null;
  reason: string;
  decision_id: string | null;
}

export interface AutomationEventsResponse {
  items: AutomationEventItem[];
  next_cursor: string | null;
}

export interface AutomationActionRequest {
  action: AutomationAction;
  request_id: string;
  expected_version: number;
  acknowledge_emergency_stop?: boolean;
  mode?: AutomationMode;
}

export const AUTOMATION_ACTION_TIMEOUT_MS = 12_000;

export function createAutomationRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `mc-${crypto.randomUUID()}`;
  }
  return `mc-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export async function apiAutomationStatus(): Promise<AutomationStatusResponse> {
  return apiRequest<AutomationStatusResponse>("/api/v1/automation/status");
}

export async function apiAutomationEvents(
  params: { limit?: number; cursor?: string | null } = {},
): Promise<AutomationEventsResponse> {
  const query = new URLSearchParams();
  const limit = params.limit ?? 20;
  query.set("limit", String(Math.max(1, Math.min(100, Math.floor(limit)))));
  if (params.cursor) {
    query.set("cursor", params.cursor);
  }
  return apiRequest<AutomationEventsResponse>(`/api/v1/automation/events?${query.toString()}`);
}

export async function apiAutomationAction(
  req: AutomationActionRequest,
  options: { timeoutMs?: number } = {},
): Promise<AutomationStatusResponse> {
  const timeoutMs = options.timeoutMs ?? AUTOMATION_ACTION_TIMEOUT_MS;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await apiRequest<AutomationStatusResponse>("/api/v1/automation/actions", {
      method: "POST",
      body: req,
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}
