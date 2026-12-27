import { apiRequest } from "./client";

export interface HealthResponse {
  status: string;
  paper_trading_only?: boolean;
  live_execution_hard_disabled?: boolean;
  redis_connected: boolean;
  database_backend: "sqlite" | "postgresql" | string;
  service?: string;
}

export interface ReadyResponse {
  status: string;
  paper_trading_only?: boolean;
  live_execution_hard_disabled?: boolean;
}

export async function apiHealth(): Promise<HealthResponse> {
  return apiRequest<HealthResponse>("/healthz");
}

export async function apiReady(): Promise<ReadyResponse> {
  return apiRequest<ReadyResponse>("/readyz");
}
