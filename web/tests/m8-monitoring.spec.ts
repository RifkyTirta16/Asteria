import { expect, test, type Page } from "playwright/test";
import type { MonitoringStatusResponse } from "../lib/api";
import {
  isMonitoringStatusResponse,
  isValidTelegramCode,
  recomputeMonitoringHeartbeat,
  validateTelegramStartUrl,
} from "../lib/api/monitoring";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  locale: "en-US",
});

function makeFreshMarkets(nowMs: number) {
  const iso = new Date(nowMs - 10_000).toISOString();
  return {
    markets: {
      BTC: {
        symbol: "BTC",
        mark_price: 96500.5,
        funding_rate_hourly: 0.00001,
        open_interest_usd: 1_200_000_000,
        volume_24h_usd: 2_500_000_000,
        spread_bps: 0.5,
        imbalance_ratio: 0.12,
        regime_1h: "trending",
        recorded_at_utc: iso,
      },
    },
    paper_trading_only: true,
  };
}

function makeMonitoringStatus(
  nowMs: number,
  overrides: {
    report?: Partial<MonitoringStatusResponse["report"]>;
    telegram?: Partial<MonitoringStatusResponse["telegram"]>;
  } = {},
): MonitoringStatusResponse {
  return {
    report: {
      paper_only: true,
      as_of: new Date(nowMs).toISOString(),
      state: "running",
      mode: "observe",
      heartbeat: "fresh",
      heartbeat_at: new Date(nowMs - 12_000).toISOString(),
      stale_after_seconds: 120,
      kill_switch_active: false,
      emergency_stop: false,
      open_positions: 0,
      ...overrides.report,
    },
    telegram: {
      state: "unlinked",
      available: true,
      expires_at: null,
      linked_at: null,
      notifications: false,
      delivery_failed: false,
      ...overrides.telegram,
    },
  };
}

