import { apiRequest } from "./client";

export interface ScreenerItem {
  symbol: string;
  mark_price: number;
  oracle_price: number | null;
  mid_price: number | null;
  prev_day_price: number | null;
  change_24h_pct: number | null;
  funding_rate_hourly: number;
  funding_rate_annualized_pct: number;
  premium_bps: number | null;
  open_interest_coins: number;
  open_interest_usd: number;
  volume_24h_usd: number;
  max_leverage: number | null;
}

export interface ScreenerResponse {
  universe_count: number;
  filtered_count: number;
  cached: boolean;
  totals: {
    total_oi_usd: number;
    total_volume_24h_usd: number;
    positive_funding_count: number;
    negative_funding_count: number;
    gainers_count: number;
    losers_count: number;
  };
  highlights: {
    top_gainers: ScreenerItem[];
    top_losers: ScreenerItem[];
    top_funding_pos: ScreenerItem[];
    top_funding_neg: ScreenerItem[];
  };
  items: ScreenerItem[];
  paper_trading_only: boolean;
}

export async function apiMarketsScreener(params?: {
  q?: string;
  sort?: "volume" | "oi" | "funding" | "change" | "premium" | "price" | "symbol";
  order?: "asc" | "desc";
  limit?: number;
}): Promise<ScreenerResponse> {
  const sp = new URLSearchParams();
  if (params?.q) sp.set("q", params.q);
  if (params?.sort) sp.set("sort", params.sort);
  if (params?.order) sp.set("order", params.order);
  if (params?.limit) sp.set("limit", String(params.limit));
  const qs = sp.toString();
  return apiRequest(`/api/v1/markets/screener${qs ? `?${qs}` : ""}`);
}

export interface OrderbookLevel {
  price: number;
  size: number;
  notional_usd: number;
  cum_notional_usd: number;
}

export interface OrderbookResponse {
  symbol: string;
  available: boolean;
  source?: string;
  cached?: boolean;
  note?: string;
  orderbook: {
    best_bid: number;
    best_ask: number;
    mid_price?: number;
    spread_bps: number;
    imbalance_ratio: number;
    bid_depth_usd: number;
    ask_depth_usd: number;
    levels?: number;
    bids?: OrderbookLevel[];
    asks?: OrderbookLevel[];
    recorded_at_utc?: string;
  } | null;
}

export async function apiMarketOrderbook(symbol: string, live = true, depth = 5): Promise<OrderbookResponse> {
  return apiRequest(
    `/api/v1/markets/${encodeURIComponent(symbol)}/orderbook?live=${live ? "true" : "false"}&depth=${depth}`,
  );
}

export interface AnalyticsAssetRow {
  symbol: string;
  bars: number;
  mark_price: number;
  change_24h_pct: number | null;
  window_return_pct: number;
  window_max_drawdown_pct: number;
  realized_vol_ann_pct: number | null;
  realized_vol_30b_ann_pct: number | null;
  beta_vs_btc: number | null;
  atr_pct: number | null;
  adx_14: number | null;
  efficiency_ratio_20: number | null;
  regime: string;
  trend_bias: string;
  funding_rate_annualized_pct: number | null;
  open_interest_usd: number | null;
  volume_24h_usd: number | null;
}

export interface AnalyticsMatrixResponse {
  interval: string;
  symbols: string[];
  aligned_return_bars: number;
  correlation_matrix: Record<string, Record<string, number | null>>;
  assets: AnalyticsAssetRow[];
  errors: Record<string, string>;
  cached: boolean;
  computed_at_utc: string;
  paper_trading_only: boolean;
}

export async function apiAnalyticsMatrix(
  symbols: string[],
  interval: "15m" | "1h" | "4h" = "1h",
  limit = 120,
): Promise<AnalyticsMatrixResponse> {
  return apiRequest(
    `/api/v1/analytics/matrix?symbols=${encodeURIComponent(symbols.join(","))}&interval=${encodeURIComponent(interval)}&limit=${limit}`,
  );
}

export interface NewsItem {
  source: string;
  title: string;
  link: string;
  summary: string;
  published_at_utc: string | null;
  published_ts: number;
  tags: string[];
  sentiment_heuristic: "BULLISH" | "BEARISH" | "NEUTRAL" | string;
}

export interface NewsSourceStatus {
  source: string;
  status: "ok" | "error" | string;
  count: number;
  error: string | null;
}

export interface NewsResponse {
  fetched_at_utc: string;
  cached: boolean;
  sources_status: NewsSourceStatus[];
  sentiment_note: string;
  total_items: number;
  items: NewsItem[];
}

export async function apiNewsLatest(params?: {
  q?: string;
  tag?: string;
  limit?: number;
}): Promise<NewsResponse> {
  const sp = new URLSearchParams();
  if (params?.q) sp.set("q", params.q);
  if (params?.tag && params.tag !== "ALL") sp.set("tag", params.tag);
  if (params?.limit) sp.set("limit", String(params.limit));
  const qs = sp.toString();
  return apiRequest(`/api/v1/news/latest${qs ? `?${qs}` : ""}`);
}
