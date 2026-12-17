/** Klien API bersama untuk frontend Asteria (Fase 8).
 *
 * - Menggunakan endpoint relatif `/api/v1/*` (Next.js rewrite → backend FastAPI di :8000).
 * - Mengirim `credentials: "include"` agar cookie httpOnly (access/refresh token) ikut serta.
 * - Menambahkan header `csrf-token` dari cookie `asteria_csrf_token` pada request yang mengubah state.
 * - Perbarui sesi satu kali saat akses kedaluwarsa. Halaman publik tetap bisa dibuka.
 */

import { getCookie } from "./cookies";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

const CSRF_COOKIE_NAME = "asteria_csrf_token";

function csrfToken(): string {
  if (typeof document === "undefined") return "";
  return getCookie(CSRF_COOKIE_NAME) || "";
}

export interface ApiError extends Error {
  status: number;
  detail?: string;
}

async function handleResponse(res: Response): Promise<any> {
  let body: any = null;
  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      body = await res.json();
    } catch {
      body = null;
    }
  } else {
    body = await res.text();
  }
  if (!res.ok) {
    const reason = body && typeof body === "object" ? body.detail : undefined;
    const detail = Array.isArray(reason)
      ? reason.map((item) => item.msg).join(", ")
      : typeof reason === "string" ? reason : undefined;
    const err: ApiError = Object.assign(new Error(detail ?? `Request failed (${res.status})`), {
      status: res.status,
      detail,
    });
    throw err;
  }
  return body;
}

function requestHeaders(method: string, extra: Record<string, string> = {}): HeadersInit {
  const headers: Record<string, string> = { ...extra };
  if (method !== "GET" && method !== "HEAD") {
    const token = csrfToken();
    if (token) headers["csrf-token"] = token;
  }
  return headers;
}

// All concurrent 401s share one single-use refresh. Coordinate other tabs when
// Web Locks is available. Never retry transport failures or CSRF rejections.
let refreshing: Promise<boolean> | undefined;
let guestUntil = 0;

function renewSession(previous: string): Promise<boolean> {
  if (refreshing) return refreshing;
  async function rotate() {
    const current = csrfToken();
    if (current && current !== previous) return true;
    if (!current && Date.now() < guestUntil) return false;
    const response = await fetch(API_BASE + "/api/v1/auth/refresh", {
      method: "POST", credentials: "include",
    });
    if (response.status === 401) {
      guestUntil = Date.now() + 30000;
      window.dispatchEvent(new Event("asteria-session-expired"));
    }
    if (!response.ok && response.status !== 401) await handleResponse(response);
    return response.ok;
  }
  const task: Promise<boolean> = navigator.locks
    ? navigator.locks.request("asteria-session-refresh", rotate).then((v) => Boolean(v))
    : rotate();
  const next = task.finally(() => { refreshing = undefined; });
  refreshing = next;
  return next;
}

