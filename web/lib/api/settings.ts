import { apiRequest } from "./client";

export interface RiskConfig {
  max_risk_per_trade_pct: number;
  max_leverage: number;
  min_risk_reward: number;
  mandatory_stop_loss: boolean;
  kill_switch_active: boolean;
}

export async function apiSettingsRisk(): Promise<RiskConfig> {
  return apiRequest("/api/v1/settings/risk");
}

export interface RiskConfigUpdate {
  max_risk_per_trade_pct?: number;
  max_leverage?: number;
  min_risk_reward?: number;
}

export async function apiSettingsRiskPut(updates: RiskConfigUpdate): Promise<RiskConfig> {
  return apiRequest("/api/v1/settings/risk", { method: "PUT", body: updates });
}

export interface ByokRequest {
  provider: string;
  secret_key: string;
}

export interface ByokHint {
  provider: string;
  key_hint_last4: string | null;
  created_at: string | null;
}

export async function apiSettingsByokList(): Promise<ByokHint[]> {
  const data = await apiRequest<{ credentials: ByokHint[] }>("/api/v1/settings/byok");
  return data.credentials || [];
}

export async function apiSettingsByok(
  req: ByokRequest,
): Promise<{ status: "ok"; provider: string; key_hint_last4: string; note: string }> {
  return apiRequest("/api/v1/settings/byok", { method: "POST", body: req });
}

export async function apiSettingsByokDelete(
  provider: string,
): Promise<{ status: "revoked"; provider: string }> {
  return apiRequest(`/api/v1/settings/byok/${provider}`, { method: "DELETE" });
}
