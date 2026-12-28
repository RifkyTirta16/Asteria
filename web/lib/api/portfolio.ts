import type { RiskConfig } from "./settings";
import { apiRequest } from "./client";

interface PaperConfirmation {
  status: "confirmed_paper";
  ticket_id: string;
  position_id: number;
  symbol: string;
  side: "LONG" | "SHORT";
  entry_price: number;
  size_coins: number;
  margin_locked_usd: number;
  drift_bps: number;
  message: string;
}

interface ClosedPositionReceipt {
  status: "closed_paper";
  position_id: number;
  trade_id: number;
  symbol: string;
  side: "LONG" | "SHORT";
  realized_pnl_usd: number;
  total_fee_usd: number;
  cash_balance: number;
}

export interface PaperPosition {
  id: number;
  symbol: string;
  side: string;
  size_coins: number;
  entry_price: number;
  mark_price?: number;
  mark_stale?: boolean;
  funding_usd?: number;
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
  risk_config: Partial<RiskConfig>;
  positions: PaperPosition[];
  recent_trades: ClosedTrade[];
  performance?: PortfolioPerformance;
  equity_curve?: EquityCurvePoint[];
  paper_trading_only: boolean;
}

export async function apiPortfolio(): Promise<Portfolio> {
  return apiRequest("/api/v1/portfolio");
}

export async function apiPortfolioReset(): Promise<{ status: "ok"; message: string }> {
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
  payload: { strategy_tag: string; emotion_tag: string; notes: string },
): Promise<TradeJournal & { closed_trade_id: number }> {
  return apiRequest(`/api/v1/portfolio/trades/${tradeId}/journal`, {
    method: "PUT",
    body: payload,
  });
}

export async function apiSetKillSwitch(
  active: boolean,
): Promise<{ status: string; kill_switch_active: boolean }> {
  return apiRequest("/api/v1/portfolio/kill-switch", { method: "POST", body: { active } });
}

export async function apiClosePosition(positionId: number): Promise<ClosedPositionReceipt> {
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

export async function apiCopilotConfirm(req: CopilotConfirmRequest): Promise<PaperConfirmation> {
  return apiRequest("/api/v1/copilot/confirm", { method: "POST", body: req });
}

export async function apiCopilotCancel(req: CopilotConfirmRequest): Promise<{ status: "cancelled" }> {
  return apiRequest("/api/v1/copilot/cancel", { method: "POST", body: req });
}
