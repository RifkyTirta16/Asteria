import { expect, test } from "playwright/test";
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
