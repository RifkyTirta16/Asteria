import { apiRequest } from "./client";

export type ArenaProfile =
  "baseline_legacy" | "regime_filtered" | "range_mean_reversion" | "structural_trend_v2";

export interface ArenaDataGap {
  symbol: string;
  timeframe: string;
  prev_close_utc: string | null;
  next_open_utc: string | null;
  missing_bars: number;
  reason: string;
}

export interface ArenaManifest {
  run_id: string;
  git_commit: string;
  dataset_hash: string;
  dataset_source: string;
  incomplete: boolean;
  data_gaps: ArenaDataGap[];
  symbols: string[];
  interval: string;
  aux_timeframes: string[];
  start_utc: string;
  split_utc: string;
  end_utc: string;
  train_ratio: number;
  warmup_bars: number;
  initial_balance_usd: number;
  risk_config: Record<string, unknown>;
  profiles: ArenaProfile[];
  parameters: Record<string, Record<string, unknown>>;
  slippage_bps: number;
  taker_fee_bps: number;
  requested_leverage: number;
  funding_mode: string;
  seed: number | null;
  assumptions_fingerprint: string;
  paper_only: boolean;
  no_auto_promotion: boolean;
}

export interface ArenaWindowMetrics {
  window_name: string;
  start_utc: string;
  end_utc: string;
  bars_evaluated: number;
  start_equity_usd: number;
  end_equity_usd: number;
  net_return_pct: number;
  max_drawdown_pct: number;
  total_fees_usd: number;
  total_funding_usd: number;
  total_trades: number;
  winning_trades: number;
  losing_trades: number;
  win_rate_pct: number;
  profit_factor: number | null;
  sharpe_ratio: number | null;
  buy_and_hold_return_pct: number;
  exposure_pct: number;
  low_sample_size: boolean;
}

export interface ArenaRegimeMetrics {
  regime: string;
  bars: number;
  entries: number;
  trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number | null;
  net_pnl_usd: number;
  total_fees_usd: number;
  total_funding_usd: number;
  low_sample_size: boolean;
}

export interface ArenaEquityPoint {
  timestamp_utc: string;
  equity_usd: number;
  drawdown_pct: number;
  in_sample: boolean;
  regime_1h: string;
  open_exposure: boolean;
}

export interface ArenaDecisionRecord {
  decision_key: string;
  bar_ts_ms: number;
  bar_close_utc: string;
  in_sample: boolean;
  symbol: string;
  regime_1h: string;
  regime_4h: string;
  proposal_side: string;
  risk_gate_approved: boolean;
  regime_filter_blocked: boolean;
  skeptic_vetoed: boolean;
  reason: string;
  opened_order_key: string | null;
  ai_cost_usd: number;
}

export interface ArenaTradeRecord {
  order_key: string;
  symbol: string;
  side: string;
  entry_time_utc: string;
  exit_time_utc: string;
  entry_price: number;
  exit_price: number;
  net_pnl_usd: number;
  fees_usd: number;
  funding_usd: number;
  close_reason: string;
  entry_regime_1h: string;
  in_sample: boolean;
}

export interface ArenaParticipantResult {
  profile: ArenaProfile;
  trailing_stop_enabled: boolean;
  overall: ArenaWindowMetrics;
  in_sample: ArenaWindowMetrics;
  out_of_sample: ArenaWindowMetrics;
  by_regime: ArenaRegimeMetrics[];
  equity_curve: ArenaEquityPoint[];
  decisions: ArenaDecisionRecord[];
  trades: ArenaTradeRecord[];
  ai_total_cost_usd: number;
  result_fingerprint: string;
}

export interface ArenaProfileDelta {
  profile: ArenaProfile;
  baseline_profile: ArenaProfile;
  delta_oos_net_return_pct: number;
  delta_oos_max_drawdown_pct: number;
  delta_oos_total_fees_usd: number;
  delta_oos_trades: number;
  delta_overall_net_return_pct: number;
  low_sample_warning: boolean;
}

export interface ArenaRunResult {
  manifest: ArenaManifest;
  participants: ArenaParticipantResult[];
  baseline_profile: ArenaProfile;
  deltas_vs_baseline: ArenaProfileDelta[];
  warnings: string[];
  paper_only: boolean;
  no_auto_promotion: boolean;
}