async function setupCommonMocks(
  page: Page,
  config: {
    userId?: number;
    email?: string;
    monitoring?: MonitoringStatusResponse;
    monitoringHttp?: number;
    onMonitoringRequest?: (seq: number) => Promise<{ status: number; body: unknown } | null>;
    portfolioHttp?: number;
    authHttp?: number;
  } = {},
) {
  const nowMs = Date.now();
  const state = {
    userId: config.userId ?? 101,
    email: config.email ?? "alpha@asteria.test",
    authHttp: config.authHttp ?? 200,
    portfolioHttp: config.portfolioHttp ?? 200,
    monitoringHttp: config.monitoringHttp ?? 200,
    monitoring: config.monitoring ?? makeMonitoringStatus(nowMs),
    monitoringCalls: 0,
    pairCalls: 0,
    confirmCalls: 0,
    prefCalls: 0,
    revokeCalls: 0,
    lastPairBody: "" as string,
    lastConfirmBody: null as Record<string, unknown> | null,
    lastPrefBody: null as Record<string, unknown> | null,
  };
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.routeWebSocket("**/api/v1/ws/live", () => {});

  await page.route(/\/(healthz|readyz)$/, (route) => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname === "/healthz") {
      return route.fulfill({
        status: 200,
        json: {
          status: "ok",
          paper_trading_only: true,
          live_execution_hard_disabled: true,
          redis_connected: true,
          database_backend: "sqlite",
          service: "api",
        },
      });
    }
    return route.fulfill({
      status: 200,
      json: { status: "ready", paper_trading_only: true, live_execution_hard_disabled: true },
    });
  });

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;

    if (path.endsWith("/auth/me")) {
      if (state.authHttp !== 200) {
        return route.fulfill({ status: state.authHttp, json: { detail: "Unauthorized" } });
      }
      return route.fulfill({
        status: 200,
        json: {
          user_id: state.userId,
          email: state.email,
          role: "user",
          status: "active",
          paper_trading_only: true,
          live_execution_hard_disabled: true,
        },
      });
    }
    if (path.endsWith("/auth/refresh")) {
      return route.fulfill({ status: 401, json: { detail: "Session expired" } });
    }
    if (path.endsWith("/markets/latest")) {
      return route.fulfill({ status: 200, json: makeFreshMarkets(Date.now()) });
    }
    if (path.endsWith("/markets/overview")) {
      return route.fulfill({ status: 200, json: { markets: makeFreshMarkets(Date.now()).markets } });
    }
    if (path.endsWith("/portfolio")) {
      if (state.portfolioHttp !== 200) {
        return route.fulfill({ status: state.portfolioHttp, json: { detail: "Unauthorized" } });
      }
      return route.fulfill({
        status: 200,
        json: {
          account_id: state.userId,
          user_id: state.userId,
          name: `Account ${state.userId}`,
          initial_equity: 10000,
          cash_balance: 10000,
          equity_usd: 10000,
          peak_equity: 10000,
          kill_switch_active: false,
          risk_config: { max_risk_per_trade_pct: 0.02, max_leverage: 10, min_risk_reward: 2 },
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
          equity_curve: [],
          paper_trading_only: true,
        },
      });
    }
    if (path.endsWith("/automation/status")) {
      return route.fulfill({ status: 404, json: { detail: "Not Found" } });
    }
    if (path.endsWith("/automation/events")) {
      return route.fulfill({ status: 404, json: { detail: "Not Found" } });
    }
    if (path.endsWith("/alerts/events")) {
      return route.fulfill({ status: 200, json: { unread_count: 0, items: [] } });
    }
    if (path.endsWith("/settings/risk")) {
      if (state.authHttp !== 200) {
        return route.fulfill({ status: 401, json: { detail: "Unauthorized" } });
      }
      return route.fulfill({
        status: 200,
        json: {
          max_risk_per_trade_pct: 0.02,
          max_leverage: 10,
          min_risk_reward: 2,
          mandatory_stop_loss: true,
          kill_switch_active: false,
        },
      });
    }
    if (path.endsWith("/settings/byok")) {
      if (state.authHttp !== 200) {
        return route.fulfill({ status: 401, json: { detail: "Unauthorized" } });
      }
      return route.fulfill({ status: 200, json: [] });
    }
    if (path.endsWith("/monitoring/status")) {
      state.monitoringCalls += 1;
      if (config.onMonitoringRequest) {
        const custom = await config.onMonitoringRequest(state.monitoringCalls);
        if (custom) {
          return route.fulfill({ status: custom.status, json: custom.body });
        }
      }
      return route.fulfill({
        status: state.monitoringHttp,
        headers: { "cache-control": "private, no-store" },
        json: state.monitoringHttp === 200 ? state.monitoring : { detail: "Monitoring error" },
      });
    }
    return route.fulfill({ status: 200, json: {} });
  });

  return { state, errors };
}

test("M8 monitoring helpers validate t.me origin, 16-hex code, shape guard, and heartbeat recomputation", () => {
  expect(validateTelegramStartUrl("https://t.me/asteria_paper_bot?start=abcdef0123456789")).toBe(
    "https://t.me/asteria_paper_bot?start=abcdef0123456789",
  );
  expect(validateTelegramStartUrl("http://t.me/asteria_paper_bot?start=abcdef0123456789")).toBeNull();
  expect(validateTelegramStartUrl("https://evil.t.me/asteria_bot?start=abcdef0123456789")).toBeNull();
  expect(validateTelegramStartUrl("https://t.me.evil.com/bot?start=abcdef0123456789")).toBeNull();
  expect(validateTelegramStartUrl("javascript:alert(1)")).toBeNull();
  expect(validateTelegramStartUrl("https://t.me/asteria_bot")).toBeNull();

  expect(isValidTelegramCode("0123456789abcdef")).toBe(true);
  expect(isValidTelegramCode("0123456789ABCDEF")).toBe(true);
  expect(isValidTelegramCode("0123456789abcde")).toBe(false);
  expect(isValidTelegramCode("0123456789abcdeg")).toBe(false);

  expect(isMonitoringStatusResponse({})).toBe(false);
  const sample = makeMonitoringStatus(Date.parse("2026-12-29T12:00:00Z"));
  expect(isMonitoringStatusResponse(sample)).toBe(true);

  const stale = recomputeMonitoringHeartbeat(sample.report, Date.parse("2026-12-29T12:05:00Z"));
  expect(stale.state).toBe("stale");
  const skew = recomputeMonitoringHeartbeat(sample.report, Date.parse("2026-12-29T11:58:00Z"));
  expect(skew.state).toBe("stale");
  expect(skew.futureSkew).toBe(true);
});

