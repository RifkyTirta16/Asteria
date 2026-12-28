import { expect, test, type Page, type Route } from "playwright/test";
import { mergeCandles, updateLastCandle } from "../lib/candle-history";
import { fmtCompactUsd, fmtPrice, fmtUsd } from "../lib/formatters";

test.use({
  baseURL: process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317",
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  locale: "en-US",
});

test("currency helpers preserve precision, signs and missing values", () => {
  expect(fmtCompactUsd(-2_500_000)).toBe("-$2.50M");
  expect(fmtCompactUsd(1200)).toBe("$1.2K");
  expect(fmtPrice(0.00001)).toBe("$0.00001");
  expect(fmtUsd(0)).toBe("$0.00");
  for (const value of [NaN, Infinity, null, undefined]) {
    expect([fmtUsd(value), fmtPrice(value), fmtCompactUsd(value)]).toEqual(["—", "—", "—"]);
  }
});

test("terminal updates a live candle and invalidates paper tickets on input changes", async ({ page }) => {
  // Fixtures stay in this browser context. No request can place or confirm an order.
  const errors: string[] = [];
  const actions: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));
  const time = 1_750_000_000;
  await page.routeWebSocket("**/api/v1/ws/live", () => {});
  await page.routeWebSocket("wss://api.hyperliquid.xyz/ws", (ws) => {
    ws.onMessage((raw) => {
      const { method, subscription } = JSON.parse(raw.toString());
      if (method !== "subscribe" || subscription.type !== "candle") return;
      ws.send(
        JSON.stringify({
          channel: "candle",
          data: {
            s: subscription.coin,
            i: subscription.interval,
            t: time * 1000,
            o: "100",
            h: "127",
            l: "96",
            c: "125",
            v: "900",
            n: 5,
          },
        }),
      );
    });
  });
  await page.route("**/api/v1/**", (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.method() !== "GET") actions.push(path);
    if (path.endsWith("/auth/me")) return route.fulfill({ json: { email: "paper@example.com" } });
    if (path.endsWith("/portfolio")) {
      return route.fulfill({
        json: { initial_equity: 10000, cash_balance: 10000, kill_switch_active: false },
      });
    }
    if (path.endsWith("/candles")) {
      return route.fulfill({
        json: {
          symbol: path.split("/").at(-2),
          interval: "1h",
          indicators: {},
          candles: [{ time, open: 100, high: 111, low: 95, close: 109, volume: 2, ema_20: 98, ema_50: 97 }],
        },
      });
    }
    if (path.endsWith("/copilot/prepare")) {
      const { symbol, side } = req.postDataJSON();
      return route.fulfill({ json: { symbol, side, ticket_id: "preview", ttl_seconds: 60 } });
    }
    return route.fulfill({ json: {} });
  });
  await page.route(/\/(healthz|readyz)$/, (route) => route.fulfill({ json: { status: "ok" } }));
  await page.goto("/terminal?symbol=BTC");
  await expect(page.getByText("WS REALTIME")).toBeVisible();
  await expect(page.getByText("$125.000", { exact: true })).toBeVisible();
  const prepare = page.getByRole("button", { name: "SIAPKAN TIKET LONG BTC" });
  const confirm = page.getByRole("button", { name: "KONFIRMASI PAPER" });
  await prepare.click();
  await expect(confirm).toBeVisible();
  await page.getByRole("button", { name: "SHORT BTC", exact: true }).click();
  await expect(confirm).toHaveCount(0);
  await page.getByRole("button", { name: "SIAPKAN TIKET SHORT BTC" }).click();
  await expect(confirm).toBeVisible();
  await page.getByRole("button", { name: "SOL", exact: true }).click();
  await expect(confirm).toHaveCount(0);
  await expect(page.getByRole("button", { name: "SIAPKAN TIKET SHORT SOL" })).toBeVisible();
  expect(actions).toEqual(["/api/v1/copilot/prepare", "/api/v1/copilot/prepare"]);
  expect(errors).toEqual([]);
});