export interface ArenaProfileSummaryItem {
  profile: ArenaProfile;
  oos_net_return_pct: number | null;
  oos_max_drawdown_pct: number | null;
  oos_total_trades: number | null;
  oos_low_sample_size: boolean | null;
  overall_net_return_pct: number | null;
  overall_total_trades: number | null;
}

export interface ArenaRunSummary {
  run_id: string;
  status: string;
  symbols: string[];
  profiles: ArenaProfile[];
  dataset_hash: string;
  assumptions_fingerprint: string;
  incomplete: boolean;
  start_utc: string | null;
  split_utc: string | null;
  end_utc: string | null;
  slippage_bps: number | null;
  taker_fee_bps: number | null;
  has_replay_dataset: boolean;
  profile_summaries: ArenaProfileSummaryItem[];
  created_at: string;
}

export interface ArenaRunListResponse {
  items: ArenaRunSummary[];
  paper_only: boolean;
  no_auto_promotion: boolean;
}

export interface ArenaRunCreateRequest {
  symbols: string[];
  profiles: ArenaProfile[];
  days: 7 | 14 | 30;
  train_ratio?: number;
  initial_balance_usd?: number;
  slippage_bps?: number;
  taker_fee_bps?: number;
  requested_leverage?: number;
}

export interface ArenaReplayVerification {
  equivalent: boolean;
  verified_profiles: string[];
  mismatches: string[];
  original_dataset_hash: string;
  replayed_dataset_hash: string;
}

export interface ArenaComparabilityReport {
  comparable: boolean;
  single_ranking_allowed: boolean;
  run_id_a: string;
  run_id_b: string;
  differences: string[];
}

export type RegimeGuardReason =
  "normal" | "thin_volume" | "volatility_spike" | "thin_and_spike" | "insufficient_history";

export interface RegimeStudyPolicy {
  version: string;
  reference_hours: number;
  min_turnover_ratio: number;
  max_true_range_ratio: number;
}

export interface RegimeStudyWindowMetrics {
  window_name: string;
  start_utc: string;
  end_utc: string;
  bars_evaluated: number;
  total_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  profit_factor: number | null;
  profit_factor_note: string;
  expectancy_usd: number;
  net_return_pct: number;
  max_drawdown_pct: number;
  total_fees_usd: number;
  total_funding_usd: number;
  buy_and_hold_return_pct: number;
  excess_return_vs_bh_pct: number;
  sharpe_ratio: number | null;
  sortino_ratio: number | null;
  warnings: string[];
}

export interface RegimeStudyBlockedEntry {
  symbol: string;
  bar_close_utc: string;
  regime_1h: string;
  side: string;
  reason: string;
}

export interface RegimeStudyWindow {
  baseline: RegimeStudyWindowMetrics;
  candidate: RegimeStudyWindowMetrics;
  delta_return_pp: number;
  delta_drawdown_pp: number;
  low_sample_size: boolean;
  market_counts: Record<string, number>;
  veto_counts: Record<string, number>;
  blocked_entries: RegimeStudyBlockedEntry[];
}

export interface RegimeStudyResponse {
  run_id: string;
  dataset_hash: string;
  assumptions_fingerprint: string;
  symbols: string[];
  baseline_profile: string;
  policy: RegimeStudyPolicy;
  in_sample: RegimeStudyWindow;
  out_of_sample: RegimeStudyWindow;
  paper_only: boolean;
  no_auto_promotion: boolean;
}

export async function apiArenaListRuns(limit = 20): Promise<ArenaRunListResponse> {
  return apiRequest<ArenaRunListResponse>(`/api/v1/arena/runs?limit=${Math.max(1, Math.min(50, limit))}`);
}

export async function apiArenaCreateRun(req: ArenaRunCreateRequest): Promise<ArenaRunResult> {
  return apiRequest<ArenaRunResult>("/api/v1/arena/runs", {
    method: "POST",
    body: req,
  });
}

export async function apiArenaGetRun(runId: string): Promise<ArenaRunResult> {
  return apiRequest<ArenaRunResult>(`/api/v1/arena/runs/${encodeURIComponent(runId)}`);
}

