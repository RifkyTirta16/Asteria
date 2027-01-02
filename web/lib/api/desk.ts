import { apiRequest } from "./client";

interface Opinion {
  stance: string;
  thesis: string;
  counter_thesis?: string;
  key_drivers: string[];
  risk_flags: string[];
}

interface RiskDecision {
  approved: boolean;
  position_size_coins?: number;
  effective_leverage?: number;
  margin_required_usd?: number;
  actual_risk_usd?: number;
  rejection_reasons?: string[];
}

export interface DebateRequest {
  symbol: string;
  mode?: "deterministic" | "byok" | "gemini" | "openai" | "deepseek" | "ollama";
  provider?: string;
  strategy_profile?: "regime_filtered" | "baseline_legacy" | "range_mean_reversion" | "structural_trend_v2";
  leverage?: number;
  allow_live_fetch?: boolean;
}

export interface DebateResult {
  symbol: string;
  mode: string;
  analysis_mode?: "llm" | "deterministic_fallback" | string;
  provider_used?: string;
  strategy_profile?: string;
  mark_price?: number;
  verdict: string;
  analyst?: Opinion;
  skeptic?: Opinion;
  proposal?: Record<string, unknown> | null;
  notes?: string[];
  decision: RiskDecision;
  paper_only: boolean;
  live_execution_blocked: boolean;
}

export async function apiDeskDebate(req: DebateRequest): Promise<DebateResult> {
  return apiRequest("/api/v1/desk/debate", { method: "POST", body: req });
}

export interface DebateRun {
  result?: DebateResult;
  symbol: string;
  stance: string;
  verdict: string;
  created_at: string;
}

export async function apiDeskHistory(limit = 50): Promise<DebateRun[]> {
  const data = await apiRequest<{ debates: DebateRun[] }>(`/api/v1/desk/history?limit=${limit}`);
  return data.debates || [];
}

export type DeskStrategyProfile =
  "regime_filtered" | "baseline_legacy" | "range_mean_reversion" | "structural_trend_v2";

export type SignalRadarAction = "LONG" | "SHORT" | "HOLD";

export interface SignalRadarItem {
  symbol: string;
  action: SignalRadarAction;
  mark_price: number;
  entry_price: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  stop_distance_pct: number | null;
  target_distance_pct: number | null;
  risk_reward: number | null;
  analyst_stance: string;
  skeptic_verdict: string;
  regime_1h: string | null;
  trend_1h: string | null;
  trend_4h: string | null;
  adx_1h: number | null;
  funding_rate_hourly: number;
  funding_rate_annualized_pct: number;
  reason_id: string;
  thesis: string;
  source: string;
}

export interface SignalRadarResponse {
  strategy_profile: DeskStrategyProfile;
  leverage: number;
  scanned_at_utc: string;
  cached: boolean;
  active_count: number;
  hold_count: number;
  signals: SignalRadarItem[];
  errors: Record<string, string>;
  paper_only: boolean;
  live_execution_blocked: boolean;
  no_auto_promotion: boolean;
}

export async function apiDeskSignals(
  params: {
    symbols?: string;
    strategy_profile?: DeskStrategyProfile;
    leverage?: number;
    refresh?: boolean;
  } = {},
  signal?: AbortSignal,
): Promise<SignalRadarResponse> {
  const qs = new URLSearchParams();
  if (params.symbols) qs.set("symbols", params.symbols);
  if (params.strategy_profile) qs.set("strategy_profile", params.strategy_profile);
  if (params.leverage !== undefined) qs.set("leverage", String(params.leverage));
  if (params.refresh) qs.set("refresh", "true");
  const query = qs.toString();
  return apiRequest<SignalRadarResponse>(`/api/v1/desk/signals${query ? `?${query}` : ""}`, { signal });
}
