"use client";

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import {
  apiErrorDetail,
  apiErrorStatus,
  apiHealth,
  apiMarketsLatest,
  apiPortfolio,
  apiReady,
  type HealthResponse,
  type MarketQuote,
  type Portfolio,
  type ReadyResponse,
} from "@/lib/api";
import {
  deriveOverallPosture,
  evaluateMarketFreshness,
  MISSION_CONTROL_POLL_MS,
  type MarketFreshnessSummary,
  type OverallPosture,
  type ProbePhase,
  type SessionAccessState,
} from "@/lib/mission-control";
import { useDataRefresh } from "@/lib/use-data-refresh";
import { useMarketStream } from "@/lib/use-market-stream";

function subscribeOnline(onStoreChange: () => void): () => void {
  window.addEventListener("online", onStoreChange);
  window.addEventListener("offline", onStoreChange);
  return () => {
    window.removeEventListener("online", onStoreChange);
    window.removeEventListener("offline", onStoreChange);
  };
}

function getOnlineSnapshot(): boolean {
  return typeof navigator === "undefined" ? true : navigator.onLine;
}

function getOnlineServerSnapshot(): boolean {
  return true;
}

function subscribeVisibility(onStoreChange: () => void): () => void {
  document.addEventListener("visibilitychange", onStoreChange);
  return () => {
    document.removeEventListener("visibilitychange", onStoreChange);
  };
}

function getHiddenSnapshot(): boolean {
  return typeof document === "undefined" ? false : document.hidden;
}

function getHiddenServerSnapshot(): boolean {
  return false;
}