export async function apiArenaVerifyReplay(runId: string): Promise<ArenaReplayVerification> {
  return apiRequest<ArenaReplayVerification>(
    `/api/v1/arena/runs/${encodeURIComponent(runId)}/verify-replay`,
    { method: "POST" },
  );
}

export async function apiArenaCompareRuns(runIdA: string, runIdB: string): Promise<ArenaComparabilityReport> {
  return apiRequest<ArenaComparabilityReport>("/api/v1/arena/compare", {
    method: "POST",
    body: { run_id_a: runIdA, run_id_b: runIdB },
  });
}

export async function apiArenaDeleteRun(runId: string): Promise<{ deleted: boolean; run_id: string }> {
  return apiRequest<{ deleted: boolean; run_id: string }>(`/api/v1/arena/runs/${encodeURIComponent(runId)}`, {
    method: "DELETE",
  });
}

export async function apiArenaRegimeStudy(
  runId: string,
  options: { signal?: AbortSignal } = {},
): Promise<RegimeStudyResponse> {
  return apiRequest<RegimeStudyResponse>(`/api/v1/arena/runs/${encodeURIComponent(runId)}/regime-study`, {
    method: "POST",
    signal: options.signal,
  });
}

export interface ReplayCandlePoint {
  time: number;
  close_time_utc: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  is_warmup: boolean;
}

export interface ReplayChartMarker {
  time: number;
  kind: "entry" | "exit";
  order_key: string;
  symbol: string;
  side: string;
  label: string;
  price: number;
  close_reason: string | null;
  net_pnl_usd: number | null;
}

export interface ReplayOpenPosition {
  order_key: string;
  symbol: string;
  side: string;
  entry_time_utc: string;
  entry_price: number;
  mark_price: number;
  unrealized_return_pct: number;
  entry_regime_1h: string;
  in_sample: boolean;
}

export interface ReplayRunningMetrics {
  bars_elapsed: number;
  current_equity_usd: number;
  current_drawdown_pct: number;
  running_net_return_pct: number;
  running_max_drawdown_pct: number;
  running_exposure_pct: number;
  closed_trades_count: intOrNumber;
  wins: number;
  losses: number;
  win_rate_pct: number | null;
  realized_pnl_usd: number;
  cumulative_fees_usd: number;
  cumulative_funding_usd: number;
}

type intOrNumber = number;

export interface ReplayParticipantSnapshot {
  profile: ArenaProfile;
  is_baseline: boolean;
  current_regime_1h: string;
  open_exposure: boolean;
  running_metrics: ReplayRunningMetrics;
  equity_curve: ArenaEquityPoint[];
  open_positions: ReplayOpenPosition[];
  closed_trades: ArenaTradeRecord[];
  current_bar_decisions: ArenaDecisionRecord[];
  recent_decisions: ArenaDecisionRecord[];
  decisions_evaluated_count: number;
  markers: ReplayChartMarker[];
}

export interface ReplaySnapshotResponse {
  run_id: string;
  dataset_hash: string;
  assumptions_fingerprint: string;
  incomplete: boolean;
  symbols: string[];
  active_symbol: string;
  interval: string;
  initial_balance_usd: number;
  cursor: number;
  total_bars: number;
  split_index: number | null;
  split_utc: string;
  bar_close_utc: string;
  in_sample: boolean;
  is_final_bar: boolean;
  final_matches_frozen_run: boolean | null;
  replay_state_hash: string;
  candles: ReplayCandlePoint[];
  participants: ReplayParticipantSnapshot[];
  paper_only: boolean;
  no_auto_promotion: boolean;
}

export async function apiArenaReplayFrame(
  runId: string,
  params: { cursor: number; symbol?: string } = { cursor: 0 },
  options: { signal?: AbortSignal } = {},
): Promise<ReplaySnapshotResponse> {
  const safeCursor = Math.max(0, Math.floor(params.cursor));
  const query = new URLSearchParams();
  query.set("cursor", String(safeCursor));
  if (params.symbol && params.symbol.trim()) {
    query.set("symbol", params.symbol.trim().toUpperCase());
  }
  return apiRequest<ReplaySnapshotResponse>(
    `/api/v1/arena/runs/${encodeURIComponent(runId)}/replay?${query.toString()}`,
    {
      method: "GET",
      signal: options.signal,
    },
  );
}
