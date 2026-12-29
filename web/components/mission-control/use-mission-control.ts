"use client";

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import {
  apiAutomationAction,
  apiAutomationEvents,
  apiAutomationStatus,
  apiErrorDetail,
  apiErrorStatus,
  apiHealth,
  apiMarketsLatest,
  apiMonitoringStatus,
  apiPortfolio,
  apiReady,
  createAutomationRequestId,
  isMonitoringStatusResponse,
  type AutomationAction,
  type AutomationEventItem,
  type AutomationMode,
  type AutomationStatusResponse,
  type HealthResponse,
  type MarketQuote,
  type MonitoringStatusResponse,
  type Portfolio,
  type ReadyResponse,
} from "@/lib/api";
import { subscribeBFCacheRestore, subscribeSessionEnded } from "@/lib/session-sync";
import {
  AUTOMATION_EVENTS_PAGE_LIMIT,
  deriveOverallPosture,
  evaluateHeartbeatFreshness,
  evaluateMarketFreshness,
  mergeAutomationEvents,
  MISSION_CONTROL_POLL_MS,
  type AutomationPhase,
  type HeartbeatFreshnessSummary,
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

function isUnsupportedC2Status(status: number | undefined): boolean {
  return status === 404 || status === 501;
}

function isAbortOrTimeout(err: unknown): boolean {
  return err instanceof Error && (err.name === "AbortError" || err.name === "TimeoutError");
}

export interface PendingAutomationAction {
  action: AutomationAction;
  requestId: string;
  expectedVersion: number;
  acknowledgeEmergencyStop: boolean;
  mode?: AutomationMode;
}

export interface ActionFeedback {
  tone: "ok" | "degraded" | "error";
  title: string;
  detail: string;
  requestId?: string;
  canRetrySameId?: boolean;
  needsReload?: boolean;
}

export interface MissionControlState {
  isOnline: boolean;
  isTabHidden: boolean;
  wsConnected: boolean;
  isRefreshing: boolean;
  lastCheckedAt: string | null;
  lastReadySuccessAt: string | null;
  consecutiveFailures: number;
  recoveryCount: number;
  lastDisconnectedAt: string | null;
  lastRecoveredAt: string | null;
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
  automationPhase: AutomationPhase;
  automationStatus: AutomationStatusResponse | null;
  automationError: string | null;
  monitoringPhase: AutomationPhase;
  monitoringStatus: MonitoringStatusResponse | null;
  monitoringError: string | null;
  heartbeat: HeartbeatFreshnessSummary;
  eventsPhase: AutomationPhase;
  events: AutomationEventItem[];
  eventsNextCursor: string | null;
  eventsError: string | null;
  isLoadingMoreEvents: boolean;
  loadMoreEventsError: string | null;
  actionBusy: boolean;
  activeAction: AutomationAction | null;
  pendingAction: PendingAutomationAction | null;
  actionFeedback: ActionFeedback | null;
  forbiddenActions: readonly AutomationAction[];
  posture: OverallPosture;
  refreshNow: () => Promise<void>;
  loadMoreEvents: () => Promise<void>;
  executeAction: (
    action: AutomationAction,
    options?: { acknowledgeEmergencyStop?: boolean; mode?: AutomationMode },
  ) => Promise<boolean>;
  retryPendingAction: () => Promise<boolean>;
}

export function useMissionControl(): MissionControlState {
  const isOnline = useSyncExternalStore(subscribeOnline, getOnlineSnapshot, getOnlineServerSnapshot);
  const isTabHidden = useSyncExternalStore(subscribeVisibility, getHiddenSnapshot, getHiddenServerSnapshot);

  const [isRefreshing, setIsRefreshing] = useState(false);
  const [lastCheckedAt, setLastCheckedAt] = useState<string | null>(null);
  const [lastReadySuccessAt, setLastReadySuccessAt] = useState<string | null>(null);
  const [consecutiveFailures, setConsecutiveFailures] = useState(0);
  const [recoveryCount, setRecoveryCount] = useState(0);
  const [lastDisconnectedAt, setLastDisconnectedAt] = useState<string | null>(null);
  const [lastRecoveredAt, setLastRecoveredAt] = useState<string | null>(null);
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

  const [automationPhase, setAutomationPhase] = useState<AutomationPhase>("idle");
  const [automationStatus, setAutomationStatus] = useState<AutomationStatusResponse | null>(null);
  const [automationError, setAutomationError] = useState<string | null>(null);

  const [monitoringPhase, setMonitoringPhase] = useState<AutomationPhase>("idle");
  const [monitoringStatus, setMonitoringStatus] = useState<MonitoringStatusResponse | null>(null);
  const [monitoringError, setMonitoringError] = useState<string | null>(null);

  const [eventsPhase, setEventsPhase] = useState<AutomationPhase>("idle");
  const [events, setEvents] = useState<AutomationEventItem[]>([]);
  const [eventsNextCursor, setEventsNextCursor] = useState<string | null>(null);
  const [eventsError, setEventsError] = useState<string | null>(null);
  const [isLoadingMoreEvents, setIsLoadingMoreEvents] = useState(false);
  const [loadMoreEventsError, setLoadMoreEventsError] = useState<string | null>(null);

  const [actionBusy, setActionBusy] = useState(false);
  const [activeAction, setActiveAction] = useState<AutomationAction | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingAutomationAction | null>(null);
  const [actionFeedback, setActionFeedback] = useState<ActionFeedback | null>(null);
  const [forbiddenActions, setForbiddenActions] = useState<AutomationAction[]>([]);

  const inFlightRef = useRef(false);
  const loadingMoreRef = useRef(false);
  const actionInFlightRef = useRef(false);
  const consecutiveFailuresRef = useRef(0);
  const wasOfflineRef = useRef(false);
  const mountedRef = useRef(true);
  const hadAuthSessionRef = useRef(false);
  const activeUserIdRef = useRef<number | null>(null);
  const sessionGenerationRef = useRef(0);
  const c2UnavailableRef = useRef(false);
  const monitoringUnavailableRef = useRef(false);
  const monitoringLoadedOnceRef = useRef(false);
  const monitoringControllerRef = useRef<AbortController | null>(null);
  const hasLoadedMoreRef = useRef(false);
  const automationLoadedOnceRef = useRef(false);
  const lastStatusVersionRef = useRef<number | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      monitoringControllerRef.current?.abort();
      monitoringControllerRef.current = null;
    };
  }, []);

  const clearMonitoringData = useCallback((nextPhase: AutomationPhase) => {
    monitoringControllerRef.current?.abort();
    monitoringControllerRef.current = null;
    monitoringLoadedOnceRef.current = false;
    setMonitoringStatus(null);
    setMonitoringError(null);
    setMonitoringPhase(nextPhase);
  }, []);

  const clearAutomationData = useCallback((nextPhase: AutomationPhase) => {
    hasLoadedMoreRef.current = false;
    automationLoadedOnceRef.current = false;
    lastStatusVersionRef.current = null;
    setAutomationStatus(null);
    setAutomationError(null);
    setAutomationPhase(nextPhase);
    setEvents([]);
    setEventsNextCursor(null);
    setEventsError(null);
    setEventsPhase(nextPhase);
    setLoadMoreEventsError(null);
    setIsLoadingMoreEvents(false);
    setPendingAction(null);
    setActionFeedback(null);
    setForbiddenActions([]);
    setActiveAction(null);
    setActionBusy(false);
    actionInFlightRef.current = false;
  }, []);

  const clearPrivateAccountData = useCallback(
    (nextSession: "unauthenticated" | "expired") => {
      sessionGenerationRef.current += 1;
      activeUserIdRef.current = null;
      c2UnavailableRef.current = false;
      monitoringUnavailableRef.current = false;
      setPortfolio(null);
      setPortfolioVerifiedAt(null);
      setPortfolioError(null);
      setPortfolioPhase("ready");
      setAccountSwitchedNotice(null);
      setSessionState(nextSession);
      clearAutomationData("idle");
      clearMonitoringData("idle");
    },
    [clearAutomationData, clearMonitoringData],
  );

  // Immediately clear all private account + automation + monitoring data when session expires or logs out across tabs
  useEffect(() => {
    const onSessionExpired = () => {
      if (!mountedRef.current) return;
      clearPrivateAccountData(hadAuthSessionRef.current ? "expired" : "unauthenticated");
    };
    window.addEventListener("asteria-session-expired", onSessionExpired);
    const unsubscribeBroadcast = subscribeSessionEnded(onSessionExpired);
    return () => {
      window.removeEventListener("asteria-session-expired", onSessionExpired);
      unsubscribeBroadcast();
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

  const runRefresh = useCallback(
    async (forceC2Probe: boolean) => {
      if (inFlightRef.current) return;
      inFlightRef.current = true;
      setIsRefreshing(true);
      const startGeneration = sessionGenerationRef.current;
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
        const healthOk = healthRes.status === "fulfilled";
        const readyOk = readyRes.status === "fulfilled" && readyRes.value.status === "ready";
        if (readyOk) {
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

        // Track connection stability & recovery counters purely in memory (M9)
        if (!healthOk || !readyOk) {
          if (consecutiveFailuresRef.current === 0) {
            setLastDisconnectedAt(checkedIso);
          }
          consecutiveFailuresRef.current += 1;
          setConsecutiveFailures(consecutiveFailuresRef.current);
        } else {
          if (consecutiveFailuresRef.current > 0 || wasOfflineRef.current) {
            setRecoveryCount((count) => count + 1);
            setLastRecoveredAt(checkedIso);
          }
          wasOfflineRef.current = false;
          consecutiveFailuresRef.current = 0;
          setConsecutiveFailures(0);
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
        // Guard against a session expiry or logout that fired while the request was in-flight.
        if (startGeneration !== sessionGenerationRef.current) return;
        let authenticatedUserReady = false;
        let accountSwitched = false;
        if (portfolioRes.status === "fulfilled") {
          const nextPortfolio = portfolioRes.value;
          const prevUserId = activeUserIdRef.current;
          if (prevUserId !== null && nextPortfolio.user_id !== prevUserId) {
            accountSwitched = true;
            sessionGenerationRef.current += 1;
            c2UnavailableRef.current = false;
            monitoringUnavailableRef.current = false;
            clearAutomationData("loading");
            clearMonitoringData("loading");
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
          authenticatedUserReady = true;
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

        // 5. G2/G3 Automation + M8 Monitoring contract endpoints (strictly session-gated)
        if (!authenticatedUserReady) return;
        const generation = sessionGenerationRef.current;

        const shouldFetchC2 = !(c2UnavailableRef.current && !forceC2Probe && !accountSwitched);
        const shouldFetchMonitoring = !(
          monitoringUnavailableRef.current &&
          !forceC2Probe &&
          !accountSwitched
        );
        if (!shouldFetchC2 && !shouldFetchMonitoring) return;

        if (shouldFetchC2 && !automationLoadedOnceRef.current) {
          automationLoadedOnceRef.current = true;
          setAutomationPhase("loading");
          setEventsPhase("loading");
        }

        let monitoringSignal: AbortSignal | undefined;
        if (shouldFetchMonitoring) {
          monitoringControllerRef.current?.abort();
          const controller = new AbortController();
          monitoringControllerRef.current = controller;
          monitoringSignal = controller.signal;
          if (!monitoringLoadedOnceRef.current) {
            monitoringLoadedOnceRef.current = true;
            setMonitoringPhase("loading");
          }
        }

        const monitoringPromise = shouldFetchMonitoring
          ? apiMonitoringStatus({ signal: monitoringSignal })
          : null;

        const [autoStatusRes, autoEventsRes, monitoringRes] = await Promise.allSettled([
          shouldFetchC2 ? apiAutomationStatus() : Promise.resolve(null),
          shouldFetchC2
            ? apiAutomationEvents({ limit: AUTOMATION_EVENTS_PAGE_LIMIT })
            : Promise.resolve(null),
          monitoringPromise ?? Promise.resolve(null),
        ]);

        if (!mountedRef.current || generation !== sessionGenerationRef.current) return;

        const monitoringErrCode =
          monitoringRes.status === "rejected" ? apiErrorStatus(monitoringRes.reason) : undefined;
        if (monitoringErrCode === 401) {
          clearPrivateAccountData("expired");
          return;
        }

        // Handle GET /api/v1/monitoring/status independently from C2 automation
        if (shouldFetchMonitoring) {
          if (monitoringRes.status === "fulfilled" && monitoringRes.value !== null) {
            if (isMonitoringStatusResponse(monitoringRes.value)) {
              monitoringUnavailableRef.current = false;
              setMonitoringStatus(monitoringRes.value);
              setMonitoringError(null);
              setMonitoringPhase("ready");
            } else {
              // Ignore unexpected empty/non-M8 payloads safely without breaking Mission Control
              monitoringUnavailableRef.current = true;
              setMonitoringStatus(null);
              setMonitoringError(null);
              setMonitoringPhase("unavailable");
            }
          } else if (monitoringRes.status === "rejected") {
            if (isAbortOrTimeout(monitoringRes.reason) && monitoringSignal?.aborted) {
              // Aborted due to newer request or session switch; ignore quietly unless timed out
              if (monitoringRes.reason instanceof Error && monitoringRes.reason.name === "TimeoutError") {
                setMonitoringStatus(null);
                setMonitoringError(describeProbeError(monitoringRes.reason, "/api/v1/monitoring/status"));
                setMonitoringPhase("error");
              }
            } else if (isUnsupportedC2Status(monitoringErrCode)) {
              monitoringUnavailableRef.current = true;
              setMonitoringStatus(null);
              setMonitoringError(null);
              setMonitoringPhase("unavailable");
            } else {
              setMonitoringStatus(null);
              setMonitoringError(describeProbeError(monitoringRes.reason, "/api/v1/monitoring/status"));
              setMonitoringPhase("error");
            }
          }
        }

        if (!shouldFetchC2) return;

        const statusErrCode =
          autoStatusRes.status === "rejected" ? apiErrorStatus(autoStatusRes.reason) : undefined;
        const eventsErrCode =
          autoEventsRes.status === "rejected" ? apiErrorStatus(autoEventsRes.reason) : undefined;

        if (statusErrCode === 401 || eventsErrCode === 401) {
          clearPrivateAccountData("expired");
          return;
        }

        // Handle GET /api/v1/automation/status
        if (autoStatusRes.status === "fulfilled" && autoStatusRes.value !== null) {
          c2UnavailableRef.current = false;
          const nextStatus = autoStatusRes.value;
          if (lastStatusVersionRef.current !== null && lastStatusVersionRef.current !== nextStatus.version) {
            setForbiddenActions([]);
            setPendingAction(null);
            setActionFeedback((prev) => (prev?.needsReload ? null : prev));
          } else if (forceC2Probe) {
            setActionFeedback((prev) => (prev?.needsReload ? null : prev));
          }
          lastStatusVersionRef.current = nextStatus.version;
          setAutomationStatus(nextStatus);
          setAutomationError(null);
          setAutomationPhase("ready");
        } else if (isUnsupportedC2Status(statusErrCode)) {
          c2UnavailableRef.current = true;
          clearAutomationData("unavailable");
          return;
        } else if (autoStatusRes.status === "rejected") {
          setAutomationStatus(null);
          setAutomationError(describeProbeError(autoStatusRes.reason, "/api/v1/automation/status"));
          setAutomationPhase("error");
        }

        // Handle GET /api/v1/automation/events
        if (autoEventsRes.status === "fulfilled" && autoEventsRes.value !== null) {
          const incoming = Array.isArray(autoEventsRes.value.items) ? autoEventsRes.value.items : [];
          if (hasLoadedMoreRef.current && !accountSwitched) {
            setEvents((prev) => mergeAutomationEvents(prev, incoming));
          } else {
            setEvents(mergeAutomationEvents([], incoming));
            setEventsNextCursor(autoEventsRes.value.next_cursor ?? null);
          }
          setEventsError(null);
          setEventsPhase("ready");
        } else if (isUnsupportedC2Status(eventsErrCode)) {
          setEvents([]);
          setEventsNextCursor(null);
          setEventsError(null);
          setEventsPhase("unavailable");
        } else if (autoEventsRes.status === "rejected") {
          setEventsError(describeProbeError(autoEventsRes.reason, "/api/v1/automation/events"));
          setEventsPhase("error");
        }
      } finally {
        inFlightRef.current = false;
        if (mountedRef.current) {
          setIsRefreshing(false);
        }
      }
    },
    [clearAutomationData, clearMonitoringData, clearPrivateAccountData],
  );

  const refreshPeriodic = useCallback(() => runRefresh(false), [runRefresh]);
  const refreshNow = useCallback(() => runRefresh(true), [runRefresh]);

  const submitCommand = useCallback(
    async (cmd: PendingAutomationAction): Promise<boolean> => {
      if (actionInFlightRef.current || sessionState !== "authenticated") return false;
      if (!isOnline) {
        setActionFeedback({
          tone: "error",
          title: "KONEKSI OFFLINE — AKSI DIBLOKIR",
          detail:
            "Perintah kontrol bot tidak dapat dikirim atau diantrekan saat perangkat offline. Pulihkan koneksi lalu periksa ulang status.",
          requestId: cmd.requestId,
        });
        return false;
      }
      actionInFlightRef.current = true;
      setActionBusy(true);
      setActiveAction(cmd.action);
      setPendingAction(cmd);
      setActionFeedback(null);

      const generation = sessionGenerationRef.current;
      try {
        const confirmed = await apiAutomationAction({
          action: cmd.action,
          request_id: cmd.requestId,
          expected_version: cmd.expectedVersion,
          acknowledge_emergency_stop: cmd.acknowledgeEmergencyStop || undefined,
          mode: cmd.mode,
        });

        if (!mountedRef.current || generation !== sessionGenerationRef.current) return false;

        // Only display new status AFTER server confirmation
        lastStatusVersionRef.current = confirmed.version;
        setAutomationStatus(confirmed);
        setAutomationError(null);
        setAutomationPhase("ready");
        setPendingAction(null);
        setForbiddenActions([]);
        setActionFeedback({
          tone: "ok",
          title: `PERINTAH ${cmd.action.replace(/_/g, " ").toUpperCase()} DIKONFIRMASI SERVER`,
          detail: `State server kini ${confirmed.state.toUpperCase()} (v${confirmed.version}, mode ${confirmed.mode.toUpperCase()}).`,
          requestId: cmd.requestId,
        });

        // Refresh timeline events cleanly to reflect the confirmed state transition
        try {
          const evRes = await apiAutomationEvents({ limit: AUTOMATION_EVENTS_PAGE_LIMIT });
          if (mountedRef.current && generation === sessionGenerationRef.current) {
            const incoming = Array.isArray(evRes.items) ? evRes.items : [];
            if (hasLoadedMoreRef.current) {
              setEvents((prev) => mergeAutomationEvents(prev, incoming));
            } else {
              setEvents(mergeAutomationEvents([], incoming));
              setEventsNextCursor(evRes.next_cursor ?? null);
            }
            setEventsPhase("ready");
            setEventsError(null);
          }
        } catch {
          // Non-fatal: timeline will update on next refresh without erasing confirmed status
        }
        return true;
      } catch (err: unknown) {
        if (!mountedRef.current || generation !== sessionGenerationRef.current) return false;

        const status = apiErrorStatus(err);
        const detail = apiErrorDetail(err);

        if (status === 401) {
          clearPrivateAccountData("expired");
          return false;
        }

        if (status === 403) {
          setPendingAction(null);
          setForbiddenActions((prev) => (prev.includes(cmd.action) ? prev : [...prev, cmd.action]));
          setActionFeedback({
            tone: "error",
            title: `TINDAKAN ${cmd.action.replace(/_/g, " ").toUpperCase()} DINONAKTIFKAN SERVER (HTTP 403)`,
            detail:
              detail ||
              "Server menolak izin transisi untuk tindakan ini. Tindakan dinonaktifkan hingga status berubah.",
            requestId: cmd.requestId,
          });
          return false;
        }

        if (status === 409) {
          setPendingAction(null);
          setActionFeedback({
            tone: "degraded",
            title: "KONFLIK VERSI STATUS BOT (HTTP 409)",
            detail:
              detail ||
              "Versi status bot di server sudah berubah (kemungkinan dari tab atau sesi lain). Muat ulang status sebelum mengulang perintah.",
            requestId: cmd.requestId,
            needsReload: true,
          });
          return false;
        }

        // 5xx, timeout, or network interruption: outcome UNKNOWN -> preserve exact request_id for idempotent retry
        const isTimeout = isAbortOrTimeout(err);
        setActionFeedback({
          tone: "degraded",
          title: "HASIL BELUM DIKETAHUI — PERIKSA ATAU KIRIM ULANG DENGAN ID SAMA",
          detail: isTimeout
            ? `Permintaan ${cmd.action.toUpperCase()} timeout sebelum konfirmasi server tiba. Kirim ulang dengan request_id yang sama (${cmd.requestId}) agar aman dari duplikasi.`
            : `Koneksi terputus atau server mengembalikan kesalahan (${status ?? "jaringan"}${detail ? `: ${detail}` : ""}). Status eksekusi belum diketahui; kirim ulang dengan request_id yang sama atau muat ulang status.`,
          requestId: cmd.requestId,
          canRetrySameId: true,
          needsReload: true,
        });
        return false;
      } finally {
        actionInFlightRef.current = false;
        if (mountedRef.current) {
          setActionBusy(false);
          setActiveAction(null);
        }
      }
    },
    [clearPrivateAccountData, isOnline, sessionState],
  );

  const executeAction = useCallback(
    async (
      action: AutomationAction,
      options: { acknowledgeEmergencyStop?: boolean; mode?: AutomationMode } = {},
    ): Promise<boolean> => {
      if (
        actionInFlightRef.current ||
        sessionState !== "authenticated" ||
        automationPhase !== "ready" ||
        !automationStatus
      ) {
        return false;
      }
      if (!isOnline) {
        setActionFeedback({
          tone: "error",
          title: "KONEKSI OFFLINE — AKSI DIBLOKIR",
          detail:
            "Perintah kontrol bot tidak dapat dikirim atau diantrekan saat perangkat offline. Pulihkan koneksi lalu periksa ulang status.",
        });
        return false;
      }
      if (!automationStatus.allowed_actions.includes(action)) {
        return false;
      }
      if (forbiddenActions.includes(action)) {
        return false;
      }

      const cmd: PendingAutomationAction = {
        action,
        requestId: createAutomationRequestId(),
        expectedVersion: automationStatus.version,
        acknowledgeEmergencyStop: Boolean(options.acknowledgeEmergencyStop),
        mode: options.mode,
      };
      return submitCommand(cmd);
    },
    [automationPhase, automationStatus, forbiddenActions, isOnline, sessionState, submitCommand],
  );

  const retryPendingAction = useCallback(async (): Promise<boolean> => {
    if (!pendingAction) return false;
    return submitCommand(pendingAction);
  }, [pendingAction, submitCommand]);

  const loadMoreEvents = useCallback(async () => {
    if (loadingMoreRef.current || !eventsNextCursor || sessionState !== "authenticated") return;
    loadingMoreRef.current = true;
    setIsLoadingMoreEvents(true);
    setLoadMoreEventsError(null);
    const generation = sessionGenerationRef.current;
    try {
      const res = await apiAutomationEvents({
        limit: AUTOMATION_EVENTS_PAGE_LIMIT,
        cursor: eventsNextCursor,
      });
      if (!mountedRef.current || generation !== sessionGenerationRef.current) return;
      hasLoadedMoreRef.current = true;
      const incoming = Array.isArray(res.items) ? res.items : [];
      setEvents((prev) => mergeAutomationEvents(prev, incoming));
      setEventsNextCursor(res.next_cursor ?? null);
    } catch (err: unknown) {
      if (!mountedRef.current || generation !== sessionGenerationRef.current) return;
      if (apiErrorStatus(err) === 401) {
        clearPrivateAccountData("expired");
        return;
      }
      setLoadMoreEventsError(describeProbeError(err, "/api/v1/automation/events"));
    } finally {
      loadingMoreRef.current = false;
      if (mountedRef.current) {
        setIsLoadingMoreEvents(false);
      }
    }
  }, [clearPrivateAccountData, eventsNextCursor, sessionState]);

  useDataRefresh(refreshPeriodic, MISSION_CONTROL_POLL_MS);

  const handleStreamSnapshot = useCallback(() => {
    if (typeof document !== "undefined" && document.hidden) return;
    void refreshPeriodic();
  }, [refreshPeriodic]);

  const wsConnected = useMarketStream(handleStreamSnapshot);

  // Trigger a fresh check when browser connectivity transitions back online or returns from BFCache
  useEffect(() => {
    const onOffline = () => {
      wasOfflineRef.current = true;
      setLastDisconnectedAt(new Date().toISOString());
    };
    const onOnline = () => {
      if (typeof document !== "undefined" && document.hidden) return;
      void refreshPeriodic();
    };
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    const unsubscribeBFCache = subscribeBFCacheRestore(() => {
      void refreshNow();
    });
    return () => {
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
      unsubscribeBFCache();
    };
  }, [refreshNow, refreshPeriodic]);

  const freshness = useMemo(
    () => evaluateMarketFreshness(markets, nowMs, marketsPhase),
    [markets, nowMs, marketsPhase],
  );

  const heartbeat = useMemo(
    () => evaluateHeartbeatFreshness(automationStatus, nowMs),
    [automationStatus, nowMs],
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
        automationPhase,
        automationStatus,
        heartbeat,
      }),
    [
      isOnline,
      healthPhase,
      health,
      readyPhase,
      ready,
      freshness,
      automationPhase,
      automationStatus,
      heartbeat,
    ],
  );

  return {
    isOnline,
    isTabHidden,
    wsConnected,
    isRefreshing,
    lastCheckedAt,
    lastReadySuccessAt,
    consecutiveFailures,
    recoveryCount,
    lastDisconnectedAt,
    lastRecoveredAt,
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
    automationPhase,
    automationStatus,
    automationError,
    monitoringPhase,
    monitoringStatus,
    monitoringError,
    heartbeat,
    eventsPhase,
    events,
    eventsNextCursor,
    eventsError,
    isLoadingMoreEvents,
    loadMoreEventsError,
    actionBusy,
    activeAction,
    pendingAction,
    actionFeedback,
    forbiddenActions,
    posture,
    refreshNow,
    loadMoreEvents,
    executeAction,
    retryPendingAction,
  };
}