const end = 1_750_000_000;
function candlePage(route: Route, hasMore = true) {
  const url = new URL(route.request().url());
  const interval = url.searchParams.get("interval");
  const step = interval === "1h" ? 3600 : 60;
  const before = Number(url.searchParams.get("before"));
  const size = Number(url.searchParams.get("limit"));
  const candles = Array.from({ length: size }, (_, index) => ({
    time: (before || end + step) - (size - index) * step,
    open: 100,
    high: 104,
    low: 97,
    close: 101,
    volume: 10,
    ema_20: null,
    ema_50: null,
  }));
  // A repeated boundary and a repeated row must not shift the viewport.
  if (before) candles.push(candles[0], { ...candles[0], time: before });
  return route.fulfill({
    json: {
      symbol: url.pathname.split("/").at(-2),
      interval,
      indicators: { last_close: 101 },
      candles,
      has_more: hasMore,
    },
  });
}

async function terminalFixture(page: Page, serve: (route: Route, before: number) => Promise<void>) {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  let tick: (time: number) => void = () => {};
  await page.routeWebSocket("**/api/v1/ws/live", () => {});
  await page.routeWebSocket("wss://api.hyperliquid.xyz/ws", (ws) => {
    ws.onMessage((raw) => {
      const { method, subscription } = JSON.parse(raw.toString());
      if (method !== "subscribe" || subscription.type !== "candle") return;
      tick = (time: number) =>
        ws.send(
          JSON.stringify({
            channel: "candle",
            data: {
              s: subscription.coin,
              i: subscription.interval,
              t: time * 1000,
              o: 101,
              h: 126,
              l: 99,
              c: time > end ? 126 : 125,
              v: 100,
              n: 9,
            },
          }),
        );
      tick(end);
    });
  });
  await page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/candles")) return serve(route, Number(url.searchParams.get("before")));
    return route.fulfill({ json: {} });
  });
  await page.route(/\/(healthz|readyz)$/, (route) => route.fulfill({ json: { status: "ok" } }));
  await page.goto("/terminal?symbol=BTC");
  return { errors, tick: (time: number) => tick(time) };
}

test("panning into history preserves the visible dates and live bars across reloads", async ({ page }) => {
  const cursors: number[] = [];
  let release!: () => void;
  const loading = new Promise<void>((resolve) => {
    release = resolve;
  });
  const { errors, tick } = await terminalFixture(page, async (route, before) => {
    if (before) {
      cursors.push(before);
      await loading;
    }
    await candlePage(route, !before || cursors.length < 2);
  });
  const range = page.getByLabel("Rentang terlihat");
  await expect(range).toContainText("UTC");
  await expect(page.getByText("WS REALTIME")).toBeVisible();
  const start = await range.innerText();
  const chart = page.locator(".tv-lightweight-charts");
  await chart.scrollIntoViewIfNeeded();
  const box = (await chart.boundingBox())!;
  const y = box.y + 100;
  await page.mouse.move(box.x + 40, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.7, y, { steps: 18 });
  await page.mouse.up();
  await expect(page.getByRole("button", { name: "Memuat…" })).toBeDisabled();
  await expect(range).not.toHaveText(start);
  const panned = await range.innerText();
  tick(end + 3600);
  await expect(page.getByText("$126.000", { exact: true })).toBeVisible();
  await expect(range).toHaveText(panned);
  release();
  await expect(page.getByText("461 candle", { exact: true })).toBeVisible();
  await expect(range).toHaveText(panned);
  expect(cursors).toEqual([end - 159 * 3600]);
  await Promise.all([
    page.waitForResponse((r) => r.url().includes("/candles?") && !r.url().includes("before=")),
    page.getByRole("button", { name: "RELOAD", exact: true }).click(),
  ]);
  await expect(page.getByText("461 candle", { exact: true })).toBeVisible();
  await expect(page.getByText("$126.000", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: /Muat riwayat/ }).click();
  await expect(page.getByText("761 candle", { exact: true })).toBeVisible();
  await expect(page.getByText("Awal riwayat")).toBeVisible();
  expect(cursors).toEqual([end - 159 * 3600, end - 459 * 3600]);
  await expect(range).toHaveText(panned);
  await page.getByRole("button", { name: /Terkini/ }).click();
  await expect(range).not.toHaveText(panned);
  await page.getByRole("button", { name: "1m", exact: true }).click();
  await expect(page.getByText("160 candle", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Muat riwayat/ })).toBeEnabled();
  expect(errors).toEqual([]);
});

