import { apiRequest } from "./client";

type WindowResult = {
  net_return_pct: number;
  buy_and_hold_return_pct: number;
  max_drawdown_pct: number;
  total_trades: number;
  bars_evaluated: number;
  start_utc: string;
  end_utc: string;
};

export type BacktestResult = {
  symbol: string;
  strategy_profile: string;
  overall: WindowResult;
  out_of_sample: WindowResult;
};

export type BacktestJob = {
  job_id: string;
  symbol?: string;
  strategy_profile?: string;
  days?: number;
  created_at?: string;
  completed_at?: string | null;
} & (
  | { status: "queued" | "running"; result?: null; error?: null }
  | { status: "completed"; result: BacktestResult; error?: null }
  | { status: "failed"; error: string; result?: null }
);

interface ReportMetrics extends Partial<WindowResult> {
  profit_factor?: number | null;
  expectancy_usd?: number | null;
  win_rate_pct?: number;
  net_pnl_usd?: number;
  total_fees_usd?: number;
}

interface ResearchFold {
  fold_index: number;
  oos_start_utc: string;
  oos_end_utc: string;
  oos_ranging_bar_pct: number;
  regime_filtered_oos?: ReportMetrics;
  baseline_legacy_oos?: ReportMetrics;
  buy_and_hold_oos_pct: number;
}

export interface GateCheckItem {
  name: string;
  passed: boolean;
  actual: string;
  threshold: string;
  detail: string;
}

export interface GraduationGate {
  passed: number;
  total: number;
  live_execution_unlocked: boolean;
  ready_for_controlled_auto?: boolean;
  verdict?: string;
  checks: GateCheckItem[];
}

export interface ResearchReport {
  report_id: string;
  available: boolean;
  generated_at_utc?: string | null;
  note: string;
  graduation_gate: GraduationGate;
  summary?: {
    symbols: string[];
    evaluation_bars_1h?: number | null;
    evaluation_days?: number | null;
    ranging_share_pct?: number | null;
    trending_share_pct?: number | null;
    volatile_chop_share_pct?: number | null;
    regime_filtered_is?: ReportMetrics;
    regime_filtered_oos?: ReportMetrics;
    regime_filtered_overall?: ReportMetrics;
    baseline_legacy_is?: ReportMetrics;
    baseline_legacy_oos?: ReportMetrics;
    baseline_legacy_overall?: ReportMetrics;
  } | null;
  trade_regime_breakdown?: Record<string, { overall?: Record<string, ReportMetrics> }>;
  multi_fold?: Record<string, { folds: ResearchFold[] }>;
  strategy_lab_v2?: StrategyLabV2Summary | null;
}

export interface StrategyLabV2ProfileSummary {
  profile: string;
  trailing_stop_enabled: boolean;
  graduation_passed_count: number;
  graduation_total_checks: number;
  ready_for_controlled_auto: boolean;
  live_execution_unlocked: boolean;
  graduation_verdict: string;
  graduation_checks: GateCheckItem[];
  in_sample?: ReportMetrics;
  out_of_sample?: ReportMetrics;
  overall?: ReportMetrics;
  trade_regime_overall?: Record<string, ReportMetrics>;
}

export interface StrategyLabV2Summary {
  report_id: string;
  generated_at_utc?: string | null;
  symbols: string[];
  evaluation_days?: number | null;
  evaluation_bars_1h?: number | null;
  oos_parameter_tuning_performed: boolean;
  hypothesis_pre_commitment: string;
  buy_and_hold?: {
    portfolio_in_sample_pct?: number;
    portfolio_out_of_sample_pct?: number;
    portfolio_overall_pct?: number;
  };
  regime_distribution_overall?: {
    bar_regime_pct?: Record<string, number>;
  };
  verdict?: {
    any_profile_passed_graduation_gate?: boolean;
    best_oos_return_profile?: string | null;
    best_oos_expectancy_profile?: string | null;
    best_oos_profit_factor_profile?: string | null;
    lowest_oos_drawdown_profile?: string | null;
    structural_v2_vs_regime_filtered_oos_return_delta_pct?: number;
    structural_v2_vs_regime_filtered_is_return_delta_pct?: number;
    structural_v2_chop_trades_overall?: number;
    regime_filtered_chop_trades_overall?: number;
    honest_verdict_id?: string;
    honest_verdict_en?: string;
    next_scientific_recommendations?: string[];
  };
  profiles: StrategyLabV2ProfileSummary[];
  multi_fold_summaries?: Record<
    string,
    {
      total_folds: number;
      profile_summaries: Record<string, Record<string, number>>;
    }
  >;
  limitations_and_disclosures?: string[];
}

export async function apiResearchReports(): Promise<ResearchReport> {
  return apiRequest("/api/v1/research/reports");
}

// ---------------------------------------------------------------------------
// Backtest jobs
// ---------------------------------------------------------------------------

export async function apiCreateBacktest(body?: {
  symbol: string;
  strategy_profile: string;
  days: number;
}): Promise<{ job_id: string; status: string }> {
  return apiRequest("/api/v1/backtests", { method: "POST", body });
}

export async function apiGetBacktest(job_id: string): Promise<BacktestJob> {
  return apiRequest(`/api/v1/backtests/${job_id}`);
}

export async function apiListBacktests(limit = 5, signal?: AbortSignal): Promise<{ jobs: BacktestJob[] }> {
  return apiRequest(`/api/v1/backtests?limit=${limit}`, { signal });
}
