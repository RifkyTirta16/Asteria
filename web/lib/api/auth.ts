import { apiRequest } from "./client";

type AuthSession = { status: "ok"; user_id: number; email: string };

export interface AuthUser {
  user_id: number;
  email: string;
  role: string;
  status: string;
  paper_trading_only: boolean;
  live_execution_hard_disabled: boolean;
}

export async function apiLogin(email: string, password: string): Promise<AuthSession> {
  const data = await apiRequest<AuthSession>("/api/v1/auth/login", {
    method: "POST",
    body: { email, password },
  });
  return data;
}

export async function apiRegister(email: string, password: string): Promise<AuthSession> {
  return apiRequest("/api/v1/auth/register", { method: "POST", body: { email, password } });
}

export async function apiLogout(): Promise<{ status: "ok" }> {
  return apiRequest("/api/v1/auth/logout", { method: "POST" });
}

export async function apiMe(): Promise<AuthUser> {
  return apiRequest("/api/v1/auth/me");
}

export async function apiRefresh(): Promise<{ status: "ok" }> {
  return apiRequest("/api/v1/auth/refresh", { method: "POST" });
}
