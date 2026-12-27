import { expect, test, type Page } from "playwright/test";
import {
  deriveOverallPosture,
  evaluateMarketFreshness,
  formatRelativeAge,
  formatUtcTimestamp,
} from "../lib/mission-control";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  locale: "en-US",
});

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
    ...initial,
  };

  const requests: Array<{ method: string; path: string }> = [];
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  await page.routeWebSocket("**/api/v1/ws/live", () => {});

  await page.route(/\/(healthz|readyz)$/, (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    requests.push({ method: req.method(), path });
    if (path === "/healthz") {
      return route.fulfill({ status: state.healthStatus, json: state.healthBody });
    }
    return route.fulfill({ status: state.readyStatus, json: state.readyBody });
  });

  await page.route("**/api/v1/**", (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    requests.push({ method: req.method(), path });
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

test("mission control helpers evaluate freshness, timestamps, and overall posture accurately", () => {
  const now = Date.parse("2026-12-27T16:00:00Z");
  expect(formatUtcTimestamp("2026-12-27T16:00:00Z")).toBe("2026-12-27 16:00:00 UTC");
  expect(formatUtcTimestamp(null)).toBe("—");
  expect(formatRelativeAge(12_000)).toBe("12 dtk lalu");
  expect(formatRelativeAge(135_000)).toBe("2 mnt 15 dtk lalu");
  expect(formatRelativeAge(null)).toBe("—");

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

  const healthyPosture = deriveOverallPosture({
    isOnline: true,
    healthPhase: "ready",
    health: { status: "ok", redis_connected: false, database_backend: "sqlite" },
    readyPhase: "ready",
    ready: { status: "ready" },
    freshness: fresh,
  });
  expect(healthyPosture.level).toBe("healthy");

  const degradedPosture = deriveOverallPosture({
    isOnline: true,
    healthPhase: "ready",
    health: { status: "ok", redis_connected: false, database_backend: "sqlite" },
    readyPhase: "error",
    ready: null,
    freshness: fresh,
  });
  expect(degradedPosture.level).toBe("degraded");
});

test("healthy state via navbar link renders live telemetry, disables bot controls, and avoids proposed APIs", async ({
  page,
}) => {
  const { requests, errors } = await setupMissionControlFixtures(page);

  await page.goto("/dashboard");
  const navLink = page.getByRole("link", { name: "MISSION CONTROL", exact: true });
  await expect(navLink).toBeVisible();
  await navLink.click();

  await expect(page).toHaveURL(/\/mission-control$/);
  await expect(page.getByRole("heading", { name: /MISSION CONTROL/ })).toBeVisible();

  // Telemetry cards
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

  // Authenticated portfolio panel
  const perfPanel = page.getByTestId("panel-performance");
  await expect(perfPanel.getByText("$10,425.50")).toBeVisible();
  await expect(perfPanel.getByText("BTC-PERP")).toBeVisible();
  await expect(perfPanel.getByText("75.0% (3W/1L)")).toBeVisible();
  await expect(perfPanel.getByText("2.45")).toBeVisible();

  // Activity and AI Budget panels show honest empty/pending C2/M4 copy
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

  // Never call proposed automation endpoints or portfolio mutation endpoints
  const forbiddenPaths = requests.filter(
    (r) =>
      r.path.includes("/automation/") ||
      r.path.includes("/portfolio/reset") ||
      r.path.includes("/portfolio/kill-switch"),
  );
  expect(forbiddenPaths).toEqual([]);
  expect(errors).toEqual([]);
});

test("failed DB readiness, stale snapshots, and API errors show explicit states, last success time, and retry recovery", async ({
  page,
}) => {
  const { state, errors } = await setupMissionControlFixtures(page);

  await page.goto("/mission-control");
  const dbCard = page.getByTestId("card-db-readiness");
  await expect(dbCard.getByText("SIAP (SELECT 1)")).toBeVisible();

  // Transition to failed /readyz + stale market snapshot (5 minutes old)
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

  // Restore healthy responses and verify retry button recovers all panels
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

test("guest hides private account data, session expiry wipes stale private data, and account switch isolates data", async ({
  page,
}) => {
  // 1. Guest state hides all private data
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
  expect(guest.errors).toEqual([]);

  // 2. Authenticated -> account switch -> session expired wipes private figures immediately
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

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  const perfPanel = page.getByTestId("panel-performance");
  await expect(perfPanel.getByText("$12,345.67")).toBeVisible();
  await expect(perfPanel.getByText("Akun: Account Alpha")).toBeVisible();

  // Switch to another account (user_id changes 101 -> 202)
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

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(perfPanel.getByText("$8,888.00", { exact: true })).toBeVisible();
  await expect(perfPanel.getByText("Akun: Account Beta")).toBeVisible();
  await expect(perfPanel.getByText("$12,345.67")).toHaveCount(0);
  await expect(perfPanel.getByText(/Sesi akun berubah/)).toBeVisible();

  // Expire session (401 on portfolio + 401 on refresh)
  guest.state.portfolioStatus = 401;
  guest.state.portfolioBody = { detail: "Token expired" };
  guest.state.refreshStatus = 401;

  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(page.getByTestId("session-expired-notice")).toBeVisible();
  await expect(perfPanel.getByText("$8,888.00")).toHaveCount(0);
  await expect(perfPanel.getByText("Account Beta")).toHaveCount(0);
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

  // Simulate hidden tab via document.hidden + visibilitychange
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

  // Restore visibility and confirm immediate refresh resumes
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: false });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.getByTestId("card-connection-status").getByText("AKTIF", { exact: true })).toBeVisible();
  await expect
    .poll(() => requests.filter((r) => r.path === "/api/v1/markets/latest").length)
    .toBeGreaterThan(countWhileHidden);

  // Keyboard focus check: interactive controls receive focus cleanly
  const retryBtn = page.getByRole("button", { name: "PERIKSA ULANG" });
  await retryBtn.focus();
  await expect(retryBtn).toBeFocused();
  const loginLink = page.getByTestId("guest-portfolio-notice").getByRole("link", { name: "LOGIN" });
  await loginLink.focus();
  await expect(loginLink).toBeFocused();
  expect(errors).toEqual([]);
});

test("responsive layout stacks single-column on mobile and multi-column on desktop without overflow", async ({
  page,
}) => {
  const { errors } = await setupMissionControlFixtures(page);

  // Mobile viewport (375x812): strict single-column layout & zero horizontal overflow
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/mission-control");
  await expect(page.getByTestId("card-api-health").getByText("SEHAT (OK)")).toBeVisible();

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

  // Tablet viewport (768x1024): zero horizontal overflow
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
