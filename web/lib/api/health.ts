import { apiRequest } from "./client";

export async function apiHealth(): Promise<{
  status: "ok";
  redis_connected: boolean;
  database_backend: "sqlite" | "postgresql";
}> {
  return apiRequest("/healthz");
}

export async function apiReady(): Promise<{ status: "ready" }> {
  return apiRequest("/readyz");
}
