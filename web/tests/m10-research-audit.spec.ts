import { expect, test, type Page } from "playwright/test";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
});

function makeM10Fixture() {
  return {
    report_id: "walk_forward_ranging_180d",
    available: true,
    generated_at_utc: "2026-12-09T00:00:00Z",
    note: "Sumber nyata: fixture offline untuk pengujian UI M10.",
    graduation_gate: {
      passed: 1,
      total: 6,
      live_execution_unlocked: false,
      ready_for_controlled_auto: false,
      verdict: "PAPER ONLY — BELUM LULUS",
      checks: [
        {
          name: "oos_positive_expectancy",
          passed: false,
          actual: "-$12.00",
          threshold: "> $0",
          detail: "Expectancy negatif.",
        },
      ],
    },
    summary: {
      symbols: ["BTC", "ETH", "SOL"],
      evaluation_bars_1h: 4865,
      evaluation_days: 202.71,
      ranging_share_pct: 40.0,
      trending_share_pct: 35.0,
      volatile_chop_share_pct: 25.0,
      regime_filtered_oos: { net_return_pct: -4.2, profit_factor: 0.7, total_trades: 30 },
      baseline_legacy_oos: { net_return_pct: -8.1, profit_factor: 0.55, total_trades: 60 },
    },
    trade_regime_breakdown: {},
    multi_fold: { anchored_expanding: { folds: [] }, rolling_window: { folds: [] } },
    strategy_lab_v2: null,
    m10_suite: {
      schema_version: "m10_research_suite_v1",
      paper_only: true,
      no_auto_promotion: true,
      worker_activation_allowed: false,
      budget_approved_usd: 0.0,
      min_sample_trades: 20,
      windows: [
        {
          window_id: "recent_90d",
          label: "Window A · 90 Hari Terbaru",
          schema_version: "m10_baseline_v2",
          dataset_id: "m10ds-db5d1102dc11",
          dataset_hash: "db5d1102dc11f2a3012fa2cec5768084923af25a4a62e373dff0ba6da33f95f2",
          dataset_complete: true,
          symbols: ["BTC", "ETH", "SOL"],
          train_ratio: 0.6,
          paper_only: true,
          no_auto_promotion: true,
          worker_activation_allowed: false,
          budget_approved_usd: 0.0,
          evaluation: {
            validation: { bars: 432, start_ms: 1795626000000, end_ms: 1797177600000, ratio: 0.2 },
            test: { bars: 432, start_ms: 1797181200000, end_ms: 1798732800000, ratio: 0.2 },
            initial_balance_usd: 10000,
            requested_leverage: 3.0,
            taker_fee_bps: 5,
            slippage_bps: 5,
            stress_multiplier: 2,
            reset_portfolio: true,
            close_open_at_end: true,
          },
          best_oos_profile: "structural_trend_v2",
          best_oos_return_pct: -1.8827,
          profiles: [
            {
              profile: "baseline_legacy",
              validation_return_pct: -9.7566,
              validation_trades: 27,
              oos_return_pct: -11.4921,
              oos_trades: 27,
              stress_return_pct: -16.8846,
              stress_trades: 29,
              oos_buy_and_hold_pct: 4.1284,
              oos_max_drawdown_pct: 17.8939,
              oos_win_rate_pct: 25.93,
              oos_profit_factor: 0.5864,
              oos_expectancy_usd: -42.5634,
              oos_fees_usd: 171.7409,
              oos_funding_usd: -3.0231,
            },
            {
              profile: "structural_trend_v2",
              validation_return_pct: 1.5903,
              validation_trades: 1,
              oos_return_pct: -1.8827,
              oos_trades: 3,
              stress_return_pct: -2.0938,
              stress_trades: 3,
              oos_buy_and_hold_pct: 4.1284,
              oos_max_drawdown_pct: 4.037,
              oos_win_rate_pct: 33.33,
              oos_profit_factor: 0.1158,
              oos_expectancy_usd: -62.7583,
              oos_fees_usd: 10.5805,
              oos_funding_usd: -7.8234,
            },
          ],
          hypotheses: {
            schema_version: "m10_hypothesis_lab_v1",
            baseline_best_oos_profile: "structural_trend_v2",
            baseline_best_oos_return_pct: -1.8827,
            best_hypothesis: "funding_carry_trend_4h",
            best_hypothesis_oos_return_pct: 1.0606,
            paper_only: true,
            no_auto_promotion: true,
            worker_activation_allowed: false,
            hypotheses: [
              {
                hypothesis: "donchian_4h_trend",
                profile: "donchian_4h_trend",
                validation_return_pct: 4.1253,
                validation_trades: 6,
                oos_return_pct: -5.7437,
                oos_trades: 8,
                stress_return_pct: -6.1057,
                stress_trades: 8,
                oos_buy_and_hold_pct: 4.8635,
                oos_max_drawdown_pct: 8.4283,
                oos_win_rate_pct: 0,
                oos_profit_factor: 0,
                oos_expectancy_usd: -71.7966,
                oos_fees_usd: 18.5863,
                oos_funding_usd: -1.2606,
                gate_passed: false,
                gate_failed_checks: ["sufficient_sample", "positive_oos_return"],
              },
              {
                hypothesis: "funding_carry_trend_4h",
                profile: "funding_carry_trend_4h",
                validation_return_pct: -6.7306,
                validation_trades: 5,
                oos_return_pct: 1.0606,
                oos_trades: 4,
                stress_return_pct: 0.8822,
                stress_trades: 4,
                oos_buy_and_hold_pct: 4.8635,
                oos_max_drawdown_pct: 4.0298,
                oos_win_rate_pct: 50,
                oos_profit_factor: 1.8404,
                oos_expectancy_usd: 26.5146,
                oos_fees_usd: 8.9511,
                oos_funding_usd: -16.009,
                gate_passed: false,
                gate_failed_checks: ["sufficient_sample"],
              },
              {
                hypothesis: "rel_strength_rotation_4h",
                profile: "rel_strength_rotation_4h",
                validation_return_pct: 1.9643,
                validation_trades: 13,
                oos_return_pct: -6.2552,
                oos_trades: 13,
                stress_return_pct: -6.8512,
                stress_trades: 13,
                oos_buy_and_hold_pct: 4.8635,
                oos_max_drawdown_pct: 6.9045,
                oos_win_rate_pct: 15.38,
                oos_profit_factor: 0.1109,
                oos_expectancy_usd: -48.1172,
                oos_fees_usd: 31.2698,
                oos_funding_usd: -2.2987,
                gate_passed: false,
                gate_failed_checks: ["sufficient_sample", "positive_oos_return"],
              },
            ],
          },
          diagnostics: {
            dataset_id: "m10ds-db5d1102dc11",
            test_window_label: "2026-12-13 17:00 hingga 2026-12-31 17:00 UTC (432 jam).",
            validation_window_label: "2026-11-25 17:00 hingga 2026-12-13 17:00 UTC (432 jam).",
            test_summary: [
              {
                portfolio: "BTC",
                profile: "regime_filtered",
                losses: 7,
                trades: 9,
                price_usd: -164.03,
                slippage_usd: 44.77,
                fees_usd: 44.77,
                funding_usd: -2.0,
                floor_usd: 0.0,
                net_usd: -255.57,
                return_pct: -2.56,
              },
            ],
            validation_summary: [
              {
                portfolio: "BTC",
                profile: "regime_filtered",
                losses: 4,
                trades: 5,
                price_usd: -30.92,
                slippage_usd: 17.05,
                fees_usd: 17.05,
                funding_usd: 4.03,
                floor_usd: 0.0,
                net_usd: -61.0,
                return_pct: -0.61,
              },
            ],
            cases: [
              {
                portfolio: "BTC",
                profile: "regime_filtered",
                losses: 7,
                negative_price_losses: 6,
                execution_flips: 1,
                funding_flips: 0,
                sides: {
                  LONG: {
                    validation: null,
                    test: { trades: 4, net_usd: 18.95 },
                  },
                  SHORT: {
                    validation: { trades: 5, net_usd: -61.0 },
                    test: { trades: 5, net_usd: -274.52 },
                  },
                },
                trades: [
                  {
                    opened_utc: "2026-12-24 10:00",
                    symbol: "BTC",
                    side: "LONG",
                    regime_1h: "trending",
                    bias_4h: "bullish",
                    hours: 10,
                    exit: "STOP_LOSS",
                    price_usd: 11.23,
                    net_usd: -0.65,
                    loss_stage: "execution_flip",
                  },
                  {
                    opened_utc: "2026-12-21 10:00",
                    symbol: "BTC",
                    side: "SHORT",
                    regime_1h: "trending",
                    bias_4h: "bearish",
                    hours: 35,
                    exit: "STOP_LOSS",
                    price_usd: -192.85,
                    net_usd: -201.74,
                    loss_stage: "price_loss",
                  },
                ],
              },
            ],
          },
        },
        {
          window_id: "prior_90d",
          label: "Window B · 90 Hari Sebelumnya (Unseen)",
          schema_version: "m10_baseline_v2",
          dataset_id: "m10ds-cb6a44205ebe",
          dataset_hash: "cb6a44205ebe30663a20c384b44935f3368011db5e544f0fedfa79583b398e8c",
          dataset_complete: true,
          symbols: ["BTC", "ETH", "SOL"],
          train_ratio: 0.6,
          paper_only: true,
          no_auto_promotion: true,
          worker_activation_allowed: false,
          budget_approved_usd: 0.0,
          evaluation: {
            validation: { bars: 432, start_ms: 1787936400000, end_ms: 1789488000000, ratio: 0.2 },
            test: { bars: 432, start_ms: 1789491600000, end_ms: 1791043200000, ratio: 0.2 },
            initial_balance_usd: 10000,
            requested_leverage: 3.0,
            taker_fee_bps: 5,
            slippage_bps: 5,
            stress_multiplier: 2,
            reset_portfolio: true,
            close_open_at_end: true,
          },
          best_oos_profile: "structural_trend_v2",
          best_oos_return_pct: 2.6507,
          profiles: [
            {
              profile: "structural_trend_v2",
              validation_return_pct: -2.4799,
              validation_trades: 2,
              oos_return_pct: 2.6507,
              oos_trades: 2,
              stress_return_pct: 2.4266,
              stress_trades: 2,
              oos_buy_and_hold_pct: 13.1973,
              oos_max_drawdown_pct: 1.6612,
              oos_win_rate_pct: 50,
              oos_profit_factor: 3.3093,
              oos_expectancy_usd: 132.5362,
              oos_fees_usd: 11.291,
              oos_funding_usd: -8.5471,
            },
          ],
          hypotheses: null,
          diagnostics: null,
        },
      ],
    },
  };
}

