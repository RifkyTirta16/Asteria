import { expect, test, type Page } from "playwright/test";
import type { AutomationEventItem, AutomationStatusResponse } from "../lib/api";
import {
  classifyBotOperationalStatus,
  deriveOverallPosture,
  evaluateBudgetMeter,
  evaluateHeartbeatFreshness,
  evaluateMarketFreshness,
  formatCurrencyAmount,
  formatRelativeAge,
  formatUtcTimestamp,
  mergeAutomationEvents,
} from "../lib/mission-control";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  locale: "en-US",
});

interface EventsPageFixture {
  status?: number;
  body?: { items: AutomationEventItem[]; next_cursor: string | null } | Record<string, unknown>;
}

interface FixtureConfig {
  healthStatus?: number;
  healthBody?: Record<string, unknown>;
  readyStatus?: number;
  readyBody?: Record<string, unknown>;
  marketsStatus?: number;
  marketsBody?: Record<string, unknown>;
  portfolioStatus?: number;
  portfolioBody?: Record<string, unknown>;
  authStatus?: number;
  authBody?: Record<string, unknown>;
  refreshStatus?: number;
  automationStatusHttp?: number;
  automationStatusBody?: AutomationStatusResponse | Record<string, unknown>;
  automationEventsPages?: Record<string, EventsPageFixture>;
}

function makeFreshMarkets(nowMs: number) {
  const freshIso = new Date(nowMs - 8_000).toISOString();
  return {
    markets: {
      BTC: {
        symbol: "BTC",
        mark_price: 96420.5,
        funding_rate_hourly: 0.0000125,
        open_interest_usd: 1_250_000_000,
        volume_24h_usd: 2_800_000_000,
        spread_bps: 0.42,
        imbalance_ratio: 0.14,
        regime_1h: "trending",
        recorded_at_utc: freshIso,
      },
      ETH: {
        symbol: "ETH",
        mark_price: 3420.25,
        funding_rate_hourly: 0.000008,
        open_interest_usd: 640_000_000,
        volume_24h_usd: 1_120_000_000,
        spread_bps: 0.65,
        imbalance_ratio: -0.05,
        regime_1h: "ranging",
        recorded_at_utc: freshIso,
      },
    },
    paper_trading_only: true,
  };
}

function makePortfolio(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    account_id: 11,
    user_id: 101,
    name: "Account Alpha",
    initial_equity: 10000,
    cash_balance: 9200.5,
    equity_usd: 10425.5,
    peak_equity: 10500,
    kill_switch_active: false,
    risk_config: {
      max_risk_per_trade_pct: 0.02,
      max_leverage: 10,
      min_risk_reward: 2,
    },
    positions: [
      {
        id: 501,
        symbol: "BTC",
        side: "LONG",
        size_coins: 0.125,
        entry_price: 94500,
        mark_price: 96420.5,
        stop_loss: 92000,
        take_profit: 99500,
        liquidation_price: 85000,
        margin_locked_usd: 985,
        unrealized_pnl_usd: 240,
        opened_at_utc: "2026-12-27T14:00:00Z",
      },
    ],
    recent_trades: [
      {
        id: 88,
        symbol: "ETH",
        side: "LONG",
        realized_pnl_usd: 185.5,
        total_fee_usd: 4.2,
        close_reason: "TAKE_PROFIT",
        closed_at_utc: "2026-12-27T12:15:00Z",
      },
    ],
    performance: {
      total_trades: 4,
      wins: 3,
      losses: 1,
      win_rate_pct: 75,
      profit_factor: 2.45,
      expectancy_usd: 46.375,
      gross_profit_usd: 245,
      gross_loss_usd: 100,
      total_fees_usd: 12.4,
      net_realized_pnl_usd: 185.5,
      max_drawdown_pct: 1.85,
      close_reason_counts: { TAKE_PROFIT: 3, STOP_LOSS: 1 },
    },
    equity_curve: [],
    paper_trading_only: true,
    ...overrides,
  };
}

function makeAutomationStatus(
  nowMs: number,
  overrides: Partial<AutomationStatusResponse> = {},
): AutomationStatusResponse {
  return {
    state: "running",
    mode: "observe",
    version: 4,
    heartbeat_at: new Date(nowMs - 15_000).toISOString(),
    stale_after_seconds: 120,
    strategy: {
      name: "btc_1h_regime",
      version: "2.1",
      symbol: "BTC",
      timeframe: "1h",
    },
    next_evaluation_at: new Date(nowMs + 45 * 60_000).toISOString(),
    last_decision: {
      decision_id: "dec-9001",
      occurred_at: new Date(nowMs - 10 * 60_000).toISOString(),
      symbol: "BTC",
      signal: "HOLD",
      reason: "Regime 1H ranging — entri ditahan oleh filter deterministik.",
    },
    reason: "running",
    allowed_actions: ["pause", "emergency_stop"],
    ai_usage: {
      currency: "USD",
      spent_today: 1.85,
      spent_month: 14.2,
      daily_limit: 5,
      monthly_limit: 50,
    },
    ...overrides,
  };
}

async function setupMissionControlFixtures(page: Page, initial: FixtureConfig = {}) {
  const nowMs = Date.now();
  const state: Required<FixtureConfig> = {
    healthStatus: 200,
    healthBody: {
      status: "ok",
      paper_trading_only: true,
      live_execution_hard_disabled: true,
      redis_connected: true,
      database_backend: "postgresql",
      service: "api",
    },
    readyStatus: 200,
    readyBody: {
      status: "ready",
      paper_trading_only: true,
      live_execution_hard_disabled: true,
    },
    marketsStatus: 200,
    marketsBody: makeFreshMarkets(nowMs),
    portfolioStatus: 200,
    portfolioBody: makePortfolio(),
    authStatus: 200,
    authBody: {
      user_id: 101,
      email: "trader@asteria.test",
      role: "user",
      status: "active",
      paper_trading_only: true,
      live_execution_hard_disabled: true,
    },
    refreshStatus: 401,
    // Default to pre-C2 (404) so G1 fallback is exercised unless a test activates C2 fixtures.
    automationStatusHttp: 404,
    automationStatusBody: { detail: "Not Found" },
    automationEventsPages: {
      "": { status: 404, body: { detail: "Not Found" } },
    },
    ...initial,
  };

  const requests: Array<{ method: string; path: string; search: string }> = [];
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  await page.routeWebSocket("**/api/v1/ws/live", () => {});

  await page.route(/\/(healthz|readyz)$/, (route) => {
    const req = route.request();
    const url = new URL(req.url());
    requests.push({ method: req.method(), path: url.pathname, search: url.search });
    if (url.pathname === "/healthz") {
      return route.fulfill({ status: state.healthStatus, json: state.healthBody });
    }
    return route.fulfill({ status: state.readyStatus, json: state.readyBody });
  });

  await page.route("**/api/v1/**", (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    requests.push({ method: req.method(), path, search: url.search });

    if (path.endsWith("/m12/status")) return route.fulfill({ json: { state: "unavailable" } });
    if (path.endsWith("/auth/me")) {
      return route.fulfill({ status: state.authStatus, json: state.authBody });
    }
    if (path.endsWith("/auth/refresh")) {
      return route.fulfill({
        status: state.refreshStatus,
        json: state.refreshStatus === 200 ? { status: "ok" } : { detail: "Session expired" },
      });
    }
    if (path.endsWith("/markets/latest")) {
      return route.fulfill({ status: state.marketsStatus, json: state.marketsBody });
    }
    if (path.endsWith("/markets/overview")) {
      const markets = (state.marketsBody.markets as Record<string, unknown>) || {};
      return route.fulfill({
        status: 200,
        json: {
          markets,
          whales: [],
          whale_totals: { total_tvl_usd: 0, tracked_wallets: 0, bagholder_alerts: 0 },
          deltas: [],
          exchange_flow: {
            status: "disabled_no_api_key",
            net_inflow_eth: null,
            net_inflow_usd_stablecoins: null,
          },
          pulse: {
            trend_score: 60,
            regime_label: "TRENDING",
            trending_symbols: 1,
            total_symbols: Object.keys(markets).length,
            avg_adx_1h: 28,
            avg_er_1h: 0.42,
            avg_imbalance: 0.05,
            avg_funding_apr_pct: 9.1,
          },
          paper_trading_only: true,
          live_execution_hard_disabled: true,
        },
      });
    }
    if (path.endsWith("/portfolio")) {
      return route.fulfill({ status: state.portfolioStatus, json: state.portfolioBody });
    }
    if (path.endsWith("/automation/status")) {
      return route.fulfill({ status: state.automationStatusHttp, json: state.automationStatusBody });
    }
    if (path.endsWith("/automation/events")) {
      const cursor = url.searchParams.get("cursor") || "";
      const pageFixture = state.automationEventsPages[cursor] ?? {
        status: 200,
        body: { items: [], next_cursor: null },
      };
      return route.fulfill({ status: pageFixture.status ?? 200, json: pageFixture.body ?? {} });
    }
    if (
      path.includes("/automation/decisions") ||
      path.endsWith("/automation/ai-usage") ||
      path.endsWith("/automation/memory/export") ||
      path.endsWith("/automation/memory")
    ) {
      return route.fulfill({ status: 404, json: { detail: "Not Found" } });
    }
    if (path.endsWith("/alerts/events")) {
      return route.fulfill({ status: 200, json: { unread_count: 0, items: [] } });
    }
    if (path.endsWith("/research/reports")) {
      return route.fulfill({ status: 200, json: { available: false } });
    }
    return route.fulfill({ status: 200, json: {} });
  });

  return { state, requests, errors };
}

