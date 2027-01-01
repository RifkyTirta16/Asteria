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