test("failed history can be retried and each quad pane loads independently", async ({ page }) => {
  let failed = false;
  const { errors } = await terminalFixture(page, async (route, before) => {
    if (before && !failed) {
      failed = true;
      return route.fulfill({ status: 503, json: {} });
    }
    return candlePage(route, !before);
  });
  await page.getByRole("button", { name: /QUAD/ }).click();
  const older = page.getByRole("button", { name: /Muat riwayat/ });
  await expect(older).toHaveCount(4);
  await older.first().click();
  await expect(page.getByText("80 candle", { exact: true })).toHaveCount(4);
  await page.getByRole("button", { name: /Coba lagi/ }).click();
  await expect(page.getByText("380 candle", { exact: true })).toHaveCount(1);
  await expect(older).toHaveCount(3);
  await expect(page.getByText("80 candle", { exact: true })).toHaveCount(3);
  await page.getByRole("button", { name: /SINGLE/ }).click();
  await expect(page.getByText("160 candle", { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("a live socket does not suppress retries of an initially unavailable chart", async ({ page }) => {
  let offline = true;
  const { errors } = await terminalFixture(page, async (route) =>
    offline ? route.fulfill({ status: 503, json: {} }) : candlePage(route),
  );
  await expect(page.getByText(/Gagal memperbarui candle/)).toBeVisible();
  offline = false;
  await expect(page.getByText("WS REALTIME")).toBeVisible({ timeout: 12000 });
  await expect(page.getByText("160 candle", { exact: true })).toBeVisible();
  await expect(page.getByText(/Gagal memperbarui candle/)).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("page boundaries and repeated live ticks use the previous closed EMA", () => {
  const row = (time: number) => ({
    time,
    open: 100,
    high: 130,
    low: 95,
    close: 100,
    volume: 1,
    ema_20: null,
    ema_50: null,
  });
  const bars = mergeCandles(
    Array.from({ length: 30 }, (_, i) => row(i)),
    Array.from({ length: 22 }, (_, i) => row(i + 29)),
  );
  expect(bars).toHaveLength(51);
  expect(bars[18].ema_20).toBeNull();
  expect(bars[19].ema_20).toBe(100);
  expect(bars[48].ema_50).toBeNull();
  expect(bars[49].ema_50).toBe(100);
  updateLastCandle(bars, { ...row(50), close: 110 });
  updateLastCandle(bars, { ...row(50), close: 121 });
  expect(bars[50].ema_20).toBeCloseTo(102);
  expect(bars[50].ema_50).toBeCloseTo(100 + 42 / 51);
  updateLastCandle(bars, { ...row(49), close: 129 });
  expect(bars[49].close).toBe(100);
  expect(bars).toHaveLength(51);
});

test("changing markets cancels a pending history page on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let release!: () => void;
  const hold = new Promise<void>((resolve) => {
    release = resolve;
  });
  const { errors } = await terminalFixture(page, async (route, before) => {
    if (before) await hold;
    await candlePage(route);
  });
  const oldPage = page.waitForRequest(
    (r) => r.url().includes("/BTC/candles?") && r.url().includes("before="),
  );
  await page.getByRole("button", { name: /Muat riwayat/ }).click();
  const request = await oldPage;
  const cancelled = page.waitForEvent("requestfailed", (r) => r === request);
  await page.getByRole("button", { name: "SOL", exact: true }).click();
  await cancelled;
  release();
  await expect(page.getByText("SOL/USD PERP — 1H OHLCV")).toBeVisible();
  await expect(page.getByText("160 candle", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Muat riwayat/ })).toBeEnabled();
  const plot = (await page.locator(".tv-lightweight-charts").boundingBox())!;
  expect(plot.x).toBeGreaterThanOrEqual(0);
  expect(plot.x + plot.width).toBeLessThanOrEqual(390);
  expect(errors).toEqual([]);
});