test("mission control helpers evaluate market freshness, heartbeat staleness, event dedup/sort, and AI budgets", () => {
  const now = Date.parse("2026-12-27T16:00:00Z");
  expect(formatUtcTimestamp("2026-12-27T16:00:00Z")).toBe("2026-12-27 16:00:00 UTC");
  expect(formatUtcTimestamp(null)).toBe("—");
  expect(formatRelativeAge(12_000)).toBe("12 dtk lalu");
  expect(formatRelativeAge(135_000)).toBe("2 mnt 15 dtk lalu");
  expect(formatRelativeAge(null)).toBe("—");

  // Market freshness
  const empty = evaluateMarketFreshness({}, now, "ready");
  expect(empty.state).toBe("empty");
  expect(empty.label).toBe("KOSONG");

  const fresh = evaluateMarketFreshness(
    {
      BTC: {
        symbol: "BTC",
        mark_price: 96000,
        funding_rate_hourly: 0.00001,
        open_interest_usd: 1_000_000,
        recorded_at_utc: "2026-12-27T15:59:30Z",
      },
    },
    now,
    "ready",
  );
  expect(fresh.state).toBe("fresh");
  expect(fresh.freshSymbolCount).toBe(1);

  const stale = evaluateMarketFreshness(
    {
      BTC: {
        symbol: "BTC",
        mark_price: 96000,
        funding_rate_hourly: 0.00001,
        open_interest_usd: 1_000_000,
        recorded_at_utc: "2026-12-27T15:50:00Z",
      },
    },
    now,
    "ready",
  );
  expect(stale.state).toBe("stale");
  expect(stale.label).toBe("KEDALUWARSA");

  // Heartbeat staleness strictly respects server threshold without mutating server state
  const freshHb = evaluateHeartbeatFreshness(
    makeAutomationStatus(now, {
      state: "running",
      heartbeat_at: "2026-12-27T15:59:35Z",
      stale_after_seconds: 30,
    }),
    now,
  );
  expect(freshHb.state).toBe("fresh");
  expect(freshHb.isStale).toBe(false);

  const staleHb = evaluateHeartbeatFreshness(
    makeAutomationStatus(now, {
      state: "running",
      heartbeat_at: "2026-12-27T15:59:20Z",
      stale_after_seconds: 30,
    }),
    now,
  );
  expect(staleHb.state).toBe("stale");
  expect(staleHb.isStale).toBe(true);
  expect(staleHb.thresholdSeconds).toBe(30);

  const missingHb = evaluateHeartbeatFreshness(
    makeAutomationStatus(now, { state: "stopped", heartbeat_at: null, stale_after_seconds: 120 }),
    now,
  );
  expect(missingHb.state).toBe("unavailable");
  expect(missingHb.isStale).toBe(false);

  // Event merge: deduplicates by id and sorts newest first
  const merged = mergeAutomationEvents(
    [
      {
        id: "ev-2",
        occurred_at: "2026-12-27T15:00:00Z",
        kind: "decision_hold",
        symbol: "BTC",
        reason: "old version",
        decision_id: "d-2",
      },
    ],
    [
      {
        id: "ev-1",
        occurred_at: "2026-12-27T14:00:00Z",
        kind: "observation",
        symbol: "ETH",
        reason: "oldest",
        decision_id: null,
      },
      {
        id: "ev-3",
        occurred_at: "2026-12-27T15:30:00Z",
        kind: "paper_order",
        symbol: "BTC",
        reason: "newest",
        decision_id: "d-3",
      },
      {
        id: "ev-2",
        occurred_at: "2026-12-27T15:00:00Z",
        kind: "decision_hold",
        symbol: "BTC",
        reason: "updated version",
        decision_id: "d-2",
      },
    ],
  );
  expect(merged.map((e) => e.id)).toEqual(["ev-3", "ev-2", "ev-1"]);
  expect(merged[1].reason).toBe("updated version");

  // AI budget formatting and threshold states
  expect(formatCurrencyAmount(1.85, "USD")).toBe("$1.85");
  expect(formatCurrencyAmount(0.0045, "USD")).toBe("$0.0045");
  expect(formatCurrencyAmount(15000, "IDR")).toBe("IDR 15,000");
  expect(formatCurrencyAmount(NaN, "USD")).toBe("—");
  expect(evaluateBudgetMeter(1, 10).statusLabel).toBe("AMAN");
  expect(evaluateBudgetMeter(8.5, 10).statusLabel).toBe("MENDEKATI BATAS");
  expect(evaluateBudgetMeter(10, 10).limitReached).toBe(true);
  expect(evaluateBudgetMeter(2, null).statusLabel).toBe("TANPA BATAS");

  // Posture reflects stale heartbeat without overriding healthy market data
  const staleHbPosture = deriveOverallPosture({
    isOnline: true,
    healthPhase: "ready",
    health: { status: "ok", redis_connected: false, database_backend: "sqlite" },
    readyPhase: "ready",
    ready: { status: "ready" },
    freshness: fresh,
    automationPhase: "ready",
    automationStatus: makeAutomationStatus(now, { state: "running" }),
    heartbeat: staleHb,
  });
  expect(staleHbPosture.level).toBe("degraded");
  expect(staleHbPosture.label).toBe("HEARTBEAT STALE");
});

test("pre-C2 healthy state via navbar renders live telemetry, disables bot controls, and gracefully handles 404 C2", async ({
  page,
}) => {
  const { requests, errors } = await setupMissionControlFixtures(page);

  await page.goto("/dashboard");
  const navLink = page.getByRole("link", { name: "MISSION CONTROL", exact: true });
  await expect(navLink).toBeVisible();
  await navLink.click();

  await expect(page).toHaveURL(/\/mission-control$/);
  await expect(page.getByRole("heading", { name: /MISSION CONTROL/ })).toBeVisible();

  const apiCard = page.getByTestId("card-api-health");
  await expect(apiCard.getByText("SEHAT (OK)")).toBeVisible();
  await expect(apiCard.getByText("postgresql")).toBeVisible();
  await expect(apiCard.getByText("TERHUBUNG")).toBeVisible();
  await expect(apiCard.getByText(/Jenis DB tidak membuktikan koneksi aktif/)).toBeVisible();

  const dbCard = page.getByTestId("card-db-readiness");
  await expect(dbCard.getByText("SIAP (SELECT 1)")).toBeVisible();
  await expect(dbCard.getByText("TERVERIFIKASI", { exact: true })).toBeVisible();

  const marketCard = page.getByTestId("card-market-freshness");
  await expect(marketCard.getByText("SEGAR", { exact: true })).toBeVisible();
  await expect(marketCard.getByText("2 kontrak")).toBeVisible();
  await expect(marketCard.getByText(/Snapshot lama tidak membuktikan worker mati/)).toBeVisible();

  const perfPanel = page.getByTestId("panel-performance");
  await expect(perfPanel.getByText("$10,425.50")).toBeVisible();
  await expect(perfPanel.getByText("BTC-PERP")).toBeVisible();
  await expect(perfPanel.getByText("75.0% (3W/1L)")).toBeVisible();
  await expect(perfPanel.getByText("2.45")).toBeVisible();

  // Graceful pre-C2 empty states when backend returns 404 for automation endpoints
  await expect(
    page.getByTestId("panel-activity").getByText(/Belum ada aktivitas evaluasi otonom/),
  ).toBeVisible();
  await expect(page.getByTestId("panel-ai-budget").getByText(/tidak menaksir biaya/)).toBeVisible();

  // All bot commands strictly disabled
  const botPanel = page.getByTestId("panel-bot-controls");
  for (const label of ["START BOT", "PAUSE BOT", "RESUME BOT", "EMERGENCY STOP"]) {
    const button = botPanel.getByRole("button", { name: label, exact: true });
    await expect(button).toBeVisible();
    await expect(button).toBeDisabled();
    await expect(button).toHaveAttribute("aria-disabled", "true");
  }

  // Never call mutation actions or portfolio reset/kill-switch
  const forbiddenPaths = requests.filter(
    (r) =>
      r.path.includes("/automation/actions") ||
      r.path.includes("/portfolio/reset") ||
      r.path.includes("/portfolio/kill-switch"),
  );
  expect(forbiddenPaths).toEqual([]);
  expect(errors).toEqual([]);
});