export async function apiRequest(
  path: string,
  { method = "GET", body, headers }: { method?: string; body?: any; headers?: Record<string, string> } = {}
): Promise<any> {
  const url = `${API_BASE}${path}`;
  const previous = csrfToken();
  const send = () => fetch(url, {
    method,
    headers: { "content-type": "application/json", ...requestHeaders(method, headers) },
    credentials: "include",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let res = await send();
  if (path === "/api/v1/auth/login" && res.ok) guestUntil = 0;
  const skipRefresh = ["/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/refresh"].includes(path);
  if (typeof window !== "undefined" && res.status === 401 && !skipRefresh && await renewSession(previous)) {
    res = await send(); // read the rotated CSRF cookie again
  }
  return handleResponse(res);
}

// ---------------------------------------------------------------------------
// Auth
// ---------------------------------------------------------------------------

export interface AuthUser {
  user_id: number;
  email: string;
  role: string;
  status: string;
  paper_trading_only: boolean;
  live_execution_hard_disabled: boolean;
}

export async function apiLogin(email: string, password: string): Promise<AuthUser> {
  const data = await apiRequest("/api/v1/auth/login", {
    method: "POST",
    body: { email, password },
  });
  return data;
}

export async function apiRegister(email: string, password: string): Promise<any> {
  return apiRequest("/api/v1/auth/register", { method: "POST", body: { email, password } });
}

export async function apiLogout(): Promise<any> {
  return apiRequest("/api/v1/auth/logout", { method: "POST" });
}

export async function apiMe(): Promise<AuthUser> {
  return apiRequest("/api/v1/auth/me");
}

export async function apiRefresh(): Promise<any> {
  return apiRequest("/api/v1/auth/refresh", { method: "POST" });
}

// ---------------------------------------------------------------------------
// Market & Whale (shared market plane)
// ---------------------------------------------------------------------------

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

export async function apiMarketsOverview(): Promise<OverviewResponse> {
  return apiRequest("/api/v1/markets/overview");
}

export async function apiMarketCandles(
  symbol: string,
  interval: "1m" | "5m" | "15m" | "1h" | "4h" | "1d" = "1h",
  limit = 120
): Promise<CandlesResponse> {
  return apiRequest(
    `/api/v1/markets/${encodeURIComponent(symbol)}/candles?interval=${encodeURIComponent(interval)}&limit=${limit}`
  );
}

export async function apiMarketsLatest(): Promise<Record<string, MarketQuote>> {
  const data = await apiRequest("/api/v1/markets/latest");
  return data.markets || {};
}

export async function apiMarketHistory(symbol: string, limit = 200): Promise<MarketHistoryPoint[]> {
  const data = await apiRequest(`/api/v1/markets/${encodeURIComponent(symbol)}/history?limit=${limit}`);
  return data.history || [];
}

export async function apiWhalesLatest(limit = 50): Promise<any> {
  return apiRequest(`/api/v1/whales/latest?limit=${limit}`);
}

export async function apiWhalesDeltas(limit = 50, symbol?: string): Promise<any> {
  const query = symbol ? `?limit=${limit}&symbol=${encodeURIComponent(symbol)}` : `?limit=${limit}`;
  return apiRequest(`/api/v1/whales/deltas${query}`);
}

// ---------------------------------------------------------------------------
// Gelombang 2: Full-Universe Screener, Live L2 Ladder, Quant Analytics & News
// ---------------------------------------------------------------------------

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

export async function apiMarketOrderbook(
  symbol: string,
  live = true,
  depth = 5
): Promise<OrderbookResponse> {
  return apiRequest(
    `/api/v1/markets/${encodeURIComponent(symbol)}/orderbook?live=${live ? "true" : "false"}&depth=${depth}`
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
  limit = 120
): Promise<AnalyticsMatrixResponse> {
  return apiRequest(
    `/api/v1/analytics/matrix?symbols=${encodeURIComponent(symbols.join(","))}&interval=${encodeURIComponent(interval)}&limit=${limit}`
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

// ---------------------------------------------------------------------------
// Gelombang 3: Per-User Watchlist & Deterministic Alert Engine
// ---------------------------------------------------------------------------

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

export async function apiWatchlistAdd(symbol: string, note = ""): Promise<any> {
  return apiRequest("/api/v1/watchlist", { method: "POST", body: { symbol, note } });
}

export async function apiWatchlistRemove(symbol: string): Promise<any> {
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
  const data = await apiRequest("/api/v1/alerts/rules");
  return data.rules || [];
}

export async function apiAlertRuleCreate(payload: {
  symbol: string;
  condition: AlertCondition;
  threshold: number;
  note?: string;
  cooldown_seconds?: number;
}): Promise<any> {
  return apiRequest("/api/v1/alerts/rules", { method: "POST", body: payload });
}

export async function apiAlertRuleToggle(ruleId: number, isActive: boolean): Promise<any> {
  return apiRequest(`/api/v1/alerts/rules/${ruleId}`, {
    method: "PATCH",
    body: { is_active: isActive },
  });
}

export async function apiAlertRuleDelete(ruleId: number): Promise<any> {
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

// ---------------------------------------------------------------------------
// AI Desk
// ---------------------------------------------------------------------------

export interface DebateRequest {
  symbol: string;
  mode?: "deterministic" | "byok" | "gemini" | "openai" | "deepseek" | "ollama";
  provider?: string;
  strategy_profile?:
    | "regime_filtered"
    | "baseline_legacy"
    | "range_mean_reversion"
    | "structural_trend_v2";
  leverage?: number;
  allow_live_fetch?: boolean;
}

export interface DebateResult {
  symbol: string;
  mode: string;
  strategy_profile?: string;
  mark_price?: number;
  verdict: string;
  analyst?: any;
  skeptic?: any;
  proposal?: any;
  notes?: string[];
  decision: any;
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
  const data = await apiRequest(`/api/v1/desk/history?limit=${limit}`);
  return data.debates || [];
}

// ---------------------------------------------------------------------------
// Paper Portfolio
// ---------------------------------------------------------------------------

export interface PaperPosition {
  id: number;
  symbol: string;
  side: string;
  size_coins: number;
  entry_price: number;
  mark_price?: number;
  stop_loss?: number | null;
  take_profit?: number | null;
  liquidation_price?: number | null;
  margin_locked_usd: number;
  unrealized_pnl_usd: number;
  opened_at_utc: string;
}

export interface TradeJournal {
  strategy_tag: string;
  emotion_tag: string;
  notes: string;
  updated_at?: string;
}

export interface ClosedTrade {
  id?: number;
  symbol: string;
  side: string;
  realized_pnl_usd: number;
  total_fee_usd: number;
  total_funding_usd?: number;
  close_reason: string;
  closed_at_utc: string;
  journal?: TradeJournal | null;
}

export interface PortfolioPerformance {
  total_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  profit_factor: number | null;
  expectancy_usd: number;
  gross_profit_usd: number;
  gross_loss_usd: number;
  total_fees_usd: number;
  net_realized_pnl_usd: number;
  max_drawdown_pct: number;
  close_reason_counts: Record<string, number>;
}

export interface EquityCurvePoint {
  time: number;
  equity: number;
  label?: string;
}

export interface Portfolio {
  account_id: number;
  user_id: number;
  name: string;
  initial_equity: number;
  cash_balance: number;
  equity_usd: number;
  peak_equity: number;
  kill_switch_active: boolean;
  risk_config: any;
  positions: PaperPosition[];
  recent_trades: ClosedTrade[];
  performance?: PortfolioPerformance;
  equity_curve?: EquityCurvePoint[];
  paper_trading_only: boolean;
}

export async function apiPortfolio(): Promise<Portfolio> {
  return apiRequest("/api/v1/portfolio");
}

export async function apiPortfolioReset(): Promise<any> {
  return apiRequest("/api/v1/portfolio/reset", { method: "POST" });
}

export async function apiPortfolioMarkToMarket(): Promise<{
  checked_positions: number;
  auto_closed_count: number;
  closed_trades: Array<{
    id: number;
    symbol: string;
    side: string;
    close_reason: string;
    realized_pnl_usd: number;
    total_fee_usd: number;
    closed_at_utc: string;
  }>;
  kill_switch_active: boolean;
  cash_balance: number;
}> {
  return apiRequest("/api/v1/portfolio/mark-to-market", { method: "POST" });
}

export async function apiPortfolioSaveJournal(
  tradeId: number,
  payload: { strategy_tag: string; emotion_tag: string; notes: string }
): Promise<TradeJournal & { closed_trade_id: number }> {
  return apiRequest(`/api/v1/portfolio/trades/${tradeId}/journal`, {
    method: "PUT",
    body: payload,
  });
}

export async function apiSetKillSwitch(active: boolean): Promise<{ status: string; kill_switch_active: boolean }> {
  return apiRequest("/api/v1/portfolio/kill-switch", { method: "POST", body: { active } });
}

export async function apiClosePosition(positionId: number): Promise<any> {
  return apiRequest(`/api/v1/portfolio/positions/${positionId}/close`, { method: "POST" });
}

// ---------------------------------------------------------------------------
// 1-Click Paper Copilot
// ---------------------------------------------------------------------------

export interface CopilotPrepareRequest {
  symbol: string;
  side: "LONG" | "SHORT";
  leverage?: number;
  allow_live_fetch?: boolean;
}

export interface CopilotTicket {
  ticket_id: string;
  confirm_token: string;
  symbol: string;
  side: string;
  status: string;
  prepared_mark_price?: number;
  stop_loss?: number;
  take_profit?: number;
  approved_leverage?: number;
  position_size_coins?: number;
  margin_required_usd?: number;
  estimated_liquidation_price?: number | null;
  max_loss_usd?: number;
  expires_at: string;
  ttl_seconds: number;
  paper_only: boolean;
  live_execution_blocked: boolean;
}

export async function apiCopilotPrepare(req: CopilotPrepareRequest): Promise<CopilotTicket> {
  return apiRequest("/api/v1/copilot/prepare", { method: "POST", body: req });
}

export interface CopilotConfirmRequest {
  ticket_id: string;
  confirm_token: string;
}

export async function apiCopilotConfirm(req: CopilotConfirmRequest): Promise<any> {
  return apiRequest("/api/v1/copilot/confirm", { method: "POST", body: req });
}

export async function apiCopilotCancel(req: CopilotConfirmRequest): Promise<any> {
  return apiRequest("/api/v1/copilot/cancel", { method: "POST", body: req });
}

// ---------------------------------------------------------------------------
// Settings (risk corridor + BYOK)
// ---------------------------------------------------------------------------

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
  const data = await apiRequest("/api/v1/settings/byok");
  return data.credentials || [];
}

export async function apiSettingsByok(req: ByokRequest): Promise<any> {
  return apiRequest("/api/v1/settings/byok", { method: "POST", body: req });
}

export async function apiSettingsByokDelete(provider: string): Promise<any> {
  return apiRequest(`/api/v1/settings/byok/${provider}`, { method: "DELETE" });
}

// ---------------------------------------------------------------------------
// Research & Graduation Gate
// ---------------------------------------------------------------------------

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
    regime_filtered_is?: any;
    regime_filtered_oos?: {
      net_return_pct?: number | null;
      profit_factor?: number | null;
      expectancy_usd?: number | null;
      max_drawdown_pct?: number | null;
      total_trades?: number | null;
      buy_and_hold_return_pct?: number | null;
    };
    regime_filtered_overall?: any;
    baseline_legacy_is?: any;
    baseline_legacy_oos?: {
      net_return_pct?: number | null;
      profit_factor?: number | null;
      max_drawdown_pct?: number | null;
      total_trades?: number | null;
    };
    baseline_legacy_overall?: any;
  } | null;
  trade_regime_breakdown?: any;
  multi_fold?: any;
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
  in_sample?: any;
  out_of_sample?: any;
  overall?: any;
  trade_regime_overall?: Record<string, any>;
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
      profile_summaries: Record<string, any>;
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

export async function apiCreateBacktest(body?: {symbol: string; strategy_profile: string; days: number}): Promise<{ job_id: string; status: string }> {
  return apiRequest("/api/v1/backtests", { method: "POST", body });
}

export async function apiGetBacktest(job_id: string): Promise<any> {
  return apiRequest(`/api/v1/backtests/${job_id}`);
}

// ---------------------------------------------------------------------------
// Health
// ---------------------------------------------------------------------------

export async function apiHealth(): Promise<any> {
  return apiRequest("/healthz");
}

export async function apiReady(): Promise<any> {
  return apiRequest("/readyz");
}