test("M8-UI-1 mobile (360px) renders degraded + fresh heartbeat separately, 0 vs null positions, and offline Telegram worker with zero overflow", async ({
  page,
}) => {
  const nowMs = Date.now();
  await page.setViewportSize({ width: 360, height: 800 });
  const { state, errors } = await setupCommonMocks(page, {
    monitoring: makeMonitoringStatus(nowMs, {
      report: {
        state: "degraded",
        mode: "paper",
        heartbeat: "fresh",
        heartbeat_at: new Date(nowMs - 5_000).toISOString(),
        stale_after_seconds: 120,
        kill_switch_active: true,
        emergency_stop: true,
        open_positions: null,
      },
      telegram: {
        state: "unlinked",
        available: false,
      },
    }),
  });

  await page.goto("/mission-control");
  const card = page.getByTestId("mobile-monitoring-card");
  await expect(card).toBeVisible();
  await expect(card.getByText("PAPER ONLY")).toBeVisible();
  await expect(card.getByText("BOT: DEGRADED")).toBeVisible();
  await expect(card.getByText("DEGRADED MESKI HEARTBEAT FRESH")).toBeVisible();
  await expect(card.getByText("as_of server (bukan heartbeat)")).toBeVisible();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveText("Belum ada akun");
  await expect(card.getByText("Akun paper belum ada")).toBeVisible();
  await expect(card.getByText("WORKER TELEGRAM BELUM SIAP")).toBeVisible();
  await expect(card.getByText("PERLU ACK")).toBeVisible();
  await expect(card.getByRole("link", { name: "ATUR TELEGRAM" })).toHaveAttribute(
    "href",
    "/settings#telegram",
  );
  // Read-only card must not contain bot action buttons
  await expect(
    card.getByRole("button", { name: /START BOT|PAUSE BOT|RESUME BOT|EMERGENCY STOP/i }),
  ).toHaveCount(0);

  // Switch to open_positions = 0 explicitly distinct from null
  state.monitoring = makeMonitoringStatus(Date.now(), {
    report: {
      state: "running",
      mode: "observe",
      open_positions: 0,
      kill_switch_active: false,
      emergency_stop: false,
    },
    telegram: { state: "linked", available: true, notifications: false, delivery_failed: false },
  });
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveText("0");
  await expect(card.getByText("Akun aktif tanpa posisi")).toBeVisible();
  await expect(card.getByText("NOTIFIKASI: MATI")).toBeVisible();

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(overflow).toBe(false);
  expect(errors).toEqual([]);
});

