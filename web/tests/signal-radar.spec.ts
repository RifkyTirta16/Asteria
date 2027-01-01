import { expect, test, type Page } from "playwright/test";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
});

function makeSignalsPayload() {
  return {
    strategy_profile: "regime_filtered",
    leverage: 3.0,
    scanned_at_utc: "2027-01-01T16:30:00Z",
    cached: false,
    active_count: 2,
    hold_count: 1,
    signals: [
      {
        symbol: "BTC",
        action: "LONG",
        mark_price: 49200.0,
        entry_price: 49200.0,
        stop_loss: 48500.0,
        take_profit: 51160.0,
        stop_distance_pct: 1.42,
        target_distance_pct: 3.98,
        risk_reward: 2.8,
        analyst_stance: "LONG",
        skeptic_verdict: "PROCEED",
        regime_1h: "trending",
        trend_1h: "bullish",
        trend_4h: "bullish",
        adx_1h: 34.5,
        funding_rate_hourly: 0.000012,
        funding_rate_annualized_pct: 10.5,
        reason_id: "Setup LONG (regime_filtered): tren 4j bullish, rezim 1j trending, R:R 1:2.80.",
        thesis: "Momentum naik selaras 1j dan 4j.",
        source: "db_snapshot",
      },
      {
        symbol: "SOL",
        action: "SHORT",
        mark_price: 142.5,
        entry_price: 142.5,
        stop_loss: 146.0,
        take_profit: 132.7,
        stop_distance_pct: 2.46,
        target_distance_pct: 6.88,
        risk_reward: 2.8,
        analyst_stance: "SHORT",
        skeptic_verdict: "CAUTION",
        regime_1h: "trending",
        trend_1h: "bearish",
        trend_4h: "bearish",
        adx_1h: 29.1,
        funding_rate_hourly: 0.000015,
        funding_rate_annualized_pct: 13.1,
        reason_id: "Setup SHORT (regime_filtered): tren 4j bearish, rezim 1j trending, R:R 1:2.80.",
        thesis: "Breakout turun terkonfirmasi.",
        source: "db_snapshot",
      },
      {
        symbol: "ETH",
        action: "HOLD",
        mark_price: 2950.0,
        entry_price: null,
        stop_loss: null,
        take_profit: null,
        stop_distance_pct: null,
        target_distance_pct: null,
        risk_reward: null,
        analyst_stance: "PASS",
        skeptic_verdict: "CAUTION",
        regime_1h: "volatile_chop",
        trend_1h: "neutral",
        trend_4h: "neutral",
        adx_1h: 19.4,
        funding_rate_hourly: 0.00001,
        funding_rate_annualized_pct: 8.76,
        reason_id: "HOLD — pasar sedang chop (bergerak liar bolak-balik, rawan stop loss).",
        thesis: "Tunggu tren bersih.",
        source: "db_snapshot",
      },
    ],
    errors: {},
    paper_only: true,
    live_execution_blocked: true,
    no_auto_promotion: true,
  };
}

async function mockCommonApis(
  page: Page,
  signalsHandler: (attempt: number) => { status: number; body: unknown },
) {
  let signalCalls = 0;
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/desk/signals")) {
      signalCalls += 1;
      const resp = signalsHandler(signalCalls);
      return route.fulfill({
        status: resp.status,
        contentType: "application/json",
        body: JSON.stringify(resp.body),
      });
    }
    if (url.pathname.endsWith("/markets/overview")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ markets: {}, whales: [], exchange_flow: null }),
      });
    }
    if (url.pathname.endsWith("/markets/screener")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], universe_count: 0, filtered_count: 0 }),
      });
    }
    if (url.pathname.endsWith("/desk/history")) {
      return route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Not authenticated" }),
      });
    }
    if (url.pathname.endsWith("/portfolio") || url.pathname.endsWith("/auth/me")) {
      return route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Not authenticated" }),
      });
    }
    if (url.pathname.endsWith("/research/reports")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          report_id: "walk_forward_ranging_180d",
          available: false,
          note: "fixture",
          graduation_gate: { passed: 0, total: 6, live_execution_unlocked: false, checks: [] },
        }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "ok" }),
    });
  });
}

