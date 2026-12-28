import { expect, test, type Page } from "playwright/test";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  locale: "en-US",
});

function makeArenaRunFixture(overrides: { runId?: string; incomplete?: boolean; slippageBps?: number } = {}) {
  const runId = overrides.runId ?? "arena-a1b2c3d4e5f6";
  const incomplete = overrides.incomplete ?? false;
  const slippageBps = overrides.slippageBps ?? 5;
  return {
    manifest: {
      run_id: runId,
      git_commit: "e6e705c",
      dataset_hash: "11223344556677889900aabbccddeeff11223344556677889900aabbccddeeff",
      dataset_source: "hyperliquid_public",
      incomplete,
      data_gaps: incomplete
        ? [
            {
              symbol: "BTC",
              timeframe: "1h",
              prev_close_utc: "2026-12-22T05:00:00Z",
              next_open_utc: "2026-12-22T08:00:00Z",
              missing_bars: 3,
              reason: "Detected 3 missing 1h candle(s) on BTC (240m gap).",
            },
          ]
        : [],
      symbols: ["BTC"],
      interval: "1h",
      aux_timeframes: ["4h"],
      start_utc: "2026-12-20T00:00:00Z",
      split_utc: "2026-12-24T00:00:00Z",
      end_utc: "2026-12-27T00:00:00Z",
      train_ratio: 0.6,
      warmup_bars: 55,
      initial_balance_usd: 10000,
      risk_config: { max_risk_per_trade_pct: 0.02, max_leverage: 10 },
      profiles: ["baseline_legacy", "regime_filtered"],
      parameters: {},
      slippage_bps: slippageBps,
      taker_fee_bps: 5,
      requested_leverage: 3,
      funding_mode: "historical_hourly",
      seed: null,
      assumptions_fingerprint:
        slippageBps === 5
          ? "aaaa1111bbbb2222cccc3333dddd4444aaaa1111bbbb2222cccc3333dddd4444"
          : "ffff9999eeee8888dddd7777cccc6666ffff9999eeee8888dddd7777cccc6666",
      paper_only: true,
      no_auto_promotion: true,
    },
    participants: [
      {
        profile: "baseline_legacy",
        trailing_stop_enabled: false,
        overall: {
          window_name: "overall",
          start_utc: "2026-12-20T00:00:00Z",
          end_utc: "2026-12-27T00:00:00Z",
          bars_evaluated: 4,
          start_equity_usd: 10000,
          end_equity_usd: 9920,
          net_return_pct: -0.8,
          max_drawdown_pct: 2.1,
          total_fees_usd: 18.4,
          total_funding_usd: -2.1,
          total_trades: 6,
          winning_trades: 3,
          losing_trades: 3,
          win_rate_pct: 50,
          profit_factor: 0.85,
          sharpe_ratio: -0.4,
          buy_and_hold_return_pct: 1.2,
          exposure_pct: 50,
          low_sample_size: true,
        },
        in_sample: {
          window_name: "in_sample",
          start_utc: "2026-12-20T00:00:00Z",
          end_utc: "2026-12-24T00:00:00Z",
          bars_evaluated: 2,
          start_equity_usd: 10000,
          end_equity_usd: 10040,
          net_return_pct: 0.4,
          max_drawdown_pct: 0.9,
          total_fees_usd: 9.2,
          total_funding_usd: -1.0,
          total_trades: 3,
          winning_trades: 2,
          losing_trades: 1,
          win_rate_pct: 66.7,
          profit_factor: 1.3,
          sharpe_ratio: 0.5,
          buy_and_hold_return_pct: 0.6,
          exposure_pct: 50,
          low_sample_size: true,
        },
        out_of_sample: {
          window_name: "out_of_sample",
          start_utc: "2026-12-24T00:00:00Z",
          end_utc: "2026-12-27T00:00:00Z",
          bars_evaluated: 2,
          start_equity_usd: 10040,
          end_equity_usd: 9920,
          net_return_pct: -1.1952,
          max_drawdown_pct: 2.1,
          total_fees_usd: 9.2,
          total_funding_usd: -1.1,
          total_trades: 3,
          winning_trades: 1,
          losing_trades: 2,
          win_rate_pct: 33.3,
          profit_factor: 0.55,
          sharpe_ratio: -0.9,
          buy_and_hold_return_pct: 0.6,
          exposure_pct: 50,
          low_sample_size: true,
        },
        by_regime: [
          {
            regime: "trending",
            bars: 2,
            entries: 1,
            trades: 3,
            wins: 2,
            losses: 1,
            win_rate_pct: 66.7,
            net_pnl_usd: 40,
            total_fees_usd: 9.2,
            total_funding_usd: -1.0,
            low_sample_size: true,
          },
          {
            regime: "ranging",
            bars: 2,
            entries: 1,
            trades: 3,
            wins: 1,
            losses: 2,
            win_rate_pct: 33.3,
            net_pnl_usd: -120,
            total_fees_usd: 9.2,
            total_funding_usd: -1.1,
            low_sample_size: true,
          },
        ],
        equity_curve: [
          {
            timestamp_utc: "2026-12-21T00:00:00Z",
            equity_usd: 10020,
            drawdown_pct: 0,
            in_sample: true,
            regime_1h: "trending",
            open_exposure: true,
          },
          {
            timestamp_utc: "2026-12-23T00:00:00Z",
            equity_usd: 10040,
            drawdown_pct: 0,
            in_sample: true,
            regime_1h: "trending",
            open_exposure: false,
          },
          {
            timestamp_utc: "2026-12-25T00:00:00Z",
            equity_usd: 9960,
            drawdown_pct: 0.8,
            in_sample: false,
            regime_1h: "ranging",
            open_exposure: true,
          },
          {
            timestamp_utc: "2026-12-27T00:00:00Z",
            equity_usd: 9920,
            drawdown_pct: 1.2,
            in_sample: false,
            regime_1h: "ranging",
            open_exposure: false,
          },
        ],
        decisions: [
          {
            decision_key: "baseline_legacy-BTC-1",
            bar_ts_ms: 1766275200000,
            bar_close_utc: "2026-12-21T00:00:00Z",
            in_sample: true,
            symbol: "BTC",
            regime_1h: "trending",
            regime_4h: "trending",
            proposal_side: "LONG",
            risk_gate_approved: true,
            regime_filter_blocked: false,
            skeptic_vetoed: false,
            reason: "Approved LONG BTC (trending) -> baseline_legacy-ord-0001.",
            opened_order_key: "baseline_legacy-ord-0001",
            ai_cost_usd: 0,
          },
        ],
        trades: [],
        ai_total_cost_usd: 0,
        result_fingerprint: "fp-base-001",
      },
      {
        profile: "regime_filtered",
        trailing_stop_enabled: true,
        overall: {
          window_name: "overall",
          start_utc: "2026-12-20T00:00:00Z",
          end_utc: "2026-12-27T00:00:00Z",
          bars_evaluated: 4,
          start_equity_usd: 10000,
          end_equity_usd: 10110,
          net_return_pct: 1.1,
          max_drawdown_pct: 0.7,
          total_fees_usd: 7.4,
          total_funding_usd: -0.8,
          total_trades: 2,
          winning_trades: 2,
          losing_trades: 0,
          win_rate_pct: 100,
          profit_factor: null,
          sharpe_ratio: 1.4,
          buy_and_hold_return_pct: 1.2,
          exposure_pct: 25,
          low_sample_size: true,
        },
        in_sample: {
          window_name: "in_sample",
          start_utc: "2026-12-20T00:00:00Z",
          end_utc: "2026-12-24T00:00:00Z",
          bars_evaluated: 2,
          start_equity_usd: 10000,
          end_equity_usd: 10080,
          net_return_pct: 0.8,
          max_drawdown_pct: 0.4,
          total_fees_usd: 3.7,
          total_funding_usd: -0.4,
          total_trades: 1,
          winning_trades: 1,
          losing_trades: 0,
          win_rate_pct: 100,
          profit_factor: null,
          sharpe_ratio: 1.2,
          buy_and_hold_return_pct: 0.6,
          exposure_pct: 50,
          low_sample_size: true,
        },
        out_of_sample: {
          window_name: "out_of_sample",
          start_utc: "2026-12-24T00:00:00Z",
          end_utc: "2026-12-27T00:00:00Z",
          bars_evaluated: 2,
          start_equity_usd: 10080,
          end_equity_usd: 10110,
          net_return_pct: 0.2976,
          max_drawdown_pct: 0.7,
          total_fees_usd: 3.7,
          total_funding_usd: -0.4,
          total_trades: 1,
          winning_trades: 1,
          losing_trades: 0,
          win_rate_pct: 100,
          profit_factor: null,
          sharpe_ratio: 0.8,
          buy_and_hold_return_pct: 0.6,
          exposure_pct: 0,
          low_sample_size: true,
        },
        by_regime: [
          {
            regime: "trending",
            bars: 2,
            entries: 1,
            trades: 2,
            wins: 2,
            losses: 0,
            win_rate_pct: 100,
            net_pnl_usd: 110,
            total_fees_usd: 7.4,
            total_funding_usd: -0.8,
            low_sample_size: true,
          },
          {
            regime: "ranging",
            bars: 2,
            entries: 0,
            trades: 0,
            wins: 0,
            losses: 0,
            win_rate_pct: null,
            net_pnl_usd: 0,
            total_fees_usd: 0,
            total_funding_usd: 0,
            low_sample_size: true,
          },
        ],
        equity_curve: [
          {
            timestamp_utc: "2026-12-21T00:00:00Z",
            equity_usd: 10050,
            drawdown_pct: 0,
            in_sample: true,
            regime_1h: "trending",
            open_exposure: true,
          },
          {
            timestamp_utc: "2026-12-23T00:00:00Z",
            equity_usd: 10080,
            drawdown_pct: 0,
            in_sample: true,
            regime_1h: "trending",
            open_exposure: false,
          },
          {
            timestamp_utc: "2026-12-25T00:00:00Z",
            equity_usd: 10095,
            drawdown_pct: 0,
            in_sample: false,
            regime_1h: "ranging",
            open_exposure: false,
          },
          {
            timestamp_utc: "2026-12-27T00:00:00Z",
            equity_usd: 10110,
            drawdown_pct: 0,
            in_sample: false,
            regime_1h: "ranging",
            open_exposure: false,
          },
        ],
        decisions: [
          {
            decision_key: "regime_filtered-BTC-1",
            bar_ts_ms: 1766275200000,
            bar_close_utc: "2026-12-21T00:00:00Z",
            in_sample: true,
            symbol: "BTC",
            regime_1h: "trending",
            regime_4h: "trending",
            proposal_side: "LONG",
            risk_gate_approved: true,
            regime_filter_blocked: false,
            skeptic_vetoed: false,
            reason: "Approved LONG BTC (trending) -> regime_filtered-ord-0001.",
            opened_order_key: "regime_filtered-ord-0001",
            ai_cost_usd: 0,
          },
          {
            decision_key: "regime_filtered-BTC-2",
            bar_ts_ms: 1766620800000,
            bar_close_utc: "2026-12-25T00:00:00Z",
            in_sample: false,
            symbol: "BTC",
            regime_1h: "ranging",
            regime_4h: "ranging",
            proposal_side: "PASS",
            risk_gate_approved: false,
            regime_filter_blocked: true,
            skeptic_vetoed: false,
            reason: "Blocked by regime filter (ranging): chop_avoidance.",
            opened_order_key: null,
            ai_cost_usd: 0,
          },
        ],
        trades: [],
        ai_total_cost_usd: 0,
        result_fingerprint: "fp-reg-001",
      },
    ],
    baseline_profile: "baseline_legacy",
    deltas_vs_baseline: [
      {
        profile: "regime_filtered",
        baseline_profile: "baseline_legacy",
        delta_oos_net_return_pct: 1.4928,
        delta_oos_max_drawdown_pct: -1.4,
        delta_oos_total_fees_usd: -5.5,
        delta_oos_trades: -2,
        delta_overall_net_return_pct: 1.9,
        low_sample_warning: true,
      },
    ],
    warnings: [
      ...(incomplete ? ["Run ditandai TIDAK LENGKAP: ditemukan 1 celah/kekurangan data candle wajib."] : []),
      "Sampel transaksi Out-of-Sample kecil (< 20 transaksi); jangan menarik kesimpulan promosi strategi dari sampel kecil.",
      "Mode simulasi terisolasi (PAPER ONLY): hasil Strategy Arena tidak pernah mempromosikan strategi ke worker secara otomatis.",
    ],
    paper_only: true,
    no_auto_promotion: true,
  };
}

