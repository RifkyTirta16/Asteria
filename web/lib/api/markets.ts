import { apiRequest } from "./client";

export interface WhaleRow {
  address: string;
  label: string;
  wallet_type: string;
  account_value_usd: number;
  total_notional_usd: number;
  positions_count: number;
  underwater_long_pct: number;
  underwater_short_pct: number;
  signal_quality: string;
  fetch_error?: string | null;
  recorded_at_utc?: string;
}

export interface WhaleDeltaRow {
  address: string;
  label: string;
  wallet_type: string;
  symbol: string;
  event_type: string;
  side: string;
  delta_notional_usd: number;
  new_notional_usd: number;
  recorded_at_utc: string;
}

export interface WhalesResponse {
  whales: WhaleRow[];
  note?: string;
  exchange_flow?: {
    status: string;
    net_inflow_eth: number | null;
    net_inflow_usd_stablecoins: number | null;
    recorded_at_utc?: string;
  } | null;
}

export interface MarketQuote {
  symbol: string;
  mark_price: number;
  funding_rate_hourly: number;
  open_interest_usd: number;
  volume_24h_usd?: number;
  spread_bps?: number;
  imbalance_ratio?: number;
  regime_1h?: string | null;
  recorded_at_utc?: string;
}

export interface MarketHistoryPoint {
  timestamp_ms: number;
  recorded_at_utc: string;
  mark_price: number;
  funding_rate_hourly: number;
  open_interest_usd: number;
  spread_bps: number;
  imbalance_ratio: number;
  regime_1h?: string | null;
}

export interface CandlePoint {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ema_20: number | null;
  ema_50: number | null;
}

export interface TimeframeSummary {
  timeframe?: string;
  candle_count?: number;
  last_close?: number;
  atr_14?: number | null;
  atr_pct?: number | null;
  atr_expansion_ratio?: number | null;
  ema_20?: number | null;
  ema_50?: number | null;
  adx_14?: number | null;
  plus_di_14?: number | null;
  minus_di_14?: number | null;
  efficiency_ratio_20?: number | null;
  regime?: string | null;
  trend_bias?: string | null;
  recent_swing_high?: number | null;
  recent_swing_low?: number | null;
}

export interface CandlesResponse {
  symbol: string;
  interval: string;
  cached: boolean;
  indicators: TimeframeSummary;
  candles: CandlePoint[];
  has_more?: boolean;
}

export interface OverviewMarketItem extends MarketQuote {
  oracle_price?: number;
  change_24h_pct?: number | null;
  funding_rate_annualized_pct?: number;
  orderbook?: {
    best_bid: number;
    best_ask: number;
    spread_bps: number;
    imbalance_ratio: number;
    bid_depth_usd: number;
    ask_depth_usd: number;
  } | null;
  timeframes?: Record<string, TimeframeSummary>;
}

export interface OverviewResponse {
  markets: Record<string, OverviewMarketItem>;
  whales: Array<{
    address: string;
    label: string;
    wallet_type: string;
    account_value_usd: number;
    total_notional_usd: number;
    positions_count: number;
    underwater_long_pct: number;
    underwater_short_pct: number;
    signal_quality: string;
    recorded_at_utc: string;
  }>;
  whale_totals: {
    total_tvl_usd: number;
    tracked_wallets: number;
    bagholder_alerts: number;
  };
  deltas: Array<{
    address: string;
    label: string;
    wallet_type: string;
    symbol: string;
    event_type: string;
    side: string;
    delta_notional_usd: number;
    new_notional_usd: number;
    recorded_at_utc: string;
  }>;
  exchange_flow: {
    status: string;
    net_inflow_eth: number | null;
    net_inflow_usd_stablecoins: number | null;
    recorded_at_utc?: string;
  };
  pulse: {
    trend_score: number;
    regime_label: string;
    trending_symbols: number;
    total_symbols: number;
    avg_adx_1h: number;
    avg_er_1h: number;
    avg_imbalance: number;
    avg_funding_apr_pct: number;
  };
  paper_trading_only: boolean;
  live_execution_hard_disabled: boolean;
}

// The navbar and page can request the same public snapshot in one render.
// Share only the pending read. A settled response is never reused.
let pendingOverview: Promise<OverviewResponse> | undefined;

export function apiMarketsOverview(): Promise<OverviewResponse> {
  if (!pendingOverview) {
    pendingOverview = apiRequest<OverviewResponse>("/api/v1/markets/overview").finally(() => {
      pendingOverview = undefined;
    });
  }
  return pendingOverview;
}

export async function apiMarketCandles(
  symbol: string,
  interval: "1m" | "5m" | "15m" | "1h" | "4h" | "1d" = "1h",
  limit = 120,
  { before, signal }: { before?: number; signal?: AbortSignal } = {},
): Promise<CandlesResponse> {
  const params = new URLSearchParams({ interval, limit: String(limit) });
  if (before !== undefined) params.set("before", String(before));
  return apiRequest(`/api/v1/markets/${encodeURIComponent(symbol)}/candles?${params}`, { signal });
}

export async function apiMarketsLatest(): Promise<Record<string, MarketQuote>> {
  const data = await apiRequest<{ markets: Record<string, MarketQuote> }>("/api/v1/markets/latest");
  return data.markets || {};
}

export async function apiMarketHistory(symbol: string, limit = 200): Promise<MarketHistoryPoint[]> {
  const data = await apiRequest<{ history: MarketHistoryPoint[] }>(
    `/api/v1/markets/${encodeURIComponent(symbol)}/history?limit=${limit}`,
  );
  return data.history || [];
}

export async function apiWhalesLatest(limit = 50): Promise<WhalesResponse> {
  return apiRequest(`/api/v1/whales/latest?limit=${limit}`);
}

export async function apiWhalesDeltas(limit = 50, symbol?: string): Promise<{ deltas: WhaleDeltaRow[] }> {
  const query = symbol ? `?limit=${limit}&symbol=${encodeURIComponent(symbol)}` : `?limit=${limit}`;
  return apiRequest(`/api/v1/whales/deltas${query}`);
}