test("Signal Radar on /desk displays LONG/SHORT/HOLD and selects symbol & side on click", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await mockCommonApis(page, () => ({ status: 200, body: makeSignalsPayload() }));

  await page.goto("/desk");
  const panel = page.getByTestId("signal-radar-panel");
  await expect(panel).toBeVisible({ timeout: 20000 });
  await expect(panel.getByText("AKTIF: 2")).toBeVisible();
  await expect(panel.getByText("HOLD: 1")).toBeVisible();
  await expect(panel.getByText("PAPER ONLY")).toBeVisible();
  await expect(panel.getByText("BTC-PERP")).toBeVisible();
  await expect(panel.getByText("SOL-PERP")).toBeVisible();
  await expect(panel.getByText("ETH-PERP")).toBeVisible();
  await expect(panel.getByText("CHOP", { exact: true })).toBeVisible();
  await expect(panel.getByText(/Setup SHORT/).first()).toBeVisible();

  // Select SOL SHORT row
  const solRow = panel.getByRole("row", { name: /SOL-PERP/ });
  await solRow.getByRole("button", { name: "PILIH" }).click();
  await expect(page.getByRole("button", { name: "RUN 2-STAGE AI DEBATE ON SOL-PERP" })).toBeVisible();
  await expect(page.getByRole("button", { name: "PREPARE SHORT SOL" })).toBeVisible();
});

test("/desk deep link pre-populates symbol, side, and strategy profile", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await mockCommonApis(page, () => ({ status: 200, body: makeSignalsPayload() }));

  await page.goto("/desk?symbol=ETH&side=SHORT&profile=structural_trend_v2");
  await expect(page.getByRole("button", { name: "RUN 2-STAGE AI DEBATE ON ETH-PERP" })).toBeVisible({
    timeout: 20000,
  });
  await expect(page.getByRole("button", { name: "PREPARE SHORT ETH" })).toBeVisible();
  await expect(page.getByLabel("Profil strategi Radar Sinyal")).toHaveValue("structural_trend_v2");
});

test("/dashboard renders compact Signal Radar linking to /desk", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await mockCommonApis(page, () => ({ status: 200, body: makeSignalsPayload() }));

  await page.goto("/dashboard");
  const panel = page.getByTestId("signal-radar-panel");
  await expect(panel).toBeVisible({ timeout: 20000 });
  const link = panel.getByRole("link", { name: /ANALISIS/ }).first();
  await expect(link).toHaveAttribute("href", /\/desk\?symbol=BTC/);
});

test("Signal Radar fits 360px mobile without horizontal page overflow", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await mockCommonApis(page, () => ({ status: 200, body: makeSignalsPayload() }));

  await page.goto("/desk");
  await expect(page.getByTestId("signal-radar-panel")).toBeVisible({ timeout: 20000 });
  const noOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
  expect(noOverflow).toBe(true);
});

test("Signal Radar shows error alert and recovers cleanly on retry", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await mockCommonApis(page, (attempt) =>
    attempt === 1
      ? { status: 503, body: { detail: "Snapshot belum tersedia" } }
      : { status: 200, body: makeSignalsPayload() },
  );

  await page.goto("/desk");
  const errBox = page.getByTestId("signal-radar-error");
  await expect(errBox).toBeVisible({ timeout: 20000 });
  await expect(errBox.getByText(/Snapshot belum tersedia/)).toBeVisible();
  await errBox.getByRole("button", { name: "COBA LAGI" }).click();
  await expect(page.getByTestId("signal-radar-panel").getByText("BTC-PERP")).toBeVisible({
    timeout: 20000,
  });
});