test("M8-UI-1 guest, error retry, account switch & slow out-of-order response isolation", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  let resolveFirstSlow: ((val: { status: number; body: unknown }) => void) | null = null;
  const { state, errors } = await setupCommonMocks(page, {
    onMonitoringRequest: async (seq) => {
      if (seq === 1) {
        return new Promise((resolve) => {
          resolveFirstSlow = resolve;
        });
      }
      return null;
    },
  });

  await page.goto("/mission-control");
  const card = page.getByTestId("mobile-monitoring-card");
  await expect(card.getByTestId("mobile-monitoring-loading")).toBeVisible();

  // Switch account before slow response #1 arrives
  state.userId = 202;
  state.email = "beta@asteria.test";
  state.monitoring = makeMonitoringStatus(Date.now(), {
    report: { state: "stopped", mode: "observe", open_positions: 3 },
    telegram: { state: "unlinked", available: true },
  });
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveText("3");

  // Resolve slow stale response #1 from account 101 — must be ignored
  if (resolveFirstSlow) {
    (resolveFirstSlow as (val: { status: number; body: unknown }) => void)({
      status: 200,
      body: makeMonitoringStatus(Date.now(), {
        report: { state: "running", mode: "paper", open_positions: 99 },
        telegram: { state: "linked", available: true, notifications: true },
      }),
    });
  }
  await page.waitForTimeout(250);
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveText("3");

  // Simulate 500 error (must NOT show old healthy state)
  state.monitoringHttp = 500;
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(card.getByTestId("mobile-monitoring-error")).toBeVisible();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveCount(0);

  // Guest 401 wipes private data immediately
  state.portfolioHttp = 401;
  state.authHttp = 401;
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(card.getByText(/Sesi akun telah berakhir|Sesi tamu aktif/)).toBeVisible();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("M8-UI-2 full Telegram pairing flow, malicious URL rejection, reload recreate/cancel, wrong/valid code, delivery_failed, worker-offline revoke & keyboard dialog", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const nowMs = Date.now();
  const expiresAt = new Date(nowMs + 5 * 60_000).toISOString();
  const { state, errors } = await setupCommonMocks(page, {
    monitoring: makeMonitoringStatus(nowMs, {
      telegram: { state: "unlinked", available: true, notifications: false },
    }),
  });

  let nextPairUrl = "https://evil.example/steal?start=secret123456";
  let confirmBehavior: "409" | "200" | "429" = "409";
  let pairCount = 0;
  let confirmCount = 0;
  let prefCount = 0;
  let revokeCount = 0;

  await page.route("**/api/v1/monitoring/telegram/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;

    if (path.endsWith("/telegram/pair") && req.method() === "POST") {
      pairCount += 1;
      expect(req.postData() ?? "").toBe("");
      state.monitoring = makeMonitoringStatus(Date.now(), {
        telegram: { state: "pending", available: true, expires_at: expiresAt },
      });
      await new Promise((r) => setTimeout(r, 80));
      return route.fulfill({
        status: 201,
        json: { start_url: nextPairUrl, expires_at: expiresAt },
      });
    }
    if (path.endsWith("/telegram/confirm") && req.method() === "POST") {
      confirmCount += 1;
      const body = req.postDataJSON() as { code: string };
      expect(Object.keys(body)).toEqual(["code"]);
      if (confirmBehavior === "429") {
        return route.fulfill({ status: 429, json: { detail: "Too Many Requests" } });
      }
      if (confirmBehavior === "409") {
        return route.fulfill({ status: 409, json: { detail: "TELEGRAM_PAIR_INVALID_OR_EXPIRED" } });
      }
      state.monitoring = makeMonitoringStatus(Date.now(), {
        telegram: {
          state: "linked",
          available: true,
          linked_at: new Date().toISOString(),
          notifications: false,
          delivery_failed: false,
        },
      });
      return route.fulfill({ status: 200, json: { state: "linked", notifications: false } });
    }
    if (path.endsWith("/telegram/preferences") && req.method() === "PUT") {
      prefCount += 1;
      const body = req.postDataJSON() as { notifications: boolean };
      expect(Object.keys(body)).toEqual(["notifications"]);
      state.monitoring = makeMonitoringStatus(Date.now(), {
        telegram: {
          ...state.monitoring.telegram,
          state: "linked",
          notifications: body.notifications,
          delivery_failed: body.notifications, // show delivery_failed once enabled
        },
      });
      return route.fulfill({ status: 200, json: { notifications: body.notifications } });
    }
    return route.continue();
  });

  await page.route("**/api/v1/monitoring/telegram", async (route) => {
    if (route.request().method() === "DELETE") {
      revokeCount += 1;
      state.monitoring = makeMonitoringStatus(Date.now(), {
        telegram: { state: "unlinked", available: state.monitoring.telegram.available, notifications: false },
      });
      return route.fulfill({ status: 200, json: { state: "unlinked" } });
    }
    return route.continue();
  });

  await page.goto("/settings#telegram");
  const panel = page.getByTestId("telegram-monitoring-panel");
  await expect(panel.getByText("BELUM TERHUBUNG")).toBeVisible();

  // 1. Malicious non-https://t.me URL is rejected
  await panel.getByRole("button", { name: "BUAT TAUTAN TELEGRAM" }).click();
  await expect(panel.getByTestId("telegram-feedback")).toContainText("https://t.me");
  await expect(panel.getByTestId("telegram-start-link")).toHaveCount(0);

  // 2. Valid pair + double-click sends only 1 request + URL not stored anywhere persistent
  nextPairUrl = "https://t.me/asteria_paper_bot?start=secrettoken123456";
  pairCount = 0;
  const recreateBtn = panel.getByRole("button", { name: "BUAT ULANG TAUTAN" });
  await recreateBtn.dblclick();
  const startLink = panel.getByTestId("telegram-start-link");
  await expect(startLink).toBeVisible();
  await expect(startLink).toHaveAttribute("href", nextPairUrl);
  await expect(startLink).toHaveAttribute("rel", "noreferrer noopener");
  expect(pairCount).toBe(1);

  const leakCheck = await page.evaluate(() => ({
    href: window.location.href,
    ls: JSON.stringify(localStorage),
    ss: JSON.stringify(sessionStorage),
  }));
  expect(leakCheck.href).not.toContain("secrettoken");
  expect(leakCheck.ls).not.toContain("secrettoken");
  expect(leakCheck.ss).not.toContain("secrettoken");

  // 3. Reload while awaiting_confirmation hides start_url and offers recreate/cancel
  state.monitoring = makeMonitoringStatus(Date.now(), {
    telegram: { state: "awaiting_confirmation", available: true, expires_at: expiresAt },
  });
  await page.reload();
  await expect(panel.getByTestId("telegram-start-link")).toHaveCount(0);
  await expect(panel.getByText(/Tautan awal tidak dapat dibaca ulang/)).toBeVisible();
  await expect(panel.getByRole("button", { name: "BUAT ULANG TAUTAN" })).toBeVisible();
  await expect(panel.getByRole("button", { name: "BATALKAN PEMASANGAN" })).toBeVisible();

  // 4. Input has autofill protection; invalid code rejected; 409 clears code; valid code links with notifications=false
  const codeField = panel.locator("#telegram-verification-code");
  await expect(codeField).toHaveAttribute("autocomplete", "off");
  await codeField.fill("not-hex");
  await expect(panel.getByRole("button", { name: "KONFIRMASI KODE" })).toBeDisabled();

  confirmBehavior = "409";
  await codeField.fill("0123456789abcdef");
  await panel.getByRole("button", { name: "KONFIRMASI KODE" }).click();
  await expect(panel.getByTestId("telegram-feedback")).toContainText("salah, sudah dipakai");
  await expect(codeField).toHaveValue("");
  expect(confirmCount).toBe(1);

  confirmBehavior = "429";
  await codeField.fill("0123456789abcdef");
  await panel.getByRole("button", { name: "KONFIRMASI KODE" }).click();
  await expect(panel.getByTestId("telegram-feedback")).toContainText("Terlalu banyak percobaan");

  confirmBehavior = "200";
  await codeField.fill("0123456789abcdef");
  await panel.getByRole("button", { name: "KONFIRMASI KODE" }).click();
  await expect(panel.getByText("CHAT PRIBADI TERHUBUNG")).toBeVisible();
  await expect(panel.getByText("MATI (DEFAULT)", { exact: true })).toBeVisible();

  // 5. Enable notifications -> delivery_failed warning + /status & /unlink instructions
  await panel.getByRole("button", { name: "AKTIFKAN NOTIFIKASI" }).click();
  await expect(panel.getByTestId("telegram-delivery-failed")).toBeVisible();
  await expect(panel.getByText("/status").first()).toBeVisible();
  await expect(panel.getByText("/unlink").first()).toBeVisible();
  expect(prefCount).toBe(1);

  // 6. Worker offline (available=false): disabling notifications & revoking STILL work
  state.monitoring = makeMonitoringStatus(Date.now(), {
    telegram: {
      state: "linked",
      available: false,
      linked_at: new Date().toISOString(),
      notifications: true,
      delivery_failed: true,
    },
  });
  await panel.getByRole("button", { name: "PERIKSA STATUS" }).click();
  await expect(panel.getByTestId("telegram-worker-offline-banner")).toBeVisible();
  await expect(panel.getByRole("button", { name: "MATIKAN NOTIFIKASI" })).toBeEnabled();
  await panel.getByRole("button", { name: "MATIKAN NOTIFIKASI" }).click();
  await expect(panel.getByText("MATI (DEFAULT)", { exact: true })).toBeVisible();
  await expect(panel.getByRole("button", { name: "AKTIFKAN NOTIFIKASI" })).toBeDisabled();

  // 7. Keyboard dialog: open -> Escape closes -> focus returns -> open -> confirm revoke
  const revokeTrigger = panel.getByRole("button", { name: "PUTUSKAN TAUTAN TELEGRAM" });
  await revokeTrigger.focus();
  await revokeTrigger.press("Enter");
  const dialog = page.getByRole("dialog", { name: /Konfirmasi Pemutusan Tautan/ });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(revokeTrigger).toBeFocused();
  await revokeTrigger.click();
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "YA, CABUT TAUTAN" }).click();
  await expect(panel.getByText("BELUM TERHUBUNG")).toBeVisible();
  expect(revokeCount).toBe(1);

  // Zero horizontal overflow at 390px
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
  );
  expect(overflow).toBe(false);
  expect(errors).toEqual([]);
});

