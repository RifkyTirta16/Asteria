import { apiRequest } from "./client";

export interface WatchlistItem {
  id: number;
  symbol: string;
  note: string;
  created_at: string;
  mark_price: number | null;
  change_24h_pct: number | null;
  funding_rate_annualized_pct: number | null;
  open_interest_usd: number | null;
  volume_24h_usd: number | null;
}

export async function apiWatchlistList(): Promise<{ items: WatchlistItem[]; count: number }> {
  return apiRequest("/api/v1/watchlist");
}

export async function apiWatchlistAdd(
  symbol: string,
  note = "",
): Promise<Pick<WatchlistItem, "id" | "symbol" | "note" | "created_at">> {
  return apiRequest("/api/v1/watchlist", { method: "POST", body: { symbol, note } });
}

export async function apiWatchlistRemove(symbol: string): Promise<{ status: "removed"; symbol: string }> {
  return apiRequest(`/api/v1/watchlist/${encodeURIComponent(symbol)}`, { method: "DELETE" });
}

export type AlertCondition =
  | "PRICE_ABOVE"
  | "PRICE_BELOW"
  | "FUNDING_APR_ABOVE"
  | "FUNDING_APR_BELOW"
  | "CHANGE_24H_ABOVE"
  | "CHANGE_24H_BELOW";

export interface AlertRule {
  id: number;
  symbol: string;
  condition: AlertCondition | string;
  threshold: number;
  note: string;
  is_active: boolean;
  cooldown_seconds: number;
  last_triggered_at: string | null;
  created_at: string;
  current_mark_price: number | null;
  current_funding_apr_pct: number | null;
}

export interface AlertEvent {
  id: number;
  rule_id: number | null;
  symbol: string;
  condition: string;
  threshold: number;
  observed_value: number;
  message: string;
  acknowledged: boolean;
  triggered_at_utc: string;
}

export async function apiAlertRulesList(): Promise<AlertRule[]> {
  const data = await apiRequest<{ rules: AlertRule[] }>("/api/v1/alerts/rules");
  return data.rules || [];
}

export async function apiAlertRuleCreate(payload: {
  symbol: string;
  condition: AlertCondition;
  threshold: number;
  note?: string;
  cooldown_seconds?: number;
}): Promise<
  Pick<
    AlertRule,
    "id" | "symbol" | "condition" | "threshold" | "note" | "is_active" | "cooldown_seconds" | "created_at"
  >
> {
  return apiRequest("/api/v1/alerts/rules", { method: "POST", body: payload });
}

export async function apiAlertRuleToggle(
  ruleId: number,
  isActive: boolean,
): Promise<Pick<AlertRule, "id" | "is_active">> {
  return apiRequest(`/api/v1/alerts/rules/${ruleId}`, {
    method: "PATCH",
    body: { is_active: isActive },
  });
}

export async function apiAlertRuleDelete(ruleId: number): Promise<{ status: "deleted"; rule_id: number }> {
  return apiRequest(`/api/v1/alerts/rules/${ruleId}`, { method: "DELETE" });
}

export async function apiAlertsEvaluate(): Promise<{
  evaluated_rules: number;
  triggered_count: number;
  unread_count: number;
  new_events: AlertEvent[];
}> {
  return apiRequest("/api/v1/alerts/evaluate", { method: "POST" });
}

export async function apiAlertEventsList(limit = 50): Promise<{
  unread_count: number;
  events: AlertEvent[];
}> {
  return apiRequest(`/api/v1/alerts/events?limit=${limit}`);
}

export async function apiAlertEventsAck(): Promise<{
  status: string;
  acknowledged_count: number;
  unread_count: number;
}> {
  return apiRequest("/api/v1/alerts/events/ack", { method: "POST" });
}