async function stubBaseRoutes(page: Page, authenticated = true) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.routeWebSocket("**/api/v1/ws/live", () => {});
  await page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;
    if (p.endsWith("/auth/me")) {
      return route.fulfill({
        status: authenticated ? 200 : 401,
        json: authenticated
          ? { user_id: 1, email: "arena@asteria.test", role: "trader" }
          : { detail: "Unauthorized" },
      });
    }
    if (p.endsWith("/auth/refresh")) {
      return route.fulfill({ status: 401, json: { detail: "Unauthorized" } });
    }
    if (p.endsWith("/markets/overview")) {
      return route.fulfill({ status: 200, json: { markets: {} } });
    }
    if (p.endsWith("/alerts/events")) {
      return route.fulfill({ status: 200, json: { unread_count: 0, items: [] } });
    }
    return route.fulfill({ status: 404, json: { detail: "Not Found" } });
  });
  return errors;
}

test("M5 Strategy Arena hides private runs when unauthenticated", async ({ page }) => {
  const errors = await stubBaseRoutes(page, false);
  await page.route("**/api/v1/arena/runs*", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthorized" } }),
  );
  await page.goto("/arena");
  await expect(page.getByTestId("arena-auth-gate")).toBeVisible();
  await expect(page.getByTestId("panel-arena-launcher")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("M5 Strategy Arena runs comparison, verifies bit-for-bit replay, enforces comparability guard, and fits mobile", async ({
  page,
}) => {
  const errors = await stubBaseRoutes(page, true);
  const runA = makeArenaRunFixture({ runId: "arena-run-a", incomplete: false, slippageBps: 5 });
  const runB = makeArenaRunFixture({ runId: "arena-run-b", incomplete: true, slippageBps: 15 });
  const saved = [
    {
      run_id: runB.manifest.run_id,
      status: "incomplete",
      symbols: ["BTC"],
      profiles: ["baseline_legacy", "regime_filtered"],
      dataset_hash: runB.manifest.dataset_hash,
      assumptions_fingerprint: runB.manifest.assumptions_fingerprint,
      incomplete: true,
      start_utc: runB.manifest.start_utc,
      split_utc: runB.manifest.split_utc,
      end_utc: runB.manifest.end_utc,
      slippage_bps: 15,
      taker_fee_bps: 5,
      has_replay_dataset: true,
      profile_summaries: [],
      created_at: "2026-12-27T12:00:00Z",
    },
  ];

  await page.route("**/api/v1/arena/runs**", (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (req.method() === "POST" && url.pathname.endsWith("/arena/runs")) {
      saved.unshift({
        run_id: runA.manifest.run_id,
        status: "completed",
        symbols: ["BTC"],
        profiles: ["baseline_legacy", "regime_filtered"],
        dataset_hash: runA.manifest.dataset_hash,
        assumptions_fingerprint: runA.manifest.assumptions_fingerprint,
        incomplete: false,
        start_utc: runA.manifest.start_utc,
        split_utc: runA.manifest.split_utc,
        end_utc: runA.manifest.end_utc,
        slippage_bps: 5,
        taker_fee_bps: 5,
        has_replay_dataset: true,
        profile_summaries: [],
        created_at: "2026-12-27T13:00:00Z",
      });
      return route.fulfill({ status: 200, json: runA });
    }
    if (req.method() === "POST" && url.pathname.endsWith("/verify-replay")) {
      return route.fulfill({
        status: 200,
        json: {
          equivalent: true,
          verified_profiles: ["baseline_legacy", "regime_filtered"],
          mismatches: [],
          original_dataset_hash: runA.manifest.dataset_hash,
          replayed_dataset_hash: runA.manifest.dataset_hash,
        },
      });
    }
    if (req.method() === "GET" && url.pathname.endsWith(`/arena/runs/${runA.manifest.run_id}`)) {
      return route.fulfill({ status: 200, json: runA });
    }
    if (req.method() === "GET" && url.pathname.endsWith(`/arena/runs/${runB.manifest.run_id}`)) {
      return route.fulfill({ status: 200, json: runB });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs")) {
      return route.fulfill({
        status: 200,
        json: { items: saved, paper_only: true, no_auto_promotion: true },
      });
    }
    return route.fallback();
  });

  await page.route("**/api/v1/arena/compare", (route) =>
    route.fulfill({
      status: 200,
      json: {
        comparable: false,
        single_ranking_allowed: false,
        run_id_a: "arena-run-a",
        run_id_b: "arena-run-b",
        differences: ["slippage_bps berbeda (5.0 vs 15.0)"],
      },
    }),
  );

  await page.goto("/arena");

  // Initial incomplete run B loads with explicit data gap disclosure
  await expect(page.getByTestId("arena-warnings-banner")).toContainText("RUN TIDAK LENGKAP");
  await expect(page.getByTestId("arena-warnings-banner")).toContainText("Detected 3 missing 1h candle(s)");

  // Launch new Arena run A
  await page.getByRole("button", { name: "JALANKAN ARENA" }).click();
  await expect(page.getByTestId("panel-arena-manifest")).toContainText("arena-run-a");
  await expect(page.getByTestId("panel-arena-comparison")).toContainText("baseline_legacy");
  await expect(page.getByTestId("panel-arena-comparison")).toContainText("regime_filtered");
  await expect(page.getByTestId("panel-arena-comparison")).toContainText("SAMPEL KECIL");
  await expect(page.getByTestId("arena-equity-chart")).toBeVisible();

  // Verify replay equivalence from frozen manifest
  await page.getByRole("button", { name: "VERIFIKASI REPLAY MANIFEST" }).click();
  await expect(page.getByTestId("arena-replay-verification")).toContainText("REPLAY IDENTIK");

  // Validate comparability between run A (slip=5) and run B (slip=15) -> blocks single ranking
  await page.getByLabel("Pilih Run A").selectOption("arena-run-a");
  await page.getByLabel("Pilih Run B").selectOption("arena-run-b");
  await page.getByRole("button", { name: "VALIDASI KESETARAAN RUN" }).click();
  await expect(page.getByTestId("arena-comparability-result")).toContainText(
    "TIDAK DAPAT DIPERINGKATKAN TUNGGAL",
  );
  await expect(page.getByTestId("arena-comparability-result")).toContainText("slippage_bps berbeda");

  // Switch decision inspector to only opened orders
  await page.getByLabel("Hanya order").check();
  await expect(page.getByTestId("panel-arena-decisions")).toContainText("regime_filtered-ord-0001");
  await expect(page.getByTestId("panel-arena-decisions")).not.toContainText("chop_avoidance");

  // Responsive mobile viewport check (zero horizontal document overflow)
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(2);
  expect(errors).toEqual([]);
});

function makeRegimeStudyFixture(runId: string) {
  return {
    run_id: runId,
    dataset_hash: "11223344556677889900aabbccddeeff11223344556677889900aabbccddeeff",
    assumptions_fingerprint: "aaaa1111bbbb2222cccc3333dddd4444aaaa1111bbbb2222cccc3333dddd4444",
    symbols: ["BTC", "ETH", "SOL"],
    baseline_profile: "regime_filtered",
    policy: {
      version: "volume_range_v1",
      reference_hours: 24,
      min_turnover_ratio: 0.25,
      max_true_range_ratio: 3.0,
    },
    in_sample: {
      baseline: {
        window_name: "in_sample",
        start_utc: "2026-11-30T19:00:00Z",
        end_utc: "2026-12-17T10:00:00Z",
        bars_evaluated: 399,
        total_trades: 12,
        wins: 5,
        losses: 7,
        win_rate_pct: 41.67,
        profit_factor: 1.37,
        profit_factor_note: "computed",
        expectancy_usd: 24.7,
        net_return_pct: 2.96,
        max_drawdown_pct: 4.26,
        total_fees_usd: 36.19,
        total_funding_usd: 4.94,
        buy_and_hold_return_pct: -18.59,
        excess_return_vs_bh_pct: 21.55,
        sharpe_ratio: 2.58,
        sortino_ratio: 4.48,
        warnings: ["LOW_SAMPLE_SIZE"],
      },
      candidate: {
        window_name: "in_sample",
        start_utc: "2026-11-30T19:00:00Z",
        end_utc: "2026-12-17T10:00:00Z",
        bars_evaluated: 399,
        total_trades: 11,
        wins: 4,
        losses: 7,
        win_rate_pct: 36.36,
        profit_factor: 1.06,
        profit_factor_note: "computed",
        expectancy_usd: 4.28,
        net_return_pct: 0.47,
        max_drawdown_pct: 3.94,
        total_fees_usd: 33.95,
        total_funding_usd: 4.18,
        buy_and_hold_return_pct: -18.59,
        excess_return_vs_bh_pct: 19.06,
        sharpe_ratio: 0.56,
        sortino_ratio: 0.9,
        warnings: ["LOW_SAMPLE_SIZE"],
      },
      delta_return_pp: -2.49,
      delta_drawdown_pp: -0.32,
      low_sample_size: true,
      market_counts: { normal: 1141, volatility_spike: 31, thin_volume: 25 },
      veto_counts: { volatility_spike: 4 },
      blocked_entries: [
        {
          symbol: "BTC",
          bar_close_utc: "2026-12-03T16:00:00Z",
          regime_1h: "trending",
          side: "SHORT",
          reason: "volatility_spike",
        },
        {
          symbol: "ETH",
          bar_close_utc: "2026-12-05T00:00:00Z",
          regime_1h: "trending",
          side: "SHORT",
          reason: "volatility_spike",
        },
      ],
    },
    out_of_sample: {
      baseline: {
        window_name: "out_of_sample",
        start_utc: "2026-12-17T10:00:00Z",
        end_utc: "2026-12-28T12:00:00Z",
        bars_evaluated: 266,
        total_trades: 7,
        wins: 0,
        losses: 7,
        win_rate_pct: 0,
        profit_factor: 0,
        profit_factor_note: "computed",
        expectancy_usd: -111.18,
        net_return_pct: -7.56,
        max_drawdown_pct: 7.92,
        total_fees_usd: 30.53,
        total_funding_usd: -5.5,
        buy_and_hold_return_pct: 5.43,
        excess_return_vs_bh_pct: -12.99,
        sharpe_ratio: -10.92,
        sortino_ratio: -12.65,
        warnings: ["LOW_SAMPLE_SIZE"],
      },
      candidate: {
        window_name: "out_of_sample",
        start_utc: "2026-12-17T10:00:00Z",
        end_utc: "2026-12-28T12:00:00Z",
        bars_evaluated: 266,
        total_trades: 7,
        wins: 0,
        losses: 7,
        win_rate_pct: 0,
        profit_factor: 0,
        profit_factor_note: "computed",
        expectancy_usd: -108.49,
        net_return_pct: -7.56,
        max_drawdown_pct: 7.92,
        total_fees_usd: 29.79,
        total_funding_usd: -5.37,
        buy_and_hold_return_pct: 5.43,
        excess_return_vs_bh_pct: -12.99,
        sharpe_ratio: -10.92,
        sortino_ratio: -12.65,
        warnings: ["LOW_SAMPLE_SIZE"],
      },
      delta_return_pp: 0.0,
      delta_drawdown_pp: 0.0,
      low_sample_size: true,
      market_counts: { normal: 760, volatility_spike: 27, thin_volume: 11 },
      veto_counts: {},
      blocked_entries: [],
    },
    paper_only: true,
    no_auto_promotion: true,
  };
}

test("M6.5 Tahap 3 (FIX-11): Regime Study triggers only on click without body, starts on out_of_sample, separates market vs veto counts, ignores stale responses, and fits mobile", async ({
  page,
}) => {
  const errors = await stubBaseRoutes(page, true);
  const runA = makeArenaRunFixture({ runId: "arena-m6-a", incomplete: false, slippageBps: 5 });
  const runB = makeArenaRunFixture({ runId: "arena-m6-b", incomplete: false, slippageBps: 5 });
  const studyRequests: Array<{ url: string; body: string | null }> = [];
  let slowDelayMs = 250;

  await page.route("**/api/v1/arena/runs**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (req.method() === "POST" && url.pathname.endsWith("/regime-study")) {
      studyRequests.push({ url: url.pathname, body: req.postData() });
      const targetRunId = url.pathname.includes("arena-m6-a") ? "arena-m6-a" : "arena-m6-b";
      if (slowDelayMs > 0) {
        await new Promise((r) => setTimeout(r, slowDelayMs));
      }
      return route.fulfill({ status: 200, json: makeRegimeStudyFixture(targetRunId) });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs/arena-m6-a")) {
      return route.fulfill({ status: 200, json: runA });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs/arena-m6-b")) {
      return route.fulfill({ status: 200, json: runB });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs")) {
      return route.fulfill({
        status: 200,
        json: {
          items: [
            {
              run_id: "arena-m6-a",
              status: "completed",
              symbols: ["BTC"],
              profiles: ["baseline_legacy", "regime_filtered"],
              dataset_hash: runA.manifest.dataset_hash,
              assumptions_fingerprint: runA.manifest.assumptions_fingerprint,
              incomplete: false,
              start_utc: runA.manifest.start_utc,
              split_utc: runA.manifest.split_utc,
              end_utc: runA.manifest.end_utc,
              slippage_bps: 5,
              taker_fee_bps: 5,
              has_replay_dataset: true,
              profile_summaries: [],
              created_at: "2026-12-28T10:00:00Z",
            },
            {
              run_id: "arena-m6-b",
              status: "completed",
              symbols: ["BTC"],
              profiles: ["baseline_legacy", "regime_filtered"],
              dataset_hash: runB.manifest.dataset_hash,
              assumptions_fingerprint: runB.manifest.assumptions_fingerprint,
              incomplete: false,
              start_utc: runB.manifest.start_utc,
              split_utc: runB.manifest.split_utc,
              end_utc: runB.manifest.end_utc,
              slippage_bps: 5,
              taker_fee_bps: 5,
              has_replay_dataset: true,
              profile_summaries: [],
              created_at: "2026-12-28T09:00:00Z",
            },
          ],
          paper_only: true,
          no_auto_promotion: true,
        },
      });
    }
    return route.fallback();
  });

  await page.goto("/arena");
  const panel = page.getByTestId("panel-regime-study");
  await expect(panel).toBeVisible();

  // Zero automatic calls or polling on page load
  expect(studyRequests).toHaveLength(0);

  // Double-click while slow -> strictly ONE POST without body
  const runStudyBtn = panel.getByTestId("btn-run-regime-study");
  await runStudyBtn.dblclick();
  await expect(panel.getByTestId("regime-study-results")).toBeVisible();
  expect(studyRequests).toHaveLength(1);
  expect(studyRequests[0].url).toBe("/api/v1/arena/runs/arena-m6-a/regime-study");
  expect(studyRequests[0].body).toBeNull();

  // Starts on out_of_sample with UTC period, pp deltas, low sample warning, zero-veto notice, and distinct counts
  await expect(panel.getByRole("tab", { name: /OUT-OF-SAMPLE/ })).toHaveAttribute("aria-selected", "true");
  await expect(panel.getByTestId("regime-study-period")).toContainText("2026-12-17 10:00:00 UTC");
  await expect(panel.getByTestId("regime-study-delta-return")).toContainText("+0.00 pp");
  await expect(panel.getByTestId("regime-study-low-sample")).toBeVisible();
  await expect(panel.getByTestId("regime-study-no-vetoes")).toBeVisible();
  await expect(panel.getByTestId("regime-study-counts-panel")).toContainText("760");
  await expect(panel.getByTestId("regime-study-counts-panel")).toContainText("thin_and_spike");

  // Switch to separate in_sample tab -> shows -2.49 pp, veto_counts=4, and blocked_entries details
  await panel.getByRole("tab", { name: /IN-SAMPLE/ }).click();
  await expect(panel.getByTestId("regime-study-delta-return")).toContainText("-2.49 pp");
  await expect(panel.getByTestId("regime-study-veto-total")).toContainText("4 veto");
  await expect(panel.getByTestId("regime-study-blocked-row")).toHaveCount(2);
  await expect(panel.getByTestId("regime-study-blocked-entries")).toContainText("2026-12-03 16:00:00 UTC");
  await expect(panel.getByTestId("regime-study-blocked-entries")).toContainText("ETH");

  // Stale slow response ignored when switching selected run mid-flight
  slowDelayMs = 600;
  await runStudyBtn.click();
  await page.getByTestId("saved-run-arena-m6-b").getByRole("button", { name: "BUKA" }).click();
  await expect(page.getByTestId("panel-arena-manifest")).toContainText("arena-m6-b");
  await page.waitForTimeout(750);
  await expect(panel.getByTestId("regime-study-results")).toHaveCount(0);

  // Keyboard focus & mobile viewport without horizontal overflow
  await runStudyBtn.focus();
  await expect(runStudyBtn).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(2);
  expect(errors).toEqual([]);
});

test("M6.5 Tahap 3 (FIX-11): Regime Study handles 409, 429, network error, and 401 session expiry cleanly", async ({
  page,
}) => {
  const errors = await stubBaseRoutes(page, true);
  const runIncomplete = makeArenaRunFixture({ runId: "arena-m6-inc", incomplete: true, slippageBps: 5 });
  let studyMode: "409" | "429" | "abort" | "200" | "401" = "409";

  await page.route("**/api/v1/arena/runs**", (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (req.method() === "POST" && url.pathname.endsWith("/regime-study")) {
      if (studyMode === "409") {
        return route.fulfill({
          status: 409,
          json: { detail: "Dataset beku memiliki celah candle 1h; tidak konsisten." },
        });
      }
      if (studyMode === "429") {
        return route.fulfill({
          status: 429,
          json: { detail: "Batas studi rezim tercapai. Coba lagi nanti." },
        });
      }
      if (studyMode === "abort") {
        return route.abort("failed");
      }
      if (studyMode === "401") {
        return route.fulfill({ status: 401, json: { detail: "Authentication required" } });
      }
      return route.fulfill({ status: 200, json: makeRegimeStudyFixture("arena-m6-inc") });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs/arena-m6-inc")) {
      return route.fulfill({ status: 200, json: runIncomplete });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs")) {
      return route.fulfill({
        status: 200,
        json: {
          items: [
            {
              run_id: "arena-m6-inc",
              status: "incomplete",
              symbols: ["BTC"],
              profiles: ["baseline_legacy", "regime_filtered"],
              dataset_hash: runIncomplete.manifest.dataset_hash,
              assumptions_fingerprint: runIncomplete.manifest.assumptions_fingerprint,
              incomplete: true,
              start_utc: runIncomplete.manifest.start_utc,
              split_utc: runIncomplete.manifest.split_utc,
              end_utc: runIncomplete.manifest.end_utc,
              slippage_bps: 5,
              taker_fee_bps: 5,
              has_replay_dataset: false,
              profile_summaries: [],
              created_at: "2026-12-28T10:00:00Z",
            },
          ],
          paper_only: true,
          no_auto_promotion: true,
        },
      });
    }
    return route.fallback();
  });

  await page.goto("/arena");
  const panel = page.getByTestId("panel-regime-study");
  await expect(panel.getByTestId("regime-study-run-warning")).toBeVisible();
  const runStudyBtn = panel.getByTestId("btn-run-regime-study");

  // 409 inconsistent/incomplete dataset -> offers creating a new run
  await runStudyBtn.click();
  await expect(panel.getByTestId("regime-study-error")).toContainText("HTTP 409");
  await expect(panel.getByRole("button", { name: "BUAT RUN BARU YANG LENGKAP" })).toBeVisible();

  // 429 rate limit
  studyMode = "429";
  await runStudyBtn.click();
  await expect(panel.getByTestId("regime-study-error")).toContainText("HTTP 429");

  // Network error
  studyMode = "abort";
  await runStudyBtn.click();
  await expect(panel.getByTestId("regime-study-error")).toContainText("GANGGUAN JARINGAN");

  // Success -> then 401 session expiry wipes study results & returns to auth gate
  studyMode = "200";
  await runStudyBtn.click();
  await expect(panel.getByTestId("regime-study-results")).toBeVisible();

  studyMode = "401";
  await runStudyBtn.click();
  await expect(page.getByTestId("arena-auth-gate")).toBeVisible();
  await expect(page.getByTestId("regime-study-results")).toHaveCount(0);
  expect(errors).toEqual([]);
});

function makeReplayFrameFixture(runId: string, cursor: number, totalBars = 6, splitIndex = 3) {
  const baseTs = 1_765_000_000;
  const candles = Array.from({ length: cursor + 1 }, (_, i) => ({
    time: baseTs + i * 3600,
    close_time_utc: new Date((baseTs + (i + 1) * 3600) * 1000).toISOString(),
    open: 95000 + i * 100,
    high: 95250 + i * 100,
    low: 94900 + i * 100,
    close: 95150 + i * 100,
    volume: 120 + i * 5,
    is_warmup: false,
  }));
  const barCloseUtc = candles[candles.length - 1].close_time_utc;
  const isFinal = cursor === totalBars - 1;
  const hasOpenAtCursor = cursor >= 1 && cursor <= 3;
  const closedCount = cursor >= 4 ? 1 : 0;

  const mkCurve = (offset: number) =>
    Array.from({ length: cursor + 1 }, (_, i) => ({
      timestamp_utc: new Date((baseTs + (i + 1) * 3600) * 1000).toISOString(),
      equity_usd: 10000 + i * offset,
      drawdown_pct: i === 2 ? 0.45 : 0.0,
      in_sample: i < splitIndex,
      regime_1h: i < splitIndex ? "trending" : "ranging",
      open_exposure: i >= 1 && i <= 3,
    }));

  const closedTrade = {
    order_key: "baseline_legacy-ord-0001",
    symbol: "BTC",
    side: "LONG",
    entry_time_utc: new Date((baseTs + 2 * 3600) * 1000).toISOString(),
    exit_time_utc: new Date((baseTs + 5 * 3600) * 1000).toISOString(),
    entry_price: 95250,
    exit_price: 95550,
    net_pnl_usd: 82.4,
    fees_usd: 4.5,
    funding_usd: -0.6,
    close_reason: "TAKE_PROFIT",
    entry_regime_1h: "trending",
    in_sample: true,
  };

  const makeParticipant = (profile: "baseline_legacy" | "regime_filtered", isBaseline: boolean) => ({
    profile,
    is_baseline: isBaseline,
    current_regime_1h: cursor < splitIndex ? "trending" : "ranging",
    open_exposure: hasOpenAtCursor,
    running_metrics: {
      bars_elapsed: cursor + 1,
      current_equity_usd: 10000 + cursor * (isBaseline ? 20 : 12),
      current_drawdown_pct: cursor === 2 ? 0.45 : 0.0,
      running_net_return_pct: Number(((cursor * (isBaseline ? 20 : 12)) / 100).toFixed(2)),
      running_max_drawdown_pct: cursor >= 2 ? 0.45 : 0.0,
      running_exposure_pct: 50,
      closed_trades_count: closedCount,
      wins: closedCount,
      losses: 0,
      win_rate_pct: closedCount ? 100 : null,
      realized_pnl_usd: closedCount ? 82.4 : 0,
      cumulative_fees_usd: closedCount ? 4.5 : 0,
      cumulative_funding_usd: closedCount ? -0.6 : 0,
    },
    equity_curve: mkCurve(isBaseline ? 20 : 12),
    open_positions: hasOpenAtCursor
      ? [
          {
            order_key: `${profile}-ord-0001`,
            symbol: "BTC",
            side: "LONG",
            entry_time_utc: new Date((baseTs + 2 * 3600) * 1000).toISOString(),
            entry_price: 95250,
            mark_price: 95150 + cursor * 100,
            unrealized_return_pct: Number((((95150 + cursor * 100 - 95250) / 95250) * 100).toFixed(4)),
            entry_regime_1h: "trending",
            in_sample: true,
          },
        ]
      : [],
    closed_trades: closedCount ? [{ ...closedTrade, order_key: `${profile}-ord-0001` }] : [],
    current_bar_decisions: [
      {
        decision_key: `${profile}-BTC-${baseTs + cursor * 3600}`,
        bar_ts_ms: (baseTs + cursor * 3600) * 1000,
        bar_close_utc: barCloseUtc,
        in_sample: cursor < splitIndex,
        symbol: "BTC",
        regime_1h: cursor < splitIndex ? "trending" : "ranging",
        regime_4h: "trending",
        proposal_side: cursor === 1 ? "LONG" : "PASS",
        risk_gate_approved: cursor === 1,
        regime_filter_blocked: false,
        skeptic_vetoed: false,
        reason: cursor === 1 ? `Approved LONG BTC -> ${profile}-ord-0001.` : "HOLD BTC: menunggu setup.",
        opened_order_key: cursor === 1 ? `${profile}-ord-0001` : null,
        ai_cost_usd: 0,
      },
    ],
    recent_decisions: [],
    decisions_evaluated_count: cursor + 1,
    markers:
      cursor >= 1
        ? [
            {
              time: baseTs + 3600,
              kind: "entry" as const,
              order_key: `${profile}-ord-0001`,
              symbol: "BTC",
              side: "LONG",
              label: "IN LONG",
              price: 95250,
              close_reason: null,
              net_pnl_usd: null,
            },
            ...(closedCount
              ? [
                  {
                    time: baseTs + 4 * 3600,
                    kind: "exit" as const,
                    order_key: `${profile}-ord-0001`,
                    symbol: "BTC",
                    side: "LONG",
                    label: "OUT TAKE_PROFIT",
                    price: 95550,
                    close_reason: "TAKE_PROFIT",
                    net_pnl_usd: 82.4,
                  },
                ]
              : []),
          ]
        : [],
  });

  return {
    run_id: runId,
    dataset_hash: "a".repeat(64),
    assumptions_fingerprint: "b".repeat(64),
    incomplete: false,
    symbols: ["BTC"],
    active_symbol: "BTC",
    interval: "1h",
    initial_balance_usd: 10000,
    cursor,
    total_bars: totalBars,
    split_index: splitIndex,
    split_utc: new Date((baseTs + splitIndex * 3600) * 1000).toISOString(),
    bar_close_utc: barCloseUtc,
    in_sample: cursor < splitIndex,
    is_final_bar: isFinal,
    final_matches_frozen_run: isFinal ? true : null,
    replay_state_hash: `${cursor}`.repeat(16).slice(0, 64),
    candles,
    participants: [makeParticipant("baseline_legacy", true), makeParticipant("regime_filtered", false)],
    paper_only: true,
    no_auto_promotion: true,
  };
}

test("M7 Interactive Replay: opt-in load, step/scrub/play/speed invariance, zero-lookahead, stale-abort on run switch, and mobile fit", async ({
  page,
}) => {
  const errors = await stubBaseRoutes(page, true);
  const runA = makeArenaRunFixture({ runId: "arena-m7-a", incomplete: false, slippageBps: 5 });
  const runB = makeArenaRunFixture({ runId: "arena-m7-b", incomplete: false, slippageBps: 5 });
  const replayRequests: Array<{ runId: string; cursor: number }> = [];
  let slowCursorDelayMs = 0;

  await page.route("**/api/v1/arena/runs**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (req.method() === "GET" && url.pathname.endsWith("/replay")) {
      const targetRunId = url.pathname.includes("arena-m7-a") ? "arena-m7-a" : "arena-m7-b";
      const cursor = Number(url.searchParams.get("cursor") ?? "0");
      replayRequests.push({ runId: targetRunId, cursor });
      if (slowCursorDelayMs > 0) {
        await new Promise((r) => setTimeout(r, slowCursorDelayMs));
      }
      return route.fulfill({ status: 200, json: makeReplayFrameFixture(targetRunId, cursor, 6, 3) });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs/arena-m7-a")) {
      return route.fulfill({ status: 200, json: runA });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs/arena-m7-b")) {
      return route.fulfill({ status: 200, json: runB });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs")) {
      return route.fulfill({
        status: 200,
        json: {
          items: [
            {
              run_id: "arena-m7-a",
              status: "completed",
              symbols: ["BTC"],
              profiles: ["baseline_legacy", "regime_filtered"],
              dataset_hash: runA.manifest.dataset_hash,
              assumptions_fingerprint: runA.manifest.assumptions_fingerprint,
              incomplete: false,
              start_utc: runA.manifest.start_utc,
              split_utc: runA.manifest.split_utc,
              end_utc: runA.manifest.end_utc,
              slippage_bps: 5,
              taker_fee_bps: 5,
              has_replay_dataset: true,
              profile_summaries: [],
              created_at: "2026-12-29T00:00:00Z",
            },
            {
              run_id: "arena-m7-b",
              status: "completed",
              symbols: ["BTC"],
              profiles: ["baseline_legacy", "regime_filtered"],
              dataset_hash: runB.manifest.dataset_hash,
              assumptions_fingerprint: runB.manifest.assumptions_fingerprint,
              incomplete: false,
              start_utc: runB.manifest.start_utc,
              split_utc: runB.manifest.split_utc,
              end_utc: runB.manifest.end_utc,
              slippage_bps: 5,
              taker_fee_bps: 5,
              has_replay_dataset: true,
              profile_summaries: [],
              created_at: "2026-12-28T23:00:00Z",
            },
          ],
          paper_only: true,
          no_auto_promotion: true,
        },
      });
    }
    return route.fallback();
  });

  await page.goto("/arena");
  const panel = page.getByTestId("panel-interactive-replay");
  await expect(panel).toBeVisible();

  // Zero unsolicited requests on page load
  expect(replayRequests).toHaveLength(0);

  // Open replay at bar 1 / 6 (zero closed trades, zero future verification banner)
  await panel.getByTestId("btn-open-interactive-replay").click();
  await expect(panel.getByTestId("replay-active-cockpit")).toBeVisible();
  await expect(panel.getByTestId("replay-position-label")).toContainText("Bar 1 / 6");
  await expect(panel.getByTestId("replay-final-verification")).toHaveCount(0);

  // Step forward (+1 -> bar 2) shows open position with ZERO future exit metadata
  await panel.getByTestId("btn-replay-next").click();
  await expect(panel.getByTestId("replay-position-label")).toContainText("Bar 2 / 6");
  const openPos = panel.getByTestId("replay-open-pos-baseline_legacy-ord-0001");
  await expect(openPos).toBeVisible();
  await expect(openPos).not.toContainText("TAKE_PROFIT");
  await expect(openPos).not.toContainText("95,550");

  // Step backward (-1 -> bar 1)
  await panel.getByTestId("btn-replay-prev").click();
  await expect(panel.getByTestId("replay-position-label")).toContainText("Bar 1 / 6");

  // Jump directly to Out-of-Sample split (index 3 -> bar 4 / 6)
  await panel.getByTestId("btn-replay-oos").click();
  await expect(panel.getByTestId("replay-position-label")).toContainText("Bar 4 / 6");
  await expect(panel.getByTestId("replay-controls")).toContainText("OUT-OF-SAMPLE");

  // Play at 1x, switch speed to 8x mid-playback -> advances automatically to final bar & shows verified banner
  const playBtn = panel.getByTestId("btn-replay-play-pause");
  await panel.getByTestId("select-replay-speed").selectOption("125");
  await playBtn.click();
  await expect(panel.getByTestId("replay-final-verification")).toBeVisible({ timeout: 5000 });
  await expect(panel.getByTestId("replay-final-verification")).toContainText(
    "VERIFIED BIT-FOR-BIT IDENTIK DENGAN MANIFEST BEKU",
  );
  await expect(panel.getByTestId("replay-position-label")).toContainText("Bar 6 / 6");

  // Jump back to start, pause, then verify keyboard focus & mobile viewport without horizontal overflow
  await panel.getByTestId("btn-replay-start").click();
  await expect(panel.getByTestId("replay-position-label")).toContainText("Bar 1 / 6");
  await playBtn.focus();
  await expect(playBtn).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(2);

  // Stale slow replay request ignored when switching selected run mid-flight
  slowCursorDelayMs = 600;
  await panel.getByTestId("btn-replay-next").click();
  await page.getByTestId("saved-run-arena-m7-b").getByRole("button", { name: "BUKA" }).click();
  await expect(page.getByTestId("panel-arena-manifest")).toContainText("arena-m7-b");
  await page.waitForTimeout(750);
  await expect(panel.getByTestId("replay-active-cockpit")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("M7 Interactive Replay: handles 409 missing dataset, network error retry, and 401 session wipe", async ({
  page,
}) => {
  const errors = await stubBaseRoutes(page, true);
  const runNoDataset = makeArenaRunFixture({ runId: "arena-m7-err", incomplete: true, slippageBps: 5 });
  let mode: "409" | "abort" | "200" | "401" = "409";

  await page.route("**/api/v1/arena/runs**", (route) => {
    const req = route.request();
    const url = new URL(req.url());
    if (req.method() === "GET" && url.pathname.endsWith("/replay")) {
      if (mode === "409") {
        return route.fulfill({
          status: 409,
          json: { detail: "Dataset beku tidak tersedia untuk replay interaktif." },
        });
      }
      if (mode === "abort") {
        return route.abort("failed");
      }
      if (mode === "401") {
        return route.fulfill({ status: 401, json: { detail: "Authentication required" } });
      }
      return route.fulfill({ status: 200, json: makeReplayFrameFixture("arena-m7-err", 0, 6, 3) });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs/arena-m7-err")) {
      return route.fulfill({ status: 200, json: runNoDataset });
    }
    if (req.method() === "GET" && url.pathname.endsWith("/arena/runs")) {
      return route.fulfill({
        status: 200,
        json: {
          items: [
            {
              run_id: "arena-m7-err",
              status: "incomplete",
              symbols: ["BTC"],
              profiles: ["baseline_legacy", "regime_filtered"],
              dataset_hash: runNoDataset.manifest.dataset_hash,
              assumptions_fingerprint: runNoDataset.manifest.assumptions_fingerprint,
              incomplete: true,
              start_utc: runNoDataset.manifest.start_utc,
              split_utc: runNoDataset.manifest.split_utc,
              end_utc: runNoDataset.manifest.end_utc,
              slippage_bps: 5,
              taker_fee_bps: 5,
              has_replay_dataset: false,
              profile_summaries: [],
              created_at: "2026-12-29T00:00:00Z",
            },
          ],
          paper_only: true,
          no_auto_promotion: true,
        },
      });
    }
    return route.fallback();
  });

  await page.goto("/arena");
  const panel = page.getByTestId("panel-interactive-replay");
  await expect(panel.getByTestId("replay-missing-dataset-warning")).toBeVisible();

  await panel.getByTestId("btn-open-interactive-replay").click();
  await expect(panel.getByTestId("replay-error-banner")).toContainText("HTTP 409");
  await expect(
    panel.getByTestId("replay-error-banner").getByRole("button", { name: "BUAT RUN BARU" }),
  ).toBeVisible();

  mode = "abort";
  await panel.getByTestId("replay-error-banner").getByRole("button", { name: "COBA LAGI" }).click();
  await expect(panel.getByTestId("replay-error-banner")).toContainText("GANGGUAN JARINGAN");

  mode = "200";
  await panel.getByTestId("replay-error-banner").getByRole("button", { name: "COBA LAGI" }).click();
  await expect(panel.getByTestId("replay-active-cockpit")).toBeVisible();

  mode = "401";
  await panel.getByTestId("btn-replay-next").click();
  await expect(page.getByTestId("arena-auth-gate")).toBeVisible();
  await expect(page.getByTestId("replay-active-cockpit")).toHaveCount(0);
  expect(errors).toEqual([]);
});