function describeProbeError(err: unknown, routeLabel: string): string {
  const status = apiErrorStatus(err);
  if (status === 404) {
    return `Rute ${routeLabel} tidak tersedia pada proxy web aktif (HTTP 404).`;
  }
  if (status !== undefined) {
    const detail = apiErrorDetail(err);
    return detail ? `HTTP ${status}: ${detail}` : `Permintaan ${routeLabel} gagal (HTTP ${status}).`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return `Tidak dapat menjangkau ${routeLabel}.`;
}

export interface MissionControlState {
  isOnline: boolean;
  isTabHidden: boolean;
  wsConnected: boolean;
  isRefreshing: boolean;
  lastCheckedAt: string | null;
  lastReadySuccessAt: string | null;
  nowMs: number | null;
  healthPhase: ProbePhase;
  health: HealthResponse | null;
  healthError: string | null;
  readyPhase: ProbePhase;
  ready: ReadyResponse | null;
  readyError: string | null;
  marketsPhase: ProbePhase;
  marketsError: string | null;
  freshness: MarketFreshnessSummary;
  portfolioPhase: ProbePhase;
  portfolio: Portfolio | null;
  portfolioError: string | null;
  portfolioVerifiedAt: string | null;
  sessionState: SessionAccessState;
  accountSwitchedNotice: string | null;
  posture: OverallPosture;
  refreshNow: () => Promise<void>;
}

export function useMissionControl(): MissionControlState {
  const isOnline = useSyncExternalStore(subscribeOnline, getOnlineSnapshot, getOnlineServerSnapshot);
  const isTabHidden = useSyncExternalStore(subscribeVisibility, getHiddenSnapshot, getHiddenServerSnapshot);

  const [isRefreshing, setIsRefreshing] = useState(false);
  const [lastCheckedAt, setLastCheckedAt] = useState<string | null>(null);
  const [lastReadySuccessAt, setLastReadySuccessAt] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number | null>(null);

  const [healthPhase, setHealthPhase] = useState<ProbePhase>("loading");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  const [readyPhase, setReadyPhase] = useState<ProbePhase>("loading");
  const [ready, setReady] = useState<ReadyResponse | null>(null);
  const [readyError, setReadyError] = useState<string | null>(null);

  const [marketsPhase, setMarketsPhase] = useState<ProbePhase>("loading");
  const [markets, setMarkets] = useState<Record<string, MarketQuote> | null>(null);
  const [marketsError, setMarketsError] = useState<string | null>(null);

  const [portfolioPhase, setPortfolioPhase] = useState<ProbePhase>("loading");
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [portfolioError, setPortfolioError] = useState<string | null>(null);
  const [portfolioVerifiedAt, setPortfolioVerifiedAt] = useState<string | null>(null);
  const [sessionState, setSessionState] = useState<SessionAccessState>("loading");
  const [accountSwitchedNotice, setAccountSwitchedNotice] = useState<string | null>(null);

  const inFlightRef = useRef(false);
  const mountedRef = useRef(true);
  const hadAuthSessionRef = useRef(false);
  const activeUserIdRef = useRef<number | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const clearPrivateAccountData = useCallback((nextSession: "unauthenticated" | "expired") => {
    activeUserIdRef.current = null;
    setPortfolio(null);
    setPortfolioVerifiedAt(null);
    setPortfolioError(null);
    setPortfolioPhase("ready");
    setAccountSwitchedNotice(null);
    setSessionState(nextSession);
  }, []);

  // Immediately clear private account data when session expires globally
  useEffect(() => {
    const onSessionExpired = () => {
      if (!mountedRef.current) return;
      clearPrivateAccountData(hadAuthSessionRef.current ? "expired" : "unauthenticated");
    };
    window.addEventListener("asteria-session-expired", onSessionExpired);
    return () => {
      window.removeEventListener("asteria-session-expired", onSessionExpired);
    };
  }, [clearPrivateAccountData]);

  // Keep local relative age clocks accurate while visible; pause while hidden
  useEffect(() => {
    if (isTabHidden) return;
    const id = setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => clearInterval(id);
  }, [isTabHidden]);

  const refreshAll = useCallback(async () => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    setIsRefreshing(true);
    try {
      const [healthRes, readyRes, marketsRes, portfolioRes] = await Promise.allSettled([
        apiHealth(),
        apiReady(),
        apiMarketsLatest(),
        apiPortfolio(),
      ]);

      if (!mountedRef.current) return;
      const checkedMs = Date.now();
      const checkedIso = new Date(checkedMs).toISOString();
      setNowMs(checkedMs);
      setLastCheckedAt(checkedIso);

      // 1. GET /healthz
      if (healthRes.status === "fulfilled") {
        setHealth(healthRes.value);
        setHealthError(null);
        setHealthPhase("ready");
      } else {
        setHealth(null);
        setHealthError(describeProbeError(healthRes.reason, "/healthz"));
        setHealthPhase("error");
      }

      // 2. GET /readyz
      if (readyRes.status === "fulfilled" && readyRes.value.status === "ready") {
        setReady(readyRes.value);
        setReadyError(null);
        setReadyPhase("ready");
        setLastReadySuccessAt(checkedIso);
      } else if (readyRes.status === "fulfilled") {
        setReady(readyRes.value);
        setReadyError(`Status kesiapan tidak terduga: ${readyRes.value.status || "unknown"}.`);
        setReadyPhase("error");
      } else {
        setReady(null);
        setReadyError(describeProbeError(readyRes.reason, "/readyz"));
        setReadyPhase("error");
      }

      // 3. GET /api/v1/markets/latest
      if (marketsRes.status === "fulfilled") {
        setMarkets(marketsRes.value);
        setMarketsError(null);
        setMarketsPhase("ready");
      } else {
        setMarkets(null);
        setMarketsError(describeProbeError(marketsRes.reason, "/api/v1/markets/latest"));
        setMarketsPhase("error");
      }

      // 4. GET /api/v1/portfolio (private, auth-gated, wiped on session change/expiry)
      if (portfolioRes.status === "fulfilled") {
        const nextPortfolio = portfolioRes.value;
        const prevUserId = activeUserIdRef.current;
        if (prevUserId !== null && nextPortfolio.user_id !== prevUserId) {
          setPortfolio(null);
          setAccountSwitchedNotice(
            "Sesi akun berubah — data akun sebelumnya dibersihkan dan diganti dengan sesi aktif.",
          );
        } else {
          setAccountSwitchedNotice(null);
        }
        hadAuthSessionRef.current = true;
        activeUserIdRef.current = nextPortfolio.user_id;
        setPortfolio(nextPortfolio);
        setPortfolioVerifiedAt(checkedIso);
        setPortfolioError(null);
        setPortfolioPhase("ready");
        setSessionState("authenticated");
      } else {
        const status = apiErrorStatus(portfolioRes.reason);
        if (status === 401) {
          clearPrivateAccountData(hadAuthSessionRef.current ? "expired" : "unauthenticated");
        } else {
          setPortfolio(null);
          setPortfolioVerifiedAt(null);
          setPortfolioError(describeProbeError(portfolioRes.reason, "/api/v1/portfolio"));
          setPortfolioPhase("error");
          if (hadAuthSessionRef.current) {
            setSessionState("authenticated");
          }
        }
      }
    } finally {
      inFlightRef.current = false;
      if (mountedRef.current) {
        setIsRefreshing(false);
      }
    }
  }, [clearPrivateAccountData]);

  useDataRefresh(refreshAll, MISSION_CONTROL_POLL_MS);

  const handleStreamSnapshot = useCallback(() => {
    if (typeof document !== "undefined" && document.hidden) return;
    void refreshAll();
  }, [refreshAll]);

  const wsConnected = useMarketStream(handleStreamSnapshot);

  // Trigger a fresh check when browser connectivity transitions back online
  useEffect(() => {
    const onOnline = () => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refreshAll();
    };
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("online", onOnline);
    };
  }, [refreshAll]);

  const freshness = useMemo(
    () => evaluateMarketFreshness(markets, nowMs, marketsPhase),
    [markets, nowMs, marketsPhase],
  );

  const posture = useMemo(
    () =>
      deriveOverallPosture({
        isOnline,
        healthPhase,
        health,
        readyPhase,
        ready,
        freshness,
      }),
    [isOnline, healthPhase, health, readyPhase, ready, freshness],
  );

  return {
    isOnline,
    isTabHidden,
    wsConnected,
    isRefreshing,
    lastCheckedAt,
    lastReadySuccessAt,
    nowMs,
    healthPhase,
    health,
    healthError,
    readyPhase,
    ready,
    readyError,
    marketsPhase,
    marketsError,
    freshness,
    portfolioPhase,
    portfolio,
    portfolioError,
    portfolioVerifiedAt,
    sessionState,
    accountSwitchedNotice,
    posture,
    refreshNow: refreshAll,
  };
}
