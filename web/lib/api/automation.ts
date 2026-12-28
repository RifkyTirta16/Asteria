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

export interface AutomationDecisionEvaluation {
  evaluation_id: string;
  decision_id: string;
  evaluated_at: string;
  horizon: string;
  position_status: string;
  pnl_after_fees_usd: number | null;
  funding_usd: number | null;
  fees_usd: number | null;
  method_version: string;
  notes: string;
  created_at: string;
}

export interface AutomationAiUsageRecord {
  usage_id: string;
  request_id: string;
  provider: string;
  model: string;
  tariff_version: string;
  currency: string;
  input_tokens: number;
  output_tokens: number;
  reserved_cost: number;
  actual_cost: number | null;
  effective_cost: number;
  status: string;
  billing_day_utc: string;
  billing_month_utc: string;
  reason: string;
  created_at: string;
  reconciled_at: string | null;
}

export type DecisionFactorValue = string | number | boolean | null | Array<string | number | boolean | null>;

export interface AutomationDecisionItem {
  decision_id: string;
  bot_id: string;
  symbol: string;
  timeframe: string;
  candle_close_at: string;
  strategy_name: string;
  strategy_version: string;
  mode: string;
  regime: string | null;
  snapshot_recorded_at: string | null;
  signal: string;
  outcome: string;
  risk_approved: boolean;
  reason: string;
  order_position_id: number | null;
  factors: Record<string, DecisionFactorValue>;
  ai_usage: AutomationAiUsageRecord | null;
  evaluations: AutomationDecisionEvaluation[];
  created_at: string;
}

export interface AutomationDecisionSummary {
  total_decisions: number;
  evaluated_decisions: number;
  missing_evaluations_count: number;
  paper_order_count: number;
  hold_count: number;
  observed_count: number;
  rejected_count: number;
  trade_evaluated_count: number;
  trade_win_count: number;
  trade_loss_count: number;
  trade_win_rate_pct: number | null;
  trade_net_pnl_usd: number | null;
  min_sample_size: number;
  sufficient_sample: boolean;
  period_start_utc: string | null;
  period_end_utc: string | null;
  as_of_utc: string | null;
  limitations: string[];
}

export interface AutomationDecisionsResponse {
  items: AutomationDecisionItem[];
  next_cursor: string | null;
  summary: AutomationDecisionSummary;
}

export interface AutomationDecisionQueryParams {
  symbol?: string;
  timeframe?: string;
  regime?: string;
  strategy_version?: string;
  outcome?: string;
  signal?: string;
  as_of?: string;
  limit?: number;
  cursor?: string | null;
}

export type AdvisorProvider = "gemini" | "openai" | "deepseek";

export interface AutomationAiPolicy {
  advisor_provider?: AdvisorProvider | null;
  ai_enabled: boolean;
  ai_requires_opinion: boolean;
  currency: string;
  daily_limit: number | null;
  monthly_limit: number | null;
  retention_days: number;
  tariff_version: string;
  registered_models: string[];
}

export interface AutomationAiSpendSummary {
  billing_day_utc: string;
  billing_month_utc: string;
  spent_today: number;
  spent_month: number;
  held_reservations_count: number;
  held_reservations_cost: number;
}

export interface AutomationAiUsageDetailResponse {
  policy: AutomationAiPolicy;
  spend: AutomationAiSpendSummary;
  items: AutomationAiUsageRecord[];
}

export interface AutomationAiPolicyUpdateRequest {
  advisor_provider?: AdvisorProvider | null;
  ai_enabled?: boolean;
  ai_requires_opinion?: boolean;
  daily_limit?: number;
  monthly_limit?: number;
  clear_daily_limit?: boolean;
  clear_monthly_limit?: boolean;
  retention_days?: number;
}

export interface AutomationMemoryExportResponse {
  exported_at_utc: string;
  retention_days: number;
  tariff_version: string;
  currency: string;
  ai_enabled: boolean;
  ai_requires_opinion: boolean;
  summary: AutomationDecisionSummary;
  decisions: AutomationDecisionItem[];
  ai_usage_records: AutomationAiUsageRecord[];
}

export interface AutomationMemoryDeleteResponse {
  deleted_decisions: number;
  deleted_evaluations: number;
  deleted_ai_usage: number;
  preserved_active_billing_records: number;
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

export async function apiAutomationDecisions(
  params: AutomationDecisionQueryParams = {},
): Promise<AutomationDecisionsResponse> {
  const query = new URLSearchParams();
  const limit = params.limit ?? 15;
  query.set("limit", String(Math.max(1, Math.min(100, Math.floor(limit)))));
  if (params.symbol?.trim()) query.set("symbol", params.symbol.trim().toUpperCase());
  if (params.timeframe?.trim()) query.set("timeframe", params.timeframe.trim().toLowerCase());
  if (params.regime?.trim()) query.set("regime", params.regime.trim().toUpperCase());
  if (params.strategy_version?.trim()) query.set("strategy_version", params.strategy_version.trim());
  if (params.outcome?.trim()) query.set("outcome", params.outcome.trim().toUpperCase());
  if (params.signal?.trim()) query.set("signal", params.signal.trim().toUpperCase());
  if (params.as_of?.trim()) query.set("as_of", params.as_of.trim());
  if (params.cursor) query.set("cursor", params.cursor);
  return apiRequest<AutomationDecisionsResponse>(`/api/v1/automation/decisions?${query.toString()}`);
}

export async function apiAutomationDecisionDetail(
  decisionId: string,
  asOf?: string,
): Promise<AutomationDecisionItem> {
  const query = new URLSearchParams();
  if (asOf?.trim()) query.set("as_of", asOf.trim());
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiRequest<AutomationDecisionItem>(
    `/api/v1/automation/decisions/${encodeURIComponent(decisionId)}${suffix}`,
  );
}

export async function apiAutomationAiUsage(limit = 15): Promise<AutomationAiUsageDetailResponse> {
  const safeLimit = Math.max(1, Math.min(100, Math.floor(limit)));
  return apiRequest<AutomationAiUsageDetailResponse>(`/api/v1/automation/ai-usage?limit=${safeLimit}`);
}

export async function apiUpdateAutomationAiPolicy(
  req: AutomationAiPolicyUpdateRequest,
  options: { timeoutMs?: number; signal?: AbortSignal } = {},
): Promise<{ policy: AutomationAiPolicy; spend: AutomationAiSpendSummary }> {
  const timeoutMs = options.timeoutMs ?? AUTOMATION_ACTION_TIMEOUT_MS;
  const controller = new AbortController();
  const onExternalAbort = () => controller.abort();
  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort();
    } else {
      options.signal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await apiRequest<{ policy: AutomationAiPolicy; spend: AutomationAiSpendSummary }>(
      "/api/v1/automation/ai-policy",
      {
        method: "PUT",
        body: req,
        signal: controller.signal,
      },
    );
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", onExternalAbort);
  }
}

export async function apiExportAutomationMemory(): Promise<AutomationMemoryExportResponse> {
  return apiRequest<AutomationMemoryExportResponse>("/api/v1/automation/memory/export");
}

export async function apiDeleteAutomationMemory(
  olderThanDays?: number,
): Promise<AutomationMemoryDeleteResponse> {
  const query = olderThanDays !== undefined ? `?older_than_days=${Math.floor(olderThanDays)}` : "";
  return apiRequest<AutomationMemoryDeleteResponse>(`/api/v1/automation/memory${query}`, {
    method: "DELETE",
  });
}