test("M8-UI-2 cross-tab logout BroadcastChannel clears settings and Telegram panel immediately", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const { errors } = await setupCommonMocks(page, {
    monitoring: makeMonitoringStatus(Date.now(), {
      telegram: { state: "linked", available: true, notifications: false },
    }),
  });

  await page.goto("/settings");
  await expect(page.getByTestId("telegram-monitoring-panel")).toBeVisible();
  await expect(page.getByText("CHAT PRIBADI TERHUBUNG")).toBeVisible();

  // Simulate another tab logging out via BroadcastChannel("asteria-auth")
  await page.evaluate(() => {
    const ch = new BroadcastChannel("asteria-auth");
    ch.postMessage({ type: "logout", at: Date.now() });
    ch.close();
  });

  await expect(page.getByText(/Login untuk mengelola risiko/)).toBeVisible();
  await expect(page.getByTestId("telegram-monitoring-panel")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("M8-UI-1 empty/waiting state, hidden-tab session expiry & offline telemetry guard", async ({
  page,
  context,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const nowMs = Date.now();
  const { state, errors } = await setupCommonMocks(page, {
    monitoring: makeMonitoringStatus(nowMs, {
      report: {
        state: null,
        mode: null,
        heartbeat: "inactive",
        heartbeat_at: null,
        stale_after_seconds: null,
        kill_switch_active: null,
        emergency_stop: null,
        open_positions: null,
      },
      telegram: { state: "unlinked", available: false },
    }),
  });

  await page.goto("/mission-control");
  const card = page.getByTestId("mobile-monitoring-card");
  await expect(card.getByText("BOT: BELUM ADA DATA")).toBeVisible();
  await expect(card.getByText("MODE: BELUM ADA DATA")).toBeVisible();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveText("Belum ada akun");

  // Running bot without heartbeat_at -> explicitly waiting
  state.monitoring = makeMonitoringStatus(Date.now(), {
    report: {
      state: "running",
      mode: "observe",
      heartbeat: "waiting",
      heartbeat_at: null,
      stale_after_seconds: 120,
      kill_switch_active: false,
      emergency_stop: false,
      open_positions: 0,
    },
    telegram: { state: "unlinked", available: true },
  });
  await page.getByRole("button", { name: "PERIKSA ULANG" }).click();
  await expect(card.getByText("MENUNGGU HEARTBEAT")).toBeVisible();

  // Go offline -> alert banner shown and stale healthy metrics hidden
  await context.setOffline(true);
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  await expect(card.getByTestId("mobile-monitoring-offline")).toBeVisible();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveCount(0);
  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveText("0");

  // Simulate hidden tab + session expiry while hidden -> private data wiped immediately
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new Event("asteria-session-expired"));
  });
  await expect(card.getByText(/Sesi akun telah berakhir|Sesi tamu aktif/)).toBeVisible();
  await expect(card.getByTestId("mobile-monitoring-open-positions")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("M8-UI-2 pairing expiry clears secrets, 403/503 re-reads status without silent retry & offline blocks mutations", async ({
  page,
  context,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const nowMs = Date.now();
  const { state, errors } = await setupCommonMocks(page, {
    monitoring: makeMonitoringStatus(nowMs, {
      telegram: { state: "unlinked", available: true, notifications: false },
    }),
  });

  let pairHttp = 201;
  let pairCount = 0;
  let shortExpiresAt = new Date(Date.now() + 1800).toISOString();

  await page.route("**/api/v1/monitoring/telegram/pair", async (route) => {
    pairCount += 1;
    if (pairHttp !== 201) {
      return route.fulfill({
        status: pairHttp,
        json: { detail: pairHttp === 503 ? "TELEGRAM_UNAVAILABLE" : "CSRF_INVALID" },
      });
    }
    shortExpiresAt = new Date(Date.now() + 1800).toISOString();
    state.monitoring = makeMonitoringStatus(Date.now(), {
      telegram: { state: "awaiting_confirmation", available: true, expires_at: shortExpiresAt },
    });
    return route.fulfill({
      status: 201,
      json: {
        start_url: "https://t.me/asteria_paper_bot?start=expiringtoken123456",
        expires_at: shortExpiresAt,
      },
    });
  });

  await page.goto("/settings#telegram");
  const panel = page.getByTestId("telegram-monitoring-panel");
  await expect(panel.getByText("BELUM TERHUBUNG")).toBeVisible();

  // 1. 403 CSRF failure -> explicit message, status re-read, no silent retry
  const before403 = state.monitoringCalls;
  pairHttp = 403;
  await panel.getByRole("button", { name: "BUAT TAUTAN TELEGRAM" }).click();
  await expect(panel.getByTestId("telegram-feedback")).toContainText("CSRF");
  await expect.poll(() => state.monitoringCalls).toBeGreaterThan(before403);
  expect(pairCount).toBe(1);

  // 2. 503 TELEGRAM_UNAVAILABLE -> explicit message, status re-read, no silent retry
  const before503 = state.monitoringCalls;
  pairHttp = 503;
  await panel.getByRole("button", { name: "BUAT TAUTAN TELEGRAM" }).click();
  await expect(panel.getByTestId("telegram-feedback")).toContainText("Worker Telegram belum siap");
  await expect.poll(() => state.monitoringCalls).toBeGreaterThan(before503);
  expect(pairCount).toBe(2);

  // 3. Valid pair with short expiry -> countdown expires -> clears start_url and code input automatically
  pairHttp = 201;
  await panel.getByRole("button", { name: "BUAT TAUTAN TELEGRAM" }).click();
  await expect(panel.getByTestId("telegram-start-link")).toBeVisible();
  const codeField = panel.locator("#telegram-verification-code");
  await codeField.fill("0123456789abcdef");

  await expect(panel.getByTestId("telegram-countdown")).toContainText("Kedaluwarsa", { timeout: 6000 });
  await expect(panel.getByTestId("telegram-start-link")).toHaveCount(0);
  await expect(panel.locator("#telegram-verification-code")).toHaveCount(0);

  // 4. Offline blocks Telegram, Risk & BYOK mutations and queues nothing on reconnect
  const pairBeforeOffline = pairCount;
  await context.setOffline(true);
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  await expect(panel.getByText(/KONEKSI OFFLINE/)).toBeVisible();
  await expect(panel.getByRole("button", { name: "BUAT ULANG TAUTAN" })).toBeDisabled();
  await expect(panel.getByRole("button", { name: "BATALKAN PEMASANGAN" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "SIMPAN KONFIGURASI RISIKO" })).toBeDisabled();

  await context.setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await page.waitForTimeout(400);
  expect(pairCount).toBe(pairBeforeOffline);
  expect(errors).toEqual([]);
});
