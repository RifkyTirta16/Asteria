import { expect, test, type Page } from "playwright/test";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
});

async function mockDeskBase(page: Page) {
  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ user_id: 1, email: "tester@example.com", role: "user" }),
    }),
  );
  await page.route("**/api/v1/markets/overview", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        markets: {
          BTC: {
            symbol: "BTC",
            mark_price: 92000,
            funding_rate_hourly: 0.0001,
            funding_rate_annualized_pct: 87.6,
            regime_1h: "trending",
            timeframes: {
              "1h": { adx_14: 28.4, efficiency_ratio_20: 0.62, trend_bias: "bullish" },
            },
          },
        },
        paper_trading_only: true,
      }),
    }),
  );
  await page.route("**/api/v1/markets/screener*", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [{ symbol: "BTC", mark_price: 92000 }] }),
    }),
  );
  await page.route("**/api/v1/desk/history*", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ debates: [] }),
    }),
  );
  await page.route("**/api/v1/desk/signals*", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        strategy_profile: "regime_filtered",
        leverage: 3,
        scanned_at_utc: "2027-01-02T14:00:00Z",
        cached: false,
        active_count: 0,
        hold_count: 0,
        signals: [],
        errors: {},
        paper_only: true,
        live_execution_blocked: true,
        no_auto_promotion: true,
      }),
    }),
  );
}

test("displays active Gemini 3.5 Flash-Lite status when LLM debate succeeds", async ({ page }) => {
  await mockDeskBase(page);
  await page.route("**/api/v1/desk/debate", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        symbol: "BTC",
        mode: "gemini",
        analysis_mode: "llm",
        provider_used: "gemini:gemini-3.5-flash-lite",
        strategy_profile: "regime_filtered",
        mark_price: 92000,
        verdict: "PROCEED",
        analyst: {
          stance: "LONG",
          thesis: "Struktur 1h dan 4h searah naik.",
          key_drivers: ["ADX 1h 28.4"],
          risk_flags: [],
        },
        skeptic: {
          stance: "PROCEED",
          thesis: "Tidak ada jebakan likuiditas berat.",
          key_drivers: [],
          risk_flags: [],
        },
        proposal: { side: "LONG" },
        notes: [],
        decision: {
          approved: true,
          position_size_coins: 0.05,
          effective_leverage: 3.0,
          margin_required_usd: 1533.33,
          actual_risk_usd: 100.0,
        },
        paper_only: true,
        live_execution_blocked: true,
      }),
    }),
  );

  await page.goto("/desk");
  const controls = page.locator(".terminal-panel", { hasText: "DEBATE ENGINE CONTROLS" });
  await controls.locator("select").nth(0).selectOption("byok");
  await controls.locator("select").nth(1).selectOption("gemini");
  await page.getByRole("button", { name: /RUN 2-STAGE AI DEBATE ON BTC-PERP/i }).click();

  const statusBanner = page.getByTestId("desk-provider-status");
  await expect(statusBanner).toBeVisible();
  await expect(statusBanner).toContainText("LLM AKTIF");
  await expect(statusBanner).toContainText("gemini:gemini-3.5-flash-lite");
  await expect(statusBanner).toContainText("PAPER ONLY");
  await expect(statusBanner).not.toHaveAttribute("role", "alert");
  await expect(statusBanner).not.toContainText("FALLBACK DETERMINISTIK");
});

test("displays fallback alert and redacted HTTP error without opening Raw JSON", async ({ page }) => {
  await mockDeskBase(page);
  await page.route("**/api/v1/desk/debate", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        symbol: "BTC",
        mode: "gemini",
        analysis_mode: "deterministic_fallback",
        provider_used: "deterministic",
        strategy_profile: "regime_filtered",
        mark_price: 92000,
        verdict: "PROCEED",
        analyst: {
          stance: "PASS",
          thesis: "Fallback deterministik aktif.",
          key_drivers: [],
          risk_flags: [],
        },
        skeptic: {
          stance: "PROCEED",
          thesis: "Tidak ada sinyal kuat.",
          key_drivers: [],
          risk_flags: [],
        },
        proposal: { side: "PASS" },
        notes: [
          "LLM call failed (gemini:gemini-3.5-flash-lite): HTTP 404 Not Found. Fell back to deterministic rule-based engine.",
        ],
        decision: { approved: false, rejection_reasons: ["No trade proposal."] },
        paper_only: true,
        live_execution_blocked: true,
      }),
    }),
  );

  await page.goto("/desk");
  const controls = page.locator(".terminal-panel", { hasText: "DEBATE ENGINE CONTROLS" });
  await controls.locator("select").nth(0).selectOption("byok");
  await controls.locator("select").nth(1).selectOption("gemini");
  await page.getByRole("button", { name: /RUN 2-STAGE AI DEBATE ON BTC-PERP/i }).click();

  const alert = page.getByTestId("desk-provider-status");
  await expect(alert).toBeVisible();
  await expect(alert).toHaveAttribute("role", "alert");
  await expect(alert).toContainText("FALLBACK DETERMINISTIK");
  await expect(alert).toContainText("HTTP 404 Not Found");
  await expect(alert).toContainText("/settings");
});

test("desk provider status banner has no horizontal overflow on 390x844 mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockDeskBase(page);
  await page.route("**/api/v1/desk/debate", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        symbol: "BTC",
        mode: "gemini",
        analysis_mode: "deterministic_fallback",
        provider_used: "deterministic",
        strategy_profile: "regime_filtered",
        mark_price: 92000,
        verdict: "PROCEED",
        analyst: { stance: "PASS", thesis: "Fallback.", key_drivers: [], risk_flags: [] },
        skeptic: { stance: "PROCEED", thesis: "PASS.", key_drivers: [], risk_flags: [] },
        proposal: { side: "PASS" },
        notes: [
          "LLM call failed (gemini:gemini-3.5-flash-lite): HTTP 404 Not Found on very_long_endpoint_path_without_spaces_for_overflow_check. Fell back to deterministic rule-based engine.",
        ],
        decision: { approved: false, rejection_reasons: ["No trade proposal."] },
        paper_only: true,
        live_execution_blocked: true,
      }),
    }),
  );

  await page.goto("/desk");
  const controls = page.locator(".terminal-panel", { hasText: "DEBATE ENGINE CONTROLS" });
  await controls.locator("select").nth(0).selectOption("byok");
  await page.getByRole("button", { name: /RUN 2-STAGE AI DEBATE ON BTC-PERP/i }).click();
  await expect(page.getByTestId("desk-provider-status")).toHaveAttribute("role", "alert");

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
});