test("G2 contract: renders active C2 status, deduplicated cursor-paginated timeline, filters, and AI budget", async ({
  page,
}) => {
  const nowMs = Date.now();
  const page1Items: AutomationEventItem[] = [
    {
      id: "ev-102",
      occurred_at: new Date(nowMs - 12 * 60_000).toISOString(),
      kind: "decision_hold",
      symbol: "ETH",
      reason: "ETH 1H efficiency ratio di bawah ambang tren.",
      decision_id: "dec-8802",
    },
    {
      id: "ev-103",
      occurred_at: new Date(nowMs - 4 * 60_000).toISOString(),
      kind: "observation",
      symbol: "BTC",
      reason: "BTC candle 1H tertutup — sinyal observasi tercatat tanpa order.",
      decision_id: "dec-8803",
    },
    // Intentional duplicate id in page 1 to verify deduplication
    {
      id: "ev-103",
      occurred_at: new Date(nowMs - 4 * 60_000).toISOString(),
      kind: "observation",
      symbol: "BTC",
      reason: "BTC candle 1H tertutup — sinyal observasi terkonfirmasi.",
      decision_id: "dec-8803",
    },
  ];
  const page2Items: AutomationEventItem[] = [
    // Intentional overlap with page 1 + one older event
    {
      id: "ev-102",
      occurred_at: new Date(nowMs - 12 * 60_000).toISOString(),
      kind: "decision_hold",
      symbol: "ETH",
      reason: "ETH 1H efficiency ratio di bawah ambang tren.",
      decision_id: "dec-8802",
    },
    {
      id: "ev-101",
      occurred_at: new Date(nowMs - 30 * 60_000).toISOString(),
      kind: "risk_rejected",
      symbol: "SOL",
      reason: "RiskGate menolak ukuran posisi karena spread melebar.",
      decision_id: "dec-8801",
    },
  ];

  const { requests, errors } = await setupMissionControlFixtures(page, {
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs),
    automationEventsPages: {
      "": { status: 200, body: { items: page1Items, next_cursor: "cur_page_2" } },
      cur_page_2: { status: 200, body: { items: page2Items, next_cursor: null } },
    },
  });

  await page.goto("/mission-control");

  // Bot status panel reflects live C2 contract
  const botPanel = page.getByTestId("panel-bot-controls");
  await expect(botPanel.getByText("STATE: RUNNING", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("HEARTBEAT SEGAR", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("RUNNING · v4")).toBeVisible();
  await expect(botPanel.getByText("OBSERVE (PAPER)")).toBeVisible();
  await expect(botPanel.getByText("btc_1h_regime · v2.1 · BTC · 1h")).toBeVisible();
  await expect(botPanel.getByText("ID: dec-9001")).toBeVisible();
  await expect(botPanel.getByText("Diizinkan server (v4): PAUSE, EMERGENCY STOP")).toBeVisible();

  // Only server-permitted actions (PAUSE, EMERGENCY STOP) are enabled; START & RESUME stay disabled
  await expect(botPanel.getByRole("button", { name: "START BOT", exact: true })).toBeDisabled();
  await expect(botPanel.getByRole("button", { name: "RESUME BOT", exact: true })).toBeDisabled();
  await expect(botPanel.getByRole("button", { name: "PAUSE BOT", exact: true })).toBeEnabled();
  await expect(botPanel.getByRole("button", { name: "EMERGENCY STOP", exact: true })).toBeEnabled();

  // Timeline deduplicates page 1 and sorts newest first (ev-103 before ev-102)
  const eventItems = page.getByTestId("automation-event-item");
  await expect(eventItems).toHaveCount(2);
  await expect(eventItems.nth(0)).toHaveAttribute("data-event-id", "ev-103");
  await expect(eventItems.nth(1)).toHaveAttribute("data-event-id", "ev-102");
  await expect(eventItems.nth(0)).toContainText("sinyal observasi terkonfirmasi");

  // Load next page via cursor and confirm deduplication + ordering (ev-103, ev-102, ev-101)
  const loadMoreBtn = page.getByRole("button", { name: "MUAT LEBIH BANYAK" });
  await expect(loadMoreBtn).toBeVisible();
  await loadMoreBtn.click();

  await expect(eventItems).toHaveCount(3);
  await expect(eventItems.nth(0)).toHaveAttribute("data-event-id", "ev-103");
  await expect(eventItems.nth(1)).toHaveAttribute("data-event-id", "ev-102");
  await expect(eventItems.nth(2)).toHaveAttribute("data-event-id", "ev-101");
  await expect(page.getByText("Semua aktivitas telah dimuat")).toBeVisible();
  expect(
    requests.some((r) => r.path.endsWith("/automation/events") && r.search.includes("cursor=cur_page_2")),
  ).toBe(true);

  // Filter timeline by symbol and reset
  await page.getByLabel("Filter simbol aktivitas").selectOption("SOL");
  await expect(eventItems).toHaveCount(1);
  await expect(eventItems.nth(0)).toHaveAttribute("data-event-id", "ev-101");
  await page.getByRole("button", { name: "RESET FILTER" }).click();
  await expect(eventItems).toHaveCount(3);

  // AI budget renders single-currency metrics and progressbars
  const aiPanel = page.getByTestId("panel-ai-budget");
  await expect(aiPanel.getByText("AKTIF · USD", { exact: true })).toBeVisible();
  await expect(aiPanel.getByText("$1.85", { exact: true })).toBeVisible();
  await expect(aiPanel.getByText("Batas: $5.00")).toBeVisible();
  await expect(aiPanel.getByText("$14.20", { exact: true })).toBeVisible();
  await expect(aiPanel.getByText("Batas: $50.00")).toBeVisible();
  await expect(aiPanel.getByRole("progressbar")).toHaveCount(2);

  expect(requests.filter((r) => r.path.includes("/automation/actions"))).toEqual([]);
  expect(errors).toEqual([]);
});

test("G2 contract: stale heartbeat never overwrites server state, handles budget limit reached, ai_usage null, and cursor retry", async ({
  page,
}) => {
  const nowMs = Date.now();
  const { state, errors } = await setupMissionControlFixtures(page, {
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs, {
      state: "running",
      heartbeat_at: new Date(nowMs - 240_000).toISOString(),
      stale_after_seconds: 120,
      ai_usage: {
        currency: "USD",
        spent_today: 5,
        spent_month: 42,
        daily_limit: 5,
        monthly_limit: 50,
      },
    }),
    automationEventsPages: {
      "": {
        status: 200,
        body: {
          items: [
            {
              id: "ev-201",
              occurred_at: new Date(nowMs - 60_000).toISOString(),
              kind: "decision_hold",
              symbol: "BTC",
              reason: "Menunggu candle berikutnya.",
              decision_id: null,
            },
          ],
          next_cursor: "cur_retry_page",
        },
      },
      cur_retry_page: { status: 503, body: { detail: "Temporary DB timeout" } },
    },
  });

  await page.goto("/mission-control");

  // Server state RUNNING stays preserved while HEARTBEAT STALE is marked separately
  const botPanel = page.getByTestId("panel-bot-controls");
  await expect(botPanel.getByText("STATE: RUNNING", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("HEARTBEAT STALE", { exact: true })).toBeVisible();
  await expect(page.getByTestId("heartbeat-stale-banner")).toBeVisible();
  await expect(page.getByTestId("heartbeat-stale-banner")).toContainText("tanpa menimpa state server");
  await expect(page.getByTestId("system-alert-banner")).toContainText("HEARTBEAT STALE");

  // AI budget limit reached alert + warning labels
  const aiPanel = page.getByTestId("panel-ai-budget");
  await expect(page.getByTestId("ai-budget-exhausted-alert")).toBeVisible();
  await expect(aiPanel.getByText("BATAS TERCAPAI", { exact: true })).toBeVisible();
  await expect(aiPanel.getByText("MENDEKATI BATAS", { exact: true })).toBeVisible();

  // Cursor pagination failure preserves existing items and recovers on retry
  await page.getByRole("button", { name: "MUAT LEBIH BANYAK" }).click();
  const activityPanel = page.getByTestId("panel-activity");
  await expect(activityPanel.getByText(/Gagal memuat halaman berikutnya/)).toBeVisible();
  await expect(page.getByTestId("automation-event-item")).toHaveCount(1);

  state.automationEventsPages.cur_retry_page = {
    status: 200,
    body: {
      items: [
        {
          id: "ev-200",
          occurred_at: new Date(nowMs - 180_000).toISOString(),
          kind: "state_changed",
          symbol: null,
          reason: "Worker mulai memantau.",
          decision_id: null,
        },
      ],
      next_cursor: null,
    },
  };
  await activityPanel.getByRole("button", { name: "COBA LAGI" }).click();
  await expect(page.getByTestId("automation-event-item")).toHaveCount(2);

  // Transition to stopped + never_started + ai_usage: null + empty events
  state.automationStatusBody = makeAutomationStatus(nowMs, {
    state: "stopped",
    mode: "observe",
    version: 1,
    heartbeat_at: null,
    stale_after_seconds: 120,
    strategy: null,
    next_evaluation_at: null,
    last_decision: null,
    reason: "never_started",
    allowed_actions: [],
    ai_usage: null,
  });
  state.automationEventsPages = {
    "": { status: 200, body: { items: [], next_cursor: null } },
  };
  // Simulate fresh session reload to verify clean stopped + ai_usage null render
  await page.reload();
  await expect(botPanel.getByText("STATE: STOPPED", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("BELUM ADA HEARTBEAT", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("kode: never_started")).toBeVisible();
  await expect(aiPanel.getByText("AI NONAKTIF / TANPA TARIF", { exact: true })).toBeVisible();
  await expect(activityPanel.getByText("Belum ada aktivitas evaluasi otonom pada akun ini")).toBeVisible();
  expect(errors).toEqual([]);
});

test("failed DB readiness, stale snapshots, and API errors show explicit states, last success time, and retry recovery", async ({
  page,
}) => {
  const { state, errors } = await setupMissionControlFixtures(page);

  await page.goto("/mission-control");
  const dbCard = page.getByTestId("card-db-readiness");
  await expect(dbCard.getByText("SIAP (SELECT 1)")).toBeVisible();

  const staleIso = new Date(Date.now() - 5 * 60 * 1000).toISOString();
  state.readyStatus = 503;
  state.readyBody = { detail: "Database query failed" };
  state.marketsBody = {
    markets: {
      BTC: {
        symbol: "BTC",
        mark_price: 95100,
        funding_rate_hourly: 0.00001,
        open_interest_usd: 1_100_000_000,
        regime_1h: "ranging",
        recorded_at_utc: staleIso,
      },
    },
    paper_trading_only: true,
  };

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();

  await expect(dbCard.getByText("Kesiapan belum terverifikasi")).toBeVisible();
  await expect(dbCard.getByText(/Waktu sukses terakhir:/)).toBeVisible();
  await expect(dbCard.getByText("Belum pernah berhasil pada sesi ini")).toHaveCount(0);
  await expect(dbCard.getByText(/20\d\d-\d\d-\d\d \d\d:\d\d:\d\d UTC/)).toBeVisible();

  await expect(
    page.getByTestId("card-market-freshness").getByText("KEDALUWARSA", { exact: true }),
  ).toBeVisible();
  await expect(page.getByTestId("system-alert-banner")).toBeVisible();

  // Simulate missing health proxy route (404) + market snapshot 503, then recover via retry
  state.healthStatus = 404;
  state.healthBody = { detail: "Not Found" };
  state.marketsStatus = 503;
  state.marketsBody = { detail: "Snapshots unavailable" };

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(
    page.getByTestId("card-api-health").getByText("TIDAK TERSEDIA", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByTestId("card-api-health").getByText(/tidak tersedia pada proxy web aktif \(HTTP 404\)/),
  ).toBeVisible();
  await expect(
    page.getByTestId("panel-snapshot-freshness").getByText("Snapshot pasar gagal dimuat"),
  ).toBeVisible();

  state.healthStatus = 200;
  state.healthBody = {
    status: "ok",
    paper_trading_only: true,
    live_execution_hard_disabled: true,
    redis_connected: false,
    database_backend: "sqlite",
    service: "api",
  };
  state.readyStatus = 200;
  state.readyBody = { status: "ready", paper_trading_only: true, live_execution_hard_disabled: true };
  state.marketsStatus = 200;
  state.marketsBody = makeFreshMarkets(Date.now());

  await page.getByTestId("system-alert-banner").getByRole("button", { name: "COBA LAGI" }).click();
  await expect(page.getByTestId("card-api-health").getByText("SEHAT (OK)")).toBeVisible();
  await expect(page.getByTestId("card-api-health").getByText("MODE LOKAL (OPSIONAL)")).toBeVisible();
  await expect(dbCard.getByText("SIAP (SELECT 1)")).toBeVisible();
  await expect(page.getByTestId("card-market-freshness").getByText("SEGAR", { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("guest avoids automation calls, session expiry wipes private portfolio & C2 data, and account switch isolates data", async ({
  page,
}) => {
  const nowMs = Date.now();
  const guest = await setupMissionControlFixtures(page, {
    authStatus: 401,
    authBody: { detail: "Not authenticated" },
    portfolioStatus: 401,
    portfolioBody: { detail: "Not authenticated" },
    refreshStatus: 401,
  });

  await page.goto("/mission-control");
  await expect(page.getByTestId("guest-portfolio-notice")).toBeVisible();
  await expect(page.getByTestId("panel-performance").getByText("$10,425.50")).toHaveCount(0);
  await expect(
    page.getByTestId("panel-activity").getByText(/Aktivitas per akun disembunyikan/),
  ).toBeVisible();
  await expect(
    page.getByTestId("panel-ai-budget").getByText(/Anggaran AI per akun disembunyikan/),
  ).toBeVisible();
  // Guest MUST NEVER call session-gated automation endpoints
  expect(guest.requests.filter((r) => r.path.includes("/automation/"))).toEqual([]);

  // Authenticate as Account Alpha with C2 status, timeline event, and AI budget
  guest.state.authStatus = 200;
  guest.state.authBody = {
    user_id: 101,
    email: "alpha@asteria.test",
    role: "user",
    status: "active",
    paper_trading_only: true,
    live_execution_hard_disabled: true,
  };
  guest.state.portfolioStatus = 200;
  guest.state.portfolioBody = makePortfolio({
    user_id: 101,
    name: "Account Alpha",
    equity_usd: 12345.67,
  });
  guest.state.automationStatusHttp = 200;
  guest.state.automationStatusBody = makeAutomationStatus(nowMs, {
    strategy: "alpha_strat_v1",
    ai_usage: { currency: "USD", spent_today: 3.45, spent_month: 9.1, daily_limit: 10, monthly_limit: 100 },
  });
  guest.state.automationEventsPages = {
    "": {
      status: 200,
      body: {
        items: [
          {
            id: "ev-alpha-1",
            occurred_at: new Date(nowMs - 60_000).toISOString(),
            kind: "observation",
            symbol: "BTC",
            reason: "Alpha account private event",
            decision_id: "dec-alpha-1",
          },
        ],
        next_cursor: null,
      },
    },
  };

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  const perfPanel = page.getByTestId("panel-performance");
  await expect(perfPanel.getByText("$12,345.67")).toBeVisible();
  await expect(page.getByTestId("panel-bot-controls").getByText("alpha_strat_v1")).toBeVisible();
  await expect(page.getByTestId("panel-activity").getByText("Alpha account private event")).toBeVisible();
  await expect(page.getByTestId("panel-ai-budget").getByText("$3.45", { exact: true })).toBeVisible();

  // Switch to Account Beta (user_id changes 101 -> 202) — Alpha data must be completely replaced
  guest.state.portfolioBody = makePortfolio({
    account_id: 22,
    user_id: 202,
    name: "Account Beta",
    equity_usd: 8888,
    cash_balance: 8888,
    positions: [],
    recent_trades: [],
    performance: {
      total_trades: 0,
      wins: 0,
      losses: 0,
      win_rate_pct: 0,
      profit_factor: null,
      expectancy_usd: 0,
      gross_profit_usd: 0,
      gross_loss_usd: 0,
      total_fees_usd: 0,
      net_realized_pnl_usd: 0,
      max_drawdown_pct: 0,
      close_reason_counts: {},
    },
  });
  guest.state.automationStatusBody = makeAutomationStatus(nowMs, {
    strategy: "beta_strat_v2",
    ai_usage: null,
  });
  guest.state.automationEventsPages = {
    "": {
      status: 200,
      body: {
        items: [
          {
            id: "ev-beta-1",
            occurred_at: new Date(nowMs - 30_000).toISOString(),
            kind: "decision_hold",
            symbol: "ETH",
            reason: "Beta account private event",
            decision_id: "dec-beta-1",
          },
        ],
        next_cursor: null,
      },
    },
  };

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(perfPanel.getByText("$8,888.00", { exact: true })).toBeVisible();
  await expect(perfPanel.getByText("Akun: Account Beta")).toBeVisible();
  await expect(perfPanel.getByText("$12,345.67")).toHaveCount(0);
  await expect(perfPanel.getByText(/Sesi akun berubah/)).toBeVisible();
  await expect(page.getByTestId("panel-bot-controls").getByText("beta_strat_v2")).toBeVisible();
  await expect(page.getByTestId("panel-bot-controls").getByText("alpha_strat_v1")).toHaveCount(0);
  await expect(page.getByTestId("panel-activity").getByText("Beta account private event")).toBeVisible();
  await expect(page.getByTestId("panel-activity").getByText("Alpha account private event")).toHaveCount(0);
  await expect(page.getByTestId("panel-ai-budget").getByText("$3.45")).toHaveCount(0);

  // Expire session (401) — ALL private portfolio + C2 data must be wiped immediately
  guest.state.portfolioStatus = 401;
  guest.state.portfolioBody = { detail: "Token expired" };
  guest.state.automationStatusHttp = 401;
  guest.state.refreshStatus = 401;

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(page.getByTestId("session-expired-notice")).toBeVisible();
  await expect(perfPanel.getByText("$8,888.00")).toHaveCount(0);
  await expect(perfPanel.getByText("Account Beta")).toHaveCount(0);
  await expect(page.getByTestId("panel-bot-controls").getByText("beta_strat_v2")).toHaveCount(0);
  await expect(page.getByTestId("panel-activity").getByText("Beta account private event")).toHaveCount(0);
  expect(guest.errors).toEqual([]);
});

test("empty market snapshots and empty portfolio render explicit empty states without synthetic data", async ({
  page,
}) => {
  const { errors } = await setupMissionControlFixtures(page, {
    marketsBody: { markets: {}, paper_trading_only: true },
    portfolioBody: makePortfolio({
      equity_usd: 10000,
      cash_balance: 10000,
      positions: [],
      recent_trades: [],
      performance: {
        total_trades: 0,
        wins: 0,
        losses: 0,
        win_rate_pct: 0,
        profit_factor: null,
        expectancy_usd: 0,
        gross_profit_usd: 0,
        gross_loss_usd: 0,
        total_fees_usd: 0,
        net_realized_pnl_usd: 0,
        max_drawdown_pct: 0,
        close_reason_counts: {},
      },
    }),
  });

  await page.goto("/mission-control");
  await expect(page.getByTestId("card-market-freshness").getByText("KOSONG", { exact: true })).toBeVisible();
  await expect(
    page.getByTestId("panel-snapshot-freshness").getByText("DATA SNAPSHOT PASAR KOSONG"),
  ).toBeVisible();
  await expect(
    page.getByTestId("panel-performance").getByText("Tidak ada posisi paper terbuka saat ini."),
  ).toBeVisible();
  await expect(
    page.getByTestId("panel-performance").getByText(/Belum ada trade paper tertutup pada akun ini/),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("tab visibility pauses periodic polling and keyboard navigation reaches active controls", async ({
  page,
}) => {
  const { requests, errors } = await setupMissionControlFixtures(page, {
    authStatus: 401,
    authBody: { detail: "Guest" },
    portfolioStatus: 401,
    portfolioBody: { detail: "Guest" },
  });

  await page.goto("/mission-control");
  await expect(page.getByTestId("card-connection-status").getByText("AKTIF", { exact: true })).toBeVisible();

  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(
    page.getByTestId("card-connection-status").getByText("TERSEMBUNYI (POLLING JEDA)"),
  ).toBeVisible();

  const countWhileHidden = requests.filter((r) => r.path === "/api/v1/markets/latest").length;
  await page.waitForTimeout(300);
  expect(requests.filter((r) => r.path === "/api/v1/markets/latest").length).toBe(countWhileHidden);

  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.getByTestId("card-connection-status").getByText("AKTIF", { exact: true })).toBeVisible();
  await expect
    .poll(() => requests.filter((r) => r.path === "/api/v1/markets/latest").length)
    .toBeGreaterThan(countWhileHidden);

  const retryBtn = page.getByRole("button", { name: "PERIKSA ULANG" });
  await retryBtn.focus();
  await expect(retryBtn).toBeFocused();
  const loginLink = page.getByTestId("guest-portfolio-notice").getByRole("link", { name: "LOGIN" });
  await loginLink.focus();
  await expect(loginLink).toBeFocused();
  expect(errors).toEqual([]);
});

test("responsive layout with populated G2 panels stacks single-column on mobile and multi-column on desktop without overflow", async ({
  page,
}) => {
  const nowMs = Date.now();
  const { errors } = await setupMissionControlFixtures(page, {
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs),
    automationEventsPages: {
      "": {
        status: 200,
        body: {
          items: [
            {
              id: "ev-resp-1",
              occurred_at: new Date(nowMs - 60_000).toISOString(),
              kind: "observation",
              symbol: "BTC",
              reason: "Evaluasi candle 1H BTC selesai dalam mode observe.",
              decision_id: "dec-resp-1",
            },
          ],
          next_cursor: null,
        },
      },
    },
  });

  // Mobile viewport (375x812): strict single-column layout & zero horizontal overflow
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/mission-control");
  await expect(page.getByTestId("card-api-health").getByText("SEHAT (OK)")).toBeVisible();
  await expect(page.getByTestId("panel-bot-controls").getByText("STATE: RUNNING")).toBeVisible();

  const mobileOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(mobileOverflow).toBe(false);

  const cardIds = ["card-api-health", "card-db-readiness", "card-market-freshness", "card-connection-status"];
  const mobileBoxes = await Promise.all(cardIds.map((id) => page.getByTestId(id).boundingBox()));
  for (let i = 0; i < mobileBoxes.length; i++) {
    expect(mobileBoxes[i]).not.toBeNull();
    if (i > 0) {
      const prev = mobileBoxes[i - 1]!;
      const curr = mobileBoxes[i]!;
      expect(Math.abs(curr.x - prev.x)).toBeLessThanOrEqual(2);
      expect(curr.y).toBeGreaterThanOrEqual(prev.y + prev.height - 1);
    }
  }

  const botBoxMobile = await page.getByTestId("panel-bot-controls").boundingBox();
  const perfBoxMobile = await page.getByTestId("panel-performance").boundingBox();
  expect(botBoxMobile).not.toBeNull();
  expect(perfBoxMobile).not.toBeNull();
  expect(perfBoxMobile!.y).toBeGreaterThan(botBoxMobile!.y + botBoxMobile!.height - 1);

  // Tablet viewport (768x1024)
  await page.setViewportSize({ width: 768, height: 1024 });
  const tabletOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(tabletOverflow).toBe(false);

  // Desktop viewport (1440x900): 4-column telemetry row + 2-column workspace split
  await page.setViewportSize({ width: 1440, height: 900 });
  const desktopOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(desktopOverflow).toBe(false);

  const desktopBoxes = await Promise.all(cardIds.map((id) => page.getByTestId(id).boundingBox()));
  for (let i = 1; i < desktopBoxes.length; i++) {
    expect(Math.abs(desktopBoxes[i]!.y - desktopBoxes[0]!.y)).toBeLessThanOrEqual(2);
    expect(desktopBoxes[i]!.x).toBeGreaterThan(desktopBoxes[i - 1]!.x);
  }
  const botBoxDesktop = await page.getByTestId("panel-bot-controls").boundingBox();
  const perfBoxDesktop = await page.getByTestId("panel-performance").boundingBox();
  expect(perfBoxDesktop!.x).toBeGreaterThan(botBoxDesktop!.x);
  expect(Math.abs(perfBoxDesktop!.y - botBoxDesktop!.y)).toBeLessThanOrEqual(2);

  expect(errors).toEqual([]);
});

test("regression: existing core routes render cleanly with Mission Control navigation link", async ({
  page,
}) => {
  const { errors } = await setupMissionControlFixtures(page, {
    authStatus: 401,
    authBody: { detail: "Guest" },
    portfolioStatus: 401,
    portfolioBody: { detail: "Guest" },
  });

  for (const route of ["/dashboard", "/mission-control", "/portfolio", "/settings"]) {
    const res = await page.goto(route);
    expect(res?.ok(), route).toBeTruthy();
    await expect(page.locator("main")).toBeVisible();
    await expect(page.getByRole("link", { name: "MISSION CONTROL", exact: true })).toBeVisible();
  }
  expect(errors).toEqual([]);
});

test("G3 commands: server-confirmed transitions, double-click guard, Emergency Stop modal, and restart acknowledgement", async ({
  page,
}) => {
  const nowMs = Date.now();
  const actionPayloads: Array<Record<string, unknown>> = [];
  const { state, requests, errors } = await setupMissionControlFixtures(page, {
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs, {
      state: "stopped",
      mode: "observe",
      version: 1,
      heartbeat_at: null,
      strategy: null,
      next_evaluation_at: null,
      last_decision: null,
      reason: "never_started",
      allowed_actions: ["start"],
      ai_usage: null,
    }),
    automationEventsPages: {
      "": { status: 200, body: { items: [], next_cursor: null } },
    },
  });

  await page.route("**/api/v1/automation/actions", async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    actionPayloads.push(body);
    await new Promise((resolve) => setTimeout(resolve, 200));

    if (body.action === "start" && body.expected_version === 1) {
      const next = makeAutomationStatus(Date.now(), {
        state: "running",
        mode: "observe",
        version: 2,
        reason: "running",
        allowed_actions: ["pause", "emergency_stop"],
      });
      state.automationStatusBody = next;
      return route.fulfill({ status: 200, json: next });
    }
    if (body.action === "emergency_stop" && body.expected_version === 2) {
      const next = makeAutomationStatus(Date.now(), {
        state: "stopped",
        mode: "observe",
        version: 3,
        reason: "emergency_stop",
        allowed_actions: ["start"],
      });
      state.automationStatusBody = next;
      return route.fulfill({ status: 200, json: next });
    }
    if (body.action === "start" && body.expected_version === 3 && body.acknowledge_emergency_stop === true) {
      const next = makeAutomationStatus(Date.now(), {
        state: "running",
        mode: "observe",
        version: 4,
        reason: "running",
        allowed_actions: ["pause", "emergency_stop"],
      });
      state.automationStatusBody = next;
      return route.fulfill({ status: 200, json: next });
    }
    return route.fulfill({ status: 403, json: { detail: "Unexpected action" } });
  });

  await page.goto("/mission-control");
  const botPanel = page.getByTestId("panel-bot-controls");
  const startBtn = botPanel.getByRole("button", { name: "START BOT", exact: true });
  await expect(startBtn).toBeEnabled();
  await expect(botPanel.getByRole("button", { name: "PAUSE BOT", exact: true })).toBeDisabled();

  // Rapid double-click sends strictly ONE POST and keeps state STOPPED until server confirms
  await startBtn.click();
  await expect(botPanel.getByText("STATE: STOPPED", { exact: true })).toBeVisible();
  await startBtn.click({ force: true });

  await expect(botPanel.getByText("STATE: RUNNING", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("RUNNING · v2")).toBeVisible();
  await expect(page.getByTestId("action-feedback-banner")).toContainText(
    "PERINTAH START DIKONFIRMASI SERVER",
  );
  expect(actionPayloads).toHaveLength(1);

  // Emergency Stop opens confirmation dialog explaining impact on open positions; cancel sends zero POST
  await botPanel.getByRole("button", { name: "EMERGENCY STOP", exact: true }).click();
  const dialog = page.getByTestId("emergency-stop-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("Posisi terbuka TIDAK dilikuidasi atau ditutup otomatis");
  await dialog.getByRole("button", { name: "BATALKAN" }).click();
  await expect(dialog).toHaveCount(0);
  expect(actionPayloads).toHaveLength(1);

  // Confirm Emergency Stop -> state becomes STOPPED (v3) with restart acknowledgement gate
  await botPanel.getByRole("button", { name: "EMERGENCY STOP", exact: true }).click();
  await page
    .getByTestId("emergency-stop-dialog")
    .getByRole("button", { name: "KONFIRMASI EMERGENCY STOP" })
    .click();
  await expect(botPanel.getByText("STATE: STOPPED", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("STOPPED · v3")).toBeVisible();
  await expect(page.getByTestId("emergency-ack-box")).toBeVisible();

  // START BOT stays disabled until explicit emergency_stop acknowledgement is checked
  const startAfterStop = botPanel.getByRole("button", { name: "START BOT", exact: true });
  await expect(startAfterStop).toBeDisabled();
  await page.getByTestId("emergency-ack-box").locator("input[type='checkbox']").check();
  await expect(startAfterStop).toBeEnabled();
  await startAfterStop.click();
  await expect(botPanel.getByText("STATE: RUNNING", { exact: true })).toBeVisible();
  await expect(botPanel.getByText("RUNNING · v4")).toBeVisible();
  expect(actionPayloads[2].acknowledge_emergency_stop).toBe(true);

  // Never uses portfolio reset or kill-switch endpoints
  expect(
    requests.filter((r) => r.path.includes("/portfolio/reset") || r.path.includes("/portfolio/kill-switch")),
  ).toEqual([]);
  expect(errors).toEqual([]);
});

test("G3 error handling: 5xx retries with exact same request_id, 403 disables action, and 401 wipes private data", async ({
  page,
}) => {
  const nowMs = Date.now();
  const actionPayloads: Array<Record<string, unknown>> = [];
  let mode: "fail_503" | "ok_start" | "forbid_pause" | "unauth_estop" = "fail_503";

  const { state, errors } = await setupMissionControlFixtures(page, {
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs, {
      state: "stopped",
      version: 1,
      reason: "never_started",
      allowed_actions: ["start"],
    }),
    automationEventsPages: {
      "": { status: 200, body: { items: [], next_cursor: null } },
    },
  });

  await page.route("**/api/v1/automation/actions", (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    actionPayloads.push(body);
    if (mode === "fail_503") {
      return route.fulfill({ status: 503, json: { detail: "Gateway timeout" } });
    }
    if (mode === "ok_start") {
      const next = makeAutomationStatus(Date.now(), {
        state: "running",
        version: 2,
        reason: "running",
        allowed_actions: ["pause", "emergency_stop"],
      });
      state.automationStatusBody = next;
      return route.fulfill({ status: 200, json: next });
    }
    if (mode === "forbid_pause") {
      return route.fulfill({ status: 403, json: { detail: "Pause forbidden by policy" } });
    }
    return route.fulfill({ status: 401, json: { detail: "Session expired" } });
  });

  await page.goto("/mission-control");
  const botPanel = page.getByTestId("panel-bot-controls");

  // 1. 503 unknown outcome -> retry sends the EXACT same request_id
  await botPanel.getByRole("button", { name: "START BOT", exact: true }).click();
  const feedback = page.getByTestId("action-feedback-banner");
  await expect(feedback).toContainText("HASIL BELUM DIKETAHUI");
  await expect(botPanel.getByText("STATE: STOPPED", { exact: true })).toBeVisible();

  mode = "ok_start";
  await feedback.getByRole("button", { name: "KIRIM ULANG (ID SAMA)" }).click();
  await expect(botPanel.getByText("STATE: RUNNING", { exact: true })).toBeVisible();
  expect(actionPayloads).toHaveLength(2);
  expect(actionPayloads[1].request_id).toBe(actionPayloads[0].request_id);
  expect(actionPayloads[1].expected_version).toBe(1);

  // 2. 403 Forbidden -> disables the rejected action button
  mode = "forbid_pause";
  const pauseBtn = botPanel.getByRole("button", { name: "PAUSE BOT", exact: true });
  await pauseBtn.click();
  await expect(feedback).toContainText("HTTP 403");
  await expect(pauseBtn).toBeDisabled();

  // 3. 401 Unauthorized -> wipes ALL private portfolio + automation data immediately
  mode = "unauth_estop";
  state.refreshStatus = 401;
  state.portfolioStatus = 401;
  await botPanel.getByRole("button", { name: "EMERGENCY STOP", exact: true }).click();
  await page
    .getByTestId("emergency-stop-dialog")
    .getByRole("button", { name: "KONFIRMASI EMERGENCY STOP" })
    .click();
  await expect(page.getByTestId("session-expired-notice")).toBeVisible();
  await expect(page.getByTestId("panel-performance").getByText("$10,425.50")).toHaveCount(0);
  await expect(botPanel.getByText("STATE: RUNNING")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("G3 two-tab version conflict (409) prompts status reload and syncs cleanly", async ({ context }) => {
  const nowMs = Date.now();
  let sharedStatus = makeAutomationStatus(nowMs, {
    state: "stopped",
    version: 1,
    reason: "never_started",
    allowed_actions: ["start"],
  });

  async function wireTab(tab: Page) {
    const fixtures = await setupMissionControlFixtures(tab, {
      automationStatusHttp: 200,
      automationStatusBody: sharedStatus,
      automationEventsPages: {
        "": { status: 200, body: { items: [], next_cursor: null } },
      },
    });
    await tab.route("**/api/v1/automation/status", (route) =>
      route.fulfill({ status: 200, json: sharedStatus }),
    );
    await tab.route("**/api/v1/automation/actions", (route) => {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      if (body.expected_version !== sharedStatus.version) {
        return route.fulfill({
          status: 409,
          json: {
            detail: `Version conflict: expected ${String(body.expected_version)}, server is ${sharedStatus.version}`,
          },
        });
      }
      sharedStatus = makeAutomationStatus(Date.now(), {
        state: "running",
        version: sharedStatus.version + 1,
        reason: "running",
        allowed_actions: ["pause", "emergency_stop"],
      });
      return route.fulfill({ status: 200, json: sharedStatus });
    });
    return fixtures;
  }

  const tab1 = await context.newPage();
  const tab2 = await context.newPage();
  const f1 = await wireTab(tab1);
  const f2 = await wireTab(tab2);

  await tab1.goto("/mission-control");
  await tab2.goto("/mission-control");
  await expect(tab1.getByTestId("panel-bot-controls").getByText("STOPPED · v1")).toBeVisible();
  await expect(tab2.getByTestId("panel-bot-controls").getByText("STOPPED · v1")).toBeVisible();

  // Tab 1 starts bot (v1 -> v2)
  await tab1
    .getByTestId("panel-bot-controls")
    .getByRole("button", { name: "START BOT", exact: true })
    .click();
  await expect(tab1.getByTestId("panel-bot-controls").getByText("RUNNING · v2")).toBeVisible();

  // Tab 2 still at stale v1 clicks START BOT -> 409 Conflict -> clicks MUAT ULANG STATUS -> syncs to v2
  await tab2
    .getByTestId("panel-bot-controls")
    .getByRole("button", { name: "START BOT", exact: true })
    .click();
  const conflictBanner = tab2.getByTestId("action-feedback-banner");
  await expect(conflictBanner).toContainText("HTTP 409");
  await expect(tab2.getByTestId("panel-bot-controls").getByText("STOPPED · v1")).toBeVisible();

  await conflictBanner.getByRole("button", { name: "MUAT ULANG STATUS" }).click();
  await expect(tab2.getByTestId("panel-bot-controls").getByText("RUNNING · v2")).toBeVisible();
  expect(f1.errors).toEqual([]);
  expect(f2.errors).toEqual([]);
  await tab1.close();
  await tab2.close();
});

test("M4 decision journal renders sample limitations, regime/outcome filters, expandable factors & separate evaluations, and held AI reservations", async ({
  page,
}) => {
  const nowMs = Date.now();
  const { errors } = await setupMissionControlFixtures(page, {
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs, {
      state: "running",
      mode: "paper",
      version: 4,
      allowed_actions: ["pause", "emergency_stop"],
      ai_usage: {
        currency: "USD",
        spent_today: 0.0024,
        spent_month: 0.0048,
        daily_limit: 0.01,
        monthly_limit: 0.1,
      },
    }),
    automationEventsPages: {
      "": { status: 200, body: { items: [], next_cursor: null } },
    },
  });

  const allDecisions = [
    {
      decision_id: "dec-m4-trade-1",
      bot_id: "btc-1h-observer",
      symbol: "BTC",
      timeframe: "1h",
      candle_close_at: "2026-12-27T12:00:00Z",
      strategy_name: "regime_filtered",
      strategy_version: "1.0",
      mode: "paper",
      regime: "TRENDING",
      snapshot_recorded_at: "2026-12-27T12:00:00Z",
      signal: "LONG",
      outcome: "PAPER_ORDER",
      risk_approved: true,
      reason: "Paper LONG BTC opened @ 96500.00 (paper-only).",
      order_position_id: 701,
      factors: {
        mark_price: 96500,
        adx_14: 31.4,
        ai_used: false,
        ai_fallback_reason: "Provider AI timeout; reservasi ditahan.",
      },
      ai_usage: {
        usage_id: "aiu-m4-1",
        request_id: "cycle-1",
        provider: "gemini",
        model: "gemini-2.5-flash",
        tariff_version: "tariff_2026_12_v1",
        currency: "USD",
        input_tokens: 0,
        output_tokens: 0,
        reserved_cost: 0.0024,
        actual_cost: null,
        effective_cost: 0.0024,
        status: "UNCERTAIN_BILLING",
        billing_day_utc: "2026-12-27",
        billing_month_utc: "2026-12",
        reason: "Provider AI timeout; reservasi ditahan.",
        created_at: "2026-12-27T12:00:05Z",
        reconciled_at: "2026-12-27T12:00:35Z",
      },
      evaluations: [
        {
          evaluation_id: "eval-m4-1",
          decision_id: "dec-m4-trade-1",
          evaluated_at: "2026-12-27T15:00:00Z",
          horizon: "closed",
          position_status: "CLOSED_TP",
          pnl_after_fees_usd: 145.5,
          funding_usd: -1.1,
          fees_usd: 4.2,
          method_version: "eval_v1",
          notes: "TP tercapai bersih setelah biaya.",
          created_at: "2026-12-27T15:00:01Z",
        },
      ],
      created_at: "2026-12-27T12:00:40Z",
    },
    {
      decision_id: "dec-m4-hold-2",
      bot_id: "btc-1h-observer",
      symbol: "ETH",
      timeframe: "1h",
      candle_close_at: "2026-12-27T11:00:00Z",
      strategy_name: "regime_filtered",
      strategy_version: "1.0",
      mode: "observe",
      regime: "RANGING",
      snapshot_recorded_at: "2026-12-27T11:00:00Z",
      signal: "HOLD",
      outcome: "HOLD",
      risk_approved: false,
      reason: "HOLD wajib AI: kuota harian tercapai.",
      order_position_id: null,
      factors: {
        mark_price: 3420,
        adx_14: 14.2,
        ai_used: false,
      },
      ai_usage: null,
      evaluations: [
        {
          evaluation_id: "eval-m4-2",
          decision_id: "dec-m4-hold-2",
          evaluated_at: "2026-12-27T12:00:00Z",
          horizon: "1h",
          position_status: "HOLD_NO_TRADE",
          pnl_after_fees_usd: null,
          funding_usd: null,
          fees_usd: null,
          method_version: "eval_v1",
          notes: "HOLD tidak dieksekusi.",
          created_at: "2026-12-27T12:00:01Z",
        },
      ],
      created_at: "2026-12-27T11:00:05Z",
    },
  ];

  await page.route("**/api/v1/automation/decisions*", (route) => {
    const url = new URL(route.request().url());
    const outcome = url.searchParams.get("outcome");
    const regime = url.searchParams.get("regime");
    const symbol = url.searchParams.get("symbol");
    const filtered = allDecisions.filter((d) => {
      if (outcome && d.outcome !== outcome) return false;
      if (regime && d.regime !== regime) return false;
      if (symbol && d.symbol !== symbol) return false;
      return true;
    });
    const tradeEvalCount = filtered.filter((d) => d.outcome === "PAPER_ORDER").length;
    return route.fulfill({
      status: 200,
      json: {
        items: filtered,
        next_cursor: null,
        summary: {
          total_decisions: filtered.length,
          evaluated_decisions: filtered.length,
          missing_evaluations_count: 0,
          paper_order_count: tradeEvalCount,
          hold_count: filtered.filter((d) => d.outcome === "HOLD").length,
          observed_count: 0,
          rejected_count: 0,
          trade_evaluated_count: tradeEvalCount,
          trade_win_count: tradeEvalCount,
          trade_loss_count: 0,
          trade_win_rate_pct: tradeEvalCount > 0 ? 100 : null,
          trade_net_pnl_usd: tradeEvalCount > 0 ? 145.5 : null,
          min_sample_size: 5,
          sufficient_sample: false,
          period_start_utc: "2026-12-27T11:00:00Z",
          period_end_utc: "2026-12-27T12:00:00Z",
          as_of_utc: null,
          limitations: [
            `Sampel transaksi terevaluasi belum cukup (${tradeEvalCount} < 5); statistik belum representatif.`,
            "Keputusan HOLD dan OBSERVED tidak pernah dihitung sebagai transaksi menguntungkan.",
          ],
        },
      },
    });
  });

  await page.route("**/api/v1/automation/ai-usage*", (route) =>
    route.fulfill({
      status: 200,
      json: {
        policy: {
          ai_enabled: true,
          ai_requires_opinion: false,
          currency: "USD",
          daily_limit: 0.01,
          monthly_limit: 0.1,
          retention_days: 90,
          tariff_version: "tariff_2026_12_v1",
          registered_models: ["gemini-2.5-flash"],
        },
        spend: {
          billing_day_utc: "2026-12-27",
          billing_month_utc: "2026-12",
          spent_today: 0.0024,
          spent_month: 0.0048,
          held_reservations_count: 1,
          held_reservations_cost: 0.0024,
        },
        items: [allDecisions[0].ai_usage],
      },
    }),
  );

  await page.goto("/mission-control");

  const journal = page.getByTestId("panel-decision-journal");
  await expect(journal.getByText("2 KEPUTUSAN")).toBeVisible();
  await expect(journal.getByTestId("decision-sample-limitations")).toContainText(
    "HOLD dan OBSERVED tidak pernah dihitung sebagai transaksi menguntungkan",
  );
  await expect(journal.getByText("+$145.50")).toBeVisible();

  // Held reservation banner & tariff metadata on AI Budget panel
  const aiPanel = page.getByTestId("panel-ai-budget");
  await expect(aiPanel.getByTestId("ai-held-reservations-banner")).toContainText("RESERVASI DITAHAN (1)");
  await expect(aiPanel.getByText("TARIF: tariff_2026_12_v1")).toBeVisible();
  await expect(aiPanel.getByText("gemini-2.5-flash (UNCERTAIN_BILLING)")).toBeVisible();

  // Expand decision detail -> measurable factors, separate evaluation, and linked AI usage
  await journal.getByTestId("decision-row-dec-m4-trade-1").getByRole("button").click();
  const detail = journal.getByTestId("decision-detail-dec-m4-trade-1");
  await expect(detail).toContainText("FAKTOR TERUKUR");
  await expect(detail).toContainText("96500");
  await expect(detail).toContainText("CLOSED_TP");
  await expect(detail).toContainText("gemini/gemini-2.5-flash");

  // Filter by outcome=HOLD & regime=RANGING -> displays ETH HOLD decision cleanly
  await journal.getByLabel("Filter hasil keputusan").selectOption("HOLD");
  await journal.getByLabel("Filter rezim pasar").selectOption("RANGING");
  await expect(journal.getByTestId("decision-row-dec-m4-hold-2")).toBeVisible();
  await expect(journal.getByTestId("decision-row-dec-m4-trade-1")).toHaveCount(0);

  await journal.getByTestId("decision-row-dec-m4-hold-2").getByRole("button").click();
  await expect(journal.getByTestId("decision-detail-dec-m4-hold-2")).toContainText("PnL: —");
  expect(errors).toEqual([]);
});

test("M4 memory export, two-step delete preserving active billing records, and session expiry wipe", async ({
  page,
}) => {
  const nowMs = Date.now();
  const { state, errors } = await setupMissionControlFixtures(page, {
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs, { state: "stopped", version: 1 }),
    automationEventsPages: {
      "": { status: 200, body: { items: [], next_cursor: null } },
    },
  });

  let cleared = false;
  let exportCalled = 0;
  let deleteCalled = 0;

  await page.route("**/api/v1/automation/decisions*", (route) => {
    if (state.portfolioStatus === 401) {
      return route.fulfill({ status: 401, json: { detail: "Unauthorized" } });
    }
    const items = cleared
      ? []
      : [
          {
            decision_id: "dec-del-1",
            bot_id: "btc-1h-observer",
            symbol: "BTC",
            timeframe: "1h",
            candle_close_at: "2026-12-27T12:00:00Z",
            strategy_name: "regime_filtered",
            strategy_version: "1.0",
            mode: "observe",
            regime: "TRENDING",
            snapshot_recorded_at: "2026-12-27T12:00:00Z",
            signal: "LONG",
            outcome: "OBSERVED",
            risk_approved: true,
            reason: "Observe LONG BTC",
            order_position_id: null,
            factors: { mark_price: 96500 },
            ai_usage: null,
            evaluations: [],
            created_at: "2026-12-27T12:00:05Z",
          },
        ];
    return route.fulfill({
      status: 200,
      json: {
        items,
        next_cursor: null,
        summary: {
          total_decisions: items.length,
          evaluated_decisions: 0,
          missing_evaluations_count: items.length,
          paper_order_count: 0,
          hold_count: 0,
          observed_count: items.length,
          rejected_count: 0,
          trade_evaluated_count: 0,
          trade_win_count: 0,
          trade_loss_count: 0,
          trade_win_rate_pct: null,
          trade_net_pnl_usd: null,
          min_sample_size: 5,
          sufficient_sample: false,
          period_start_utc: items.length ? "2026-12-27T12:00:00Z" : null,
          period_end_utc: items.length ? "2026-12-27T12:00:00Z" : null,
          as_of_utc: null,
          limitations: items.length
            ? ["Keputusan HOLD dan OBSERVED tidak pernah dihitung sebagai transaksi menguntungkan."]
            : ["Belum ada rekaman keputusan untuk filter ini."],
        },
      },
    });
  });

  await page.route("**/api/v1/automation/memory/export", (route) => {
    exportCalled += 1;
    return route.fulfill({
      status: 200,
      json: {
        exported_at_utc: "2026-12-27T16:00:00Z",
        retention_days: 90,
        tariff_version: "tariff_2026_12_v1",
        currency: "USD",
        ai_enabled: false,
        ai_requires_opinion: false,
        summary: { total_decisions: 1 },
        decisions: [{ decision_id: "dec-del-1" }],
        ai_usage_records: [],
      },
    });
  });

  await page.route("**/api/v1/automation/memory", (route) => {
    if (route.request().method() === "DELETE") {
      deleteCalled += 1;
      cleared = true;
      return route.fulfill({
        status: 200,
        json: {
          deleted_decisions: 1,
          deleted_evaluations: 0,
          deleted_ai_usage: 0,
          preserved_active_billing_records: 1,
        },
      });
    }
    return route.fallback();
  });

  await page.goto("/mission-control");
  const journal = page.getByTestId("panel-decision-journal");
  await expect(journal.getByTestId("decision-row-dec-del-1")).toBeVisible();

  // 1. Export JSON
  await journal.getByRole("button", { name: "EKSPOR JSON" }).click();
  await expect(journal.getByTestId("memory-action-notice")).toContainText("Ekspor memori teredaksi berhasil");
  expect(exportCalled).toBe(1);

  // 2. Two-step delete confirmation -> preserves active billing records
  await journal.getByRole("button", { name: "HAPUS MEMORI" }).click();
  await expect(journal.getByTestId("memory-delete-confirm")).toBeVisible();
  await journal.getByRole("button", { name: "YA, HAPUS MEMORI" }).click();
  expect(deleteCalled).toBe(1);
  await expect(journal.getByTestId("memory-action-notice")).toContainText(
    "1 catatan penagihan AI bulan berjalan tetap dijaga",
  );
  await expect(journal.getByTestId("decision-row-dec-del-1")).toHaveCount(0);

  // 3. Session expiry wipes private journal view immediately
  state.portfolioStatus = 401;
  state.refreshStatus = 401;
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(journal.getByText("PERLU LOGIN")).toBeVisible();
  expect(errors).toEqual([]);
});

test("M6.5 Tahap 1: worker operational states, explicit mode start, ledger_v1/horizon_v1 journal tags, and position mark_stale + signed funding", async ({
  page,
}) => {
  const nowMs = Date.now();

  // Pure classification checks: running without heartbeat is NEVER healthy
  const awaitingHb = makeAutomationStatus(nowMs, {
    state: "running",
    heartbeat_at: null,
    reason: "running",
  });
  const awaitingStatus = classifyBotOperationalStatus(
    awaitingHb,
    evaluateHeartbeatFreshness(awaitingHb, nowMs),
  );
  expect(awaitingStatus?.kind).toBe("awaiting_heartbeat");
  expect(awaitingStatus?.isHealthy).toBe(false);

  const waitingMkt = makeAutomationStatus(nowMs, {
    state: "running",
    heartbeat_at: new Date(nowMs - 10_000).toISOString(),
    reason: "waiting_for_market",
  });
  const waitingMktStatus = classifyBotOperationalStatus(
    waitingMkt,
    evaluateHeartbeatFreshness(waitingMkt, nowMs),
  );
  expect(waitingMktStatus?.kind).toBe("waiting_market");
  expect(waitingMktStatus?.isHealthy).toBe(false);

  const badCandles = makeAutomationStatus(nowMs, {
    state: "running",
    heartbeat_at: new Date(nowMs - 10_000).toISOString(),
    reason: "incomplete_closed_candles",
  });
  expect(classifyBotOperationalStatus(badCandles, evaluateHeartbeatFreshness(badCandles, nowMs))?.kind).toBe(
    "invalid_market",
  );

  // Budget meter distinguishes zero (blocked) vs null (no limit)
  expect(evaluateBudgetMeter(0, 0).statusLabel).toBe("BATAS NOL (DIBLOKIR)");
  expect(evaluateBudgetMeter(0, 0).limitReached).toBe(true);
  expect(evaluateBudgetMeter(0, null).statusLabel).toBe("TANPA BATAS");

  const startPayloads: Array<Record<string, unknown>> = [];
  const portfolioWithFunding = makePortfolio({
    positions: [
      {
        id: 701,
        symbol: "BTC",
        side: "LONG",
        size_coins: 0.1,
        entry_price: 95000,
        mark_price: 95800,
        mark_stale: true,
        funding_usd: -1.45,
        stop_loss: 93000,
        take_profit: 99000,
        liquidation_price: 85000,
        margin_locked_usd: 950,
        unrealized_pnl_usd: 80,
        opened_at_utc: "2026-12-28T06:00:00Z",
      },
    ],
  });

  const { state, errors } = await setupMissionControlFixtures(page, {
    portfolioBody: portfolioWithFunding,
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs, {
      state: "stopped",
      mode: "paper",
      version: 1,
      heartbeat_at: null,
      reason: "user_stopped",
      allowed_actions: ["start"],
      last_decision: null,
      ai_usage: null,
    }),
    automationEventsPages: {
      "": { status: 200, body: { items: [], next_cursor: null } },
    },
  });

  await page.route("**/api/v1/automation/actions", (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    startPayloads.push(body);
    const runningAwaiting = makeAutomationStatus(Date.now(), {
      state: "running",
      mode: String(body.mode || "observe"),
      version: 2,
      heartbeat_at: null,
      next_evaluation_at: null,
      reason: "running",
      allowed_actions: ["pause", "emergency_stop"],
      last_decision: null,
      ai_usage: null,
    });
    state.automationStatusBody = runningAwaiting;
    return route.fulfill({ status: 200, json: runningAwaiting });
  });

  await page.route("**/api/v1/automation/decisions*", (route) =>
    route.fulfill({
      status: 200,
      json: {
        items: [
          {
            decision_id: "dec-m65-closed-1",
            bot_id: "btc-1h-observer",
            symbol: "BTC",
            timeframe: "1h",
            candle_close_at: "2026-12-28T10:00:00Z",
            strategy_name: "regime_filtered",
            strategy_version: "1.0",
            mode: "paper",
            regime: "TRENDING",
            snapshot_recorded_at: "2026-12-28T10:00:02Z",
            signal: "LONG",
            outcome: "PAPER_ORDER",
            risk_approved: true,
            reason: "Paper LONG BTC opened.",
            order_position_id: 701,
            factors: { mark_price: 95000 },
            ai_usage: null,
            evaluations: [
              {
                evaluation_id: "eval-manual-dup",
                decision_id: "dec-m65-closed-1",
                evaluated_at: "2026-12-28T12:00:00Z",
                horizon: "closed",
                position_status: "CLOSED_TP",
                pnl_after_fees_usd: 110,
                funding_usd: -0.5,
                fees_usd: 3.1,
                method_version: "manual_v1",
                notes: "Catatan manual",
                created_at: "2026-12-28T12:00:01Z",
              },
              {
                evaluation_id: "eval-ledger-auth",
                decision_id: "dec-m65-closed-1",
                evaluated_at: "2026-12-28T12:05:00Z",
                horizon: "closed",
                position_status: "CLOSED_TP",
                pnl_after_fees_usd: 108.25,
                funding_usd: -1.25,
                fees_usd: 3.5,
                method_version: "ledger_v1",
                notes: "Penutupan otomatis dari ledger",
                created_at: "2026-12-28T12:05:01Z",
              },
            ],
            created_at: "2026-12-28T10:00:05Z",
          },
          {
            decision_id: "dec-m65-hold-2",
            bot_id: "btc-1h-observer",
            symbol: "BTC",
            timeframe: "1h",
            candle_close_at: "2026-12-28T11:00:00Z",
            strategy_name: "regime_filtered",
            strategy_version: "1.0",
            mode: "observe",
            regime: "RANGING",
            snapshot_recorded_at: "2026-12-28T11:00:02Z",
            signal: "HOLD",
            outcome: "HOLD",
            risk_approved: false,
            reason: "HOLD deterministik.",
            order_position_id: null,
            factors: { mark_price: 95100 },
            ai_usage: null,
            evaluations: [
              {
                evaluation_id: "eval-horizon-1",
                decision_id: "dec-m65-hold-2",
                evaluated_at: "2026-12-28T12:00:05Z",
                horizon: "1h",
                position_status: "HOLD_NO_TRADE",
                pnl_after_fees_usd: null,
                funding_usd: null,
                fees_usd: null,
                method_version: "horizon_v1",
                notes: "",
                created_at: "2026-12-28T12:00:05Z",
              },
            ],
            created_at: "2026-12-28T11:00:05Z",
          },
        ],
        next_cursor: null,
        summary: {
          total_decisions: 2,
          evaluated_decisions: 2,
          missing_evaluations_count: 0,
          paper_order_count: 1,
          hold_count: 1,
          observed_count: 0,
          rejected_count: 0,
          trade_evaluated_count: 1,
          trade_win_count: 1,
          trade_loss_count: 0,
          trade_win_rate_pct: 100,
          trade_net_pnl_usd: 108.25,
          min_sample_size: 5,
          sufficient_sample: false,
          period_start_utc: "2026-12-28T10:00:00Z",
          period_end_utc: "2026-12-28T11:00:00Z",
          as_of_utc: null,
          limitations: [
            "Sampel transaksi terevaluasi belum cukup (1 < 5); statistik belum representatif.",
            "Keputusan HOLD dan OBSERVED tidak pernah dihitung sebagai transaksi menguntungkan.",
          ],
        },
      },
    }),
  );

  await page.goto("/mission-control");

  // Position stale mark badge & signed funding
  const posRow = page.getByTestId("open-position-row-701");
  await expect(posRow.getByText("HARGA KEDALUWARSA", { exact: true })).toBeVisible();
  await expect(page.getByTestId("position-funding-701")).toContainText("-$1.4500");

  // Start mode defaults safely to observe even when server mode was paper
  const botPanel = page.getByTestId("panel-bot-controls");
  const modeBox = botPanel.getByTestId("start-mode-selector");
  await expect(modeBox).toContainText("Mode server terakhir: PAPER");
  await expect(modeBox.getByRole("radio", { name: /OBSERVE/ })).toBeChecked();

  // Selecting PAPER requires explicit confirmation checkbox before START BOT enables
  await modeBox.getByRole("radio", { name: /PAPER/ }).check();
  const startBtn = botPanel.getByRole("button", { name: "START BOT", exact: true });
  await expect(startBtn).toBeDisabled();
  await botPanel.getByTestId("paper-mode-confirm-box").getByRole("checkbox").check();
  await expect(startBtn).toBeEnabled();
  await startBtn.click();

  expect(startPayloads).toHaveLength(1);
  expect(startPayloads[0].mode).toBe("paper");

  // Running with heartbeat_at: null MUST show awaiting heartbeat (NOT healthy), Emergency Stop remains enabled
  await expect(botPanel.getByTestId("bot-operational-status-banner")).toHaveAttribute(
    "data-status-kind",
    "awaiting_heartbeat",
  );
  await expect(botPanel.getByText("MENUNGGU HEARTBEAT", { exact: true })).toBeVisible();
  await expect(botPanel.getByRole("button", { name: "EMERGENCY STOP", exact: true })).toBeEnabled();

  // Transition to running + fresh heartbeat + HOLD decision -> separate decision & candle close timestamps
  state.automationStatusBody = makeAutomationStatus(Date.now(), {
    state: "running",
    mode: "observe",
    version: 2,
    heartbeat_at: new Date(Date.now() - 5_000).toISOString(),
    next_evaluation_at: new Date(Date.now() + 1_800_000).toISOString(),
    reason: "running",
    allowed_actions: ["pause", "emergency_stop"],
    last_decision: {
      decision_id: "dec-m65-hold-2",
      occurred_at: "2026-12-28T11:00:12Z",
      candle_close_at: "2026-12-28T11:00:00Z",
      symbol: "BTC",
      signal: "HOLD",
      outcome: "HOLD",
      reason: "HOLD deterministik.",
    },
    ai_usage: null,
  });
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(botPanel.getByTestId("bot-operational-status-banner")).toHaveAttribute(
    "data-status-kind",
    "running_hold",
  );
  await expect(botPanel).toContainText("Waktu keputusan: 2026-12-28 11:00:12 UTC");
  await expect(botPanel).toContainText("Tutup candle: 2026-12-28 11:00:00 UTC");

  // Journal marks ledger_v1 (authoritative), manual as secondary (no double count), and horizon_v1 with empty PnL
  const journal = page.getByTestId("panel-decision-journal");
  await journal.getByTestId("decision-row-dec-m65-closed-1").getByRole("button").click();
  const closedDetail = journal.getByTestId("decision-detail-dec-m65-closed-1");
  await expect(closedDetail.getByTestId("decision-eval-eval-ledger-auth")).toContainText(
    "LEDGER_V1 · POSISI DITUTUP",
  );
  await expect(closedDetail.getByTestId("decision-eval-eval-ledger-auth")).toContainText("-$1.2500");
  await expect(closedDetail.getByTestId("decision-eval-eval-manual-dup")).toContainText(
    "SEKUNDER · TIDAK DIHITUNG GANDA",
  );

  await journal.getByTestId("decision-row-dec-m65-hold-2").getByRole("button").click();
  const holdDetail = journal.getByTestId("decision-detail-dec-m65-hold-2");
  await expect(holdDetail.getByTestId("decision-eval-eval-horizon-1")).toContainText(
    "HORIZON_V1 · TANPA TRANSAKSI",
  );
  await expect(holdDetail.getByTestId("decision-eval-eval-horizon-1")).toContainText("PnL: —");
  expect(errors).toEqual([]);
});

test("M6.5 Tahap 2 (FIX-10): AI policy form saves provider/limits/clear/zero, blocks auto-save & double-click, handles errors/offline/timeout/quota/account-switch, and fits mobile", async ({
  page,
  context,
}) => {
  const nowMs = Date.now();
  let activeAccountId = 101;
  const putPayloads: Array<Record<string, unknown>> = [];
  let putBehavior: "ok" | "slow_ok" | "err_400" | "err_403" | "err_422" | "err_401" | "err_timeout" = "ok";

  const policiesByUser: Record<number, Record<string, unknown>> = {
    101: {
      advisor_provider: null,
      ai_enabled: false,
      ai_requires_opinion: false,
      currency: "USD",
      daily_limit: null,
      monthly_limit: null,
      retention_days: 90,
      tariff_version: "tariff_2026_12_v1",
      registered_models: ["gemini-2.5-flash", "gpt-4o-mini", "deepseek-chat"],
    },
    202: {
      advisor_provider: "openai",
      ai_enabled: true,
      ai_requires_opinion: true,
      currency: "USD",
      daily_limit: 3.5,
      monthly_limit: 25,
      retention_days: 30,
      tariff_version: "tariff_2026_12_v1",
      registered_models: ["gemini-2.5-flash", "gpt-4o-mini", "deepseek-chat"],
    },
  };

  const { state, errors } = await setupMissionControlFixtures(page, {
    portfolioBody: makePortfolio({ user_id: 101, account_id: 11, name: "Akun A" }),
    automationStatusHttp: 200,
    automationStatusBody: makeAutomationStatus(nowMs, {
      state: "stopped",
      mode: "observe",
      version: 1,
      heartbeat_at: null,
      allowed_actions: ["start"],
      ai_usage: null,
    }),
    automationEventsPages: {
      "": { status: 200, body: { items: [], next_cursor: null } },
    },
  });

  await page.route("**/api/v1/automation/ai-usage*", (route) =>
    route.fulfill({
      status: 200,
      json: {
        policy: policiesByUser[activeAccountId],
        spend: {
          billing_day_utc: "2026-12-28",
          billing_month_utc: "2026-12",
          spent_today: activeAccountId === 202 ? 3.5 : 0.0,
          spent_month: activeAccountId === 202 ? 4.5 : 0.0,
          held_reservations_count: activeAccountId === 202 ? 1 : 0,
          held_reservations_cost: activeAccountId === 202 ? 0.25 : 0.0,
        },
        items: [],
      },
    }),
  );

  await page.route("**/api/v1/automation/ai-policy", async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    putPayloads.push(body);
    if (putBehavior === "slow_ok") {
      await new Promise((r) => setTimeout(r, 350));
    }
    if (putBehavior === "err_400") {
      return route.fulfill({ status: 400, json: { detail: "daily_limit cannot exceed monthly_limit." } });
    }
    if (putBehavior === "err_403") {
      return route.fulfill({ status: 403, json: { detail: "Invalid CSRF token" } });
    }
    if (putBehavior === "err_422") {
      return route.fulfill({ status: 422, json: { detail: "retention_days out of range" } });
    }
    if (putBehavior === "err_timeout") {
      return route.abort("timedout");
    }
    if (putBehavior === "err_401") {
      state.portfolioStatus = 401;
      state.refreshStatus = 401;
      return route.fulfill({ status: 401, json: { detail: "Session expired" } });
    }
    const cur = { ...policiesByUser[activeAccountId] };
    if ("ai_enabled" in body) cur.ai_enabled = body.ai_enabled;
    if ("ai_requires_opinion" in body) cur.ai_requires_opinion = body.ai_requires_opinion;
    if ("advisor_provider" in body) cur.advisor_provider = body.advisor_provider;
    if (body.clear_daily_limit) cur.daily_limit = null;
    else if (typeof body.daily_limit === "number") cur.daily_limit = body.daily_limit;
    if (body.clear_monthly_limit) cur.monthly_limit = null;
    else if (typeof body.monthly_limit === "number") cur.monthly_limit = body.monthly_limit;
    if (typeof body.retention_days === "number") cur.retention_days = body.retention_days;
    policiesByUser[activeAccountId] = cur;
    return route.fulfill({
      status: 200,
      json: {
        policy: cur,
        spend: {
          billing_day_utc: "2026-12-28",
          billing_month_utc: "2026-12",
          spent_today: 0,
          spent_month: 0,
          held_reservations_count: 0,
          held_reservations_cost: 0,
        },
      },
    });
  });

  await page.goto("/mission-control");
  const form = page.getByTestId("ai-policy-form");
  await expect(form).toBeVisible();

  // Never auto-saves or auto-enables on page open; links to BYOK /settings without key input
  expect(putPayloads).toHaveLength(0);
  await expect(form.getByLabel("Aktifkan AI Advisor worker")).not.toBeChecked();
  await expect(form.getByTestId("ai-policy-byok-link")).toHaveAttribute("href", "/settings");
  await expect(form.locator('input[type="password"]')).toHaveCount(0);

  // Client validation rejects daily > monthly without hitting server
  await form.getByLabel("Aktifkan AI Advisor worker").check();
  await form.getByLabel("Provider AI Advisor").selectOption("gemini");
  await form.getByLabel("Limit harian USD").fill("10");
  await form.getByLabel("Limit bulanan USD").fill("5");
  await form.getByRole("button", { name: "SIMPAN KEBIJAKAN AI" }).click();
  await expect(form.getByTestId("ai-policy-feedback")).toContainText("tidak boleh melebihi batas bulanan");
  expect(putPayloads).toHaveLength(0);

  // Slow save + rapid double-click sends strictly ONE PUT request with explicit provider & positive limits
  putBehavior = "slow_ok";
  await form.getByLabel("Limit harian USD").fill("2.5");
  await form.getByLabel("Limit bulanan USD").fill("15");
  await form.getByLabel("Retensi memori hari").fill("45");
  const saveBtn = form.getByRole("button", { name: "SIMPAN KEBIJAKAN AI" });
  await saveBtn.dblclick();
  await expect(form.getByTestId("ai-policy-feedback")).toContainText("Pengaturan AI Advisor tersimpan");
  expect(putPayloads).toHaveLength(1);
  expect(putPayloads[0]).toMatchObject({
    ai_enabled: true,
    advisor_provider: "gemini",
    daily_limit: 2.5,
    monthly_limit: 15,
    clear_daily_limit: false,
    clear_monthly_limit: false,
    retention_days: 45,
  });

  // Distinguish 0 (zero) vs empty (clear_daily_limit: true)
  putBehavior = "ok";
  await form.getByLabel("Limit harian USD").fill("");
  await form.getByLabel("Limit bulanan USD").fill("0");
  await saveBtn.click();
  await expect(form.getByTestId("ai-policy-feedback")).toContainText("tersimpan");
  expect(putPayloads).toHaveLength(2);
  expect(putPayloads[1].clear_daily_limit).toBe(true);
  expect(putPayloads[1].monthly_limit).toBe(0);
  expect(putPayloads[1].clear_monthly_limit).toBe(false);

  // 400 / 403 / 422 / network-timeout error states
  for (const [behavior, expectedText] of [
    ["err_400", "HTTP 400"],
    ["err_403", "HTTP 403"],
    ["err_422", "HTTP 422"],
  ] as const) {
    putBehavior = behavior;
    await saveBtn.click();
    await expect(form.getByTestId("ai-policy-feedback")).toContainText(expectedText);
  }
  putBehavior = "err_timeout";
  await saveBtn.click();
  await expect(form.getByTestId("ai-policy-feedback")).toBeVisible();
  await expect(saveBtn).toBeEnabled();

  // Offline mode disables Save and prevents network call
  const countBeforeOffline = putPayloads.length;
  await context.setOffline(true);
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  await expect(saveBtn).toBeDisabled();
  expect(putPayloads).toHaveLength(countBeforeOffline);
  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(saveBtn).toBeEnabled();

  // Account switch (101 -> 202) replaces unsaved draft & displays Account 202 policy, quota exhausted alert & non-double-counted held reservation
  await form.getByLabel("Limit bulanan USD").fill("99");
  activeAccountId = 202;
  state.portfolioBody = makePortfolio({ user_id: 202, account_id: 22, name: "Akun B" });
  state.automationStatusBody = makeAutomationStatus(Date.now(), {
    state: "stopped",
    mode: "observe",
    version: 1,
    heartbeat_at: null,
    allowed_actions: ["start"],
    ai_usage: {
      currency: "USD",
      spent_today: 3.5,
      spent_month: 4.5,
      daily_limit: 3.5,
      monthly_limit: 25,
    },
  });
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(form.getByLabel("Provider AI Advisor")).toHaveValue("openai");
  await expect(form.getByLabel("Limit harian USD")).toHaveValue("3.5");
  await expect(form.getByLabel("Limit bulanan USD")).toHaveValue("25");
  await expect(page.getByTestId("ai-budget-exhausted-alert")).toBeVisible();
  await expect(page.getByTestId("ai-held-reservations-banner")).toContainText("tidak dijumlahkan dua kali");

  // Keyboard focus & mobile viewport without horizontal overflow
  await form.getByLabel("Provider AI Advisor").focus();
  await expect(form.getByLabel("Provider AI Advisor")).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(2);

  // 401 on PUT wipes all private AI policy & portfolio data immediately
  putBehavior = "err_401";
  await saveBtn.click();
  await expect(page.getByTestId("session-expired-notice")).toBeVisible();
  await expect(page.getByTestId("ai-policy-form")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("M9 connection stability tracks consecutive failures, recovery count, and fits mobile 360px", async ({
  page,
}) => {
  await page.setViewportSize({ width: 360, height: 800 });
  const { state, errors } = await setupMissionControlFixtures(page);

  await page.goto("/mission-control");
  const failures = page.getByTestId("connection-consecutive-failures");
  const recoveries = page.getByTestId("connection-recovery-count");
  await expect(failures).toHaveText("0");
  await expect(recoveries).toContainText("0×");

  // Simulate /readyz 503 outage -> consecutive failure increments (>= 1x)
  state.readyStatus = 503;
  state.readyBody = { detail: "db unavailable" };
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(failures).toHaveText(/^[1-9]\d*×$/);
  await expect(recoveries).toContainText("0×");

  // Simulate recovery -> consecutive failures reset to 0 and recovery count becomes 1× with UTC stamp
  state.readyStatus = 200;
  state.readyBody = {
    status: "ready",
    paper_trading_only: true,
    live_execution_hard_disabled: true,
  };
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(failures).toHaveText("0");
  await expect(recoveries).toContainText("1×");
  await expect(recoveries).toContainText("UTC");

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(overflow).toBe(false);
  expect(errors).toEqual([]);
});

test("M12 requires explicit start and confirmation to stop, isolated by session", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  const { errors } = await setupMissionControlFixtures(page);
  const writes: string[] = [];
  const book = { equity: 10000, net: 0, win_rate: null, closed: 0, wins: 0, open: 0, drawdown: 0, exits: [] };
  const started = Math.floor(Date.now() / 1000);
  let state = "ready";
  await page.route("**/api/v1/m12/**", async (route) => {
    const req = route.request();
    const op = new URL(req.url()).pathname.split("/").pop();
    expect(req.headers()["x-asteria-account"]).toBe("101");
    if (op === "start" || op === "stop") {
      expect(req.method()).toBe("POST");
      writes.push(op);
      state = op === "start" ? "running" : "stopped";
    } else {
      expect(req.method()).toBe("GET");
    }
    return route.fulfill({
      json:
        state === "ready"
          ? { state }
          : {
              state,
              started,
              end: started + 86400,
              probe: { price: 100000, at: started + 20 },
              last: null,
              next: state === "running" ? started + 2100 : null,
              calls: 0,
              tokens: 0,
              missed: [],
              pending: false,
              error: null,
              summary: { control: book, gemini: book, journal: [] },
            },
    });
  });
  await page.goto("/mission-control#live-paper");
  const panel = page.getByRole("region", { name: /Live Paper/i });
  const start = panel.getByRole("button", { name: "Mulai simulasi 24 jam" });
  await expect(start).toBeEnabled();
  expect(writes).toEqual([]);
  await start.click();
  await expect(panel.getByText(/Harga awal/)).toBeVisible();
  await expect(panel.getByText(/Win rate.*—/)).toHaveCount(2);
  await expect(panel.getByText("Tanpa AI")).toBeVisible();
  await expect(panel.getByText("Filter Gemini")).toBeVisible();
  expect(await panel.evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
  await page.reload();
  await panel.getByRole("button", { name: "Hentikan uji" }).click();
  await panel.getByRole("button", { name: "Batal" }).click();
  expect(writes).toEqual(["start"]);
  await panel.getByRole("button", { name: "Hentikan uji" }).click();
  await panel.getByRole("button", { name: "Ya, hentikan" }).click();
  await expect(panel.getByText("Dihentikan", { exact: true })).toBeVisible();
  await expect(start).toHaveCount(0);
  expect(writes).toEqual(["start", "stop"]);
  expect(errors).toEqual([]);
});
