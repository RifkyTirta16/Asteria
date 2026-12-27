/** Klien API bersama untuk frontend Asteria (Fase 8).
 *
 * - Menggunakan endpoint relatif `/api/v1/*` (Next.js rewrite → backend FastAPI di :8000).
 * - Mengirim `credentials: "include"` agar cookie httpOnly (access/refresh token) ikut serta.
 * - Menambahkan header `csrf-token` dari cookie `asteria_csrf_token` pada request yang mengubah state.
 * - Perbarui sesi satu kali saat akses kedaluwarsa. Halaman publik tetap bisa dibuka.
 */

import { getCookie } from "../cookies";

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

async function handleResponse<T>(res: Response): Promise<T> {
  let body: unknown = null;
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
    const reason = body && typeof body === "object" && "detail" in body ? body.detail : undefined;
    const detail = Array.isArray(reason)
      ? reason.map((item) => item.msg).join(", ")
      : typeof reason === "string"
        ? reason
        : undefined;
    const err: ApiError = Object.assign(new Error(detail ?? `Request failed (${res.status})`), {
      status: res.status,
      detail,
    });
    throw err;
  }
  return body as T;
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
      method: "POST",
      credentials: "include",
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
  const next = task.finally(() => {
    refreshing = undefined;
  });
  refreshing = next;
  return next;
}

export async function apiRequest<T = unknown>(
  path: string,
  {
    method = "GET",
    body,
    headers,
    signal,
  }: { method?: string; body?: unknown; headers?: Record<string, string>; signal?: AbortSignal } = {},
): Promise<T> {
  const url = `${API_BASE}${path}`;
  const previous = csrfToken();
  const send = () =>
    fetch(url, {
      method,
      headers: { "content-type": "application/json", ...requestHeaders(method, headers) },
      credentials: "include",
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  let res = await send();
  if (path === "/api/v1/auth/login" && res.ok) guestUntil = 0;
  const skipRefresh = ["/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/refresh"].includes(path);
  if (typeof window !== "undefined" && res.status === 401 && !skipRefresh && (await renewSession(previous))) {
    res = await send(); // read the rotated CSRF cookie again
  }
  return handleResponse<T>(res);
}

export function apiErrorDetail(error: unknown): string | undefined {
  if (error && typeof error === "object" && "detail" in error && typeof error.detail === "string") {
    return error.detail;
  }
}

export function apiErrorStatus(error: unknown): number | undefined {
  if (error && typeof error === "object" && "status" in error && typeof error.status === "number") {
    return error.status;
  }
}