async function mockResearchApi(page: Page, payload: unknown) {
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/research/reports")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(payload),
      });
    }
    if (url.pathname.endsWith("/auth/me")) {
      return route.fulfill({
        status: 401,
        contentType: "application/json",
        body: JSON.stringify({ detail: "Not authenticated" }),
      });
    }
    if (url.pathname.endsWith("/backtests")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ jobs: [] }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "ok" }),
    });
  });
}

test("M10 audit panel renders baseline, hypotheses, diagnostics, and switches windows", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await mockResearchApi(page, makeM10Fixture());

  await page.goto("/research");
  const panel = page.getByTestId("m10-audit-panel");
  await expect(panel).toBeVisible({ timeout: 20000 });
  await expect(panel.getByText("PAPER ONLY")).toBeVisible();
  await expect(panel.getByText("NO AUTO PROMOTION")).toBeVisible();
  await expect(panel.getByTestId("m10-active-dataset-id")).toHaveText("m10ds-db5d1102dc11");
  await expect(panel.getByText("SAMPEL < 20")).toBeVisible();
  await expect(panel.getByText("BIAYA 2×")).toBeVisible();
  await expect(panel.getByText("2026-12-13 17:00 → 2026-12-31 17:00 UTC (432 jam)")).toBeVisible();

  // Switch to Window B
  await panel.getByRole("button", { name: /Window B/ }).click();
  await expect(panel.getByTestId("m10-active-dataset-id")).toHaveText("m10ds-cb6a44205ebe");
  await expect(panel.getByText("+2.65%")).toBeVisible();

  // Switch back to Window A and inspect tabs
  await panel.getByRole("button", { name: /Window A/ }).click();
  await panel.getByRole("tab", { name: /Lab Hipotesis 4H/ }).click();
  await expect(panel.getByText("funding_carry_trend_4h")).toBeVisible();
  await expect(panel.getByText("0/3 LULUS GERBANG M10")).toBeVisible();
  await expect(panel.getByText("sufficient_sample").first()).toBeVisible();

  await panel.getByRole("tab", { name: /Diagnosis Transaksi/ }).click();
  await expect(panel.getByText("BTC · regime_filtered")).toBeVisible();
  await expect(panel.getByText("Harga: 6")).toBeVisible();
  await expect(panel.getByText("Eksekusi: 1")).toBeVisible();
  await expect(panel.getByRole("cell", { name: "LONG", exact: true })).toBeVisible();
  await expect(panel.getByRole("cell", { name: "SHORT", exact: true })).toBeVisible();
  await expect(panel.getByText("2026-12-24 10:00")).toBeVisible();
});

test("M10 audit panel has no horizontal overflow on 360px mobile", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  await mockResearchApi(page, makeM10Fixture());

  await page.goto("/research");
  await expect(page.getByTestId("m10-audit-panel")).toBeVisible({ timeout: 20000 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1);
  expect(overflow).toBe(true);
});

test("M10 audit panel renders graceful empty state when m10_suite is null", async ({ page }) => {
  const fixture = makeM10Fixture();
  await mockResearchApi(page, { ...fixture, m10_suite: null });

  await page.goto("/research");
  const panel = page.getByTestId("m10-audit-panel");
  await expect(panel).toBeVisible({ timeout: 20000 });
  await expect(
    panel.getByText(/Arsip laporan M10 v2, hipotesis 4H, dan diagnosis M10.5 belum tersedia/),
  ).toBeVisible();
});
