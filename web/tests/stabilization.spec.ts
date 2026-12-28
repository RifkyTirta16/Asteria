import { test, expect } from "playwright/test";
import { randomUUID } from "node:crypto";

// Test against a separate local stack. Never create test accounts in the normal DB.
const baseURL = process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317";
test.use({
  baseURL,
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
  navigationTimeout: 90000,
  actionTimeout: 45000,
});
test.setTimeout(240000);

test("ticker, shortcuts, history and paper ticket use the same symbol", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/terminal?symbol=BTC");
  const check = async (symbol: string) => {
    await expect(page).toHaveURL(new RegExp("symbol=" + symbol + "$"));
    await expect(page.getByText("MARK (" + symbol + ")", { exact: true })).toBeVisible();
    await expect(page.getByText(symbol + "/USD PERP — 1H OHLCV")).toBeVisible();
    await expect(page.getByText("L2 ORDERBOOK LADDER (" + symbol + ")")).toBeVisible();
    await expect(page.getByRole("button", { name: "SIAPKAN TIKET LONG " + symbol })).toBeVisible();
  };
  await check("BTC");
  await page.getByRole("link", { name: /^ETH-PERP/ }).click();
  await check("ETH");
  await page.getByRole("button", { name: "SOL", exact: true }).click();
  await check("SOL");
  await page.goBack();
  await check("ETH");
  await expect(page.getByText("WS: CONNECTED")).toBeVisible({ timeout: 65000 });
  // Healthy exchange streams deliberately skip REST polling. Exercise the
  // fallback separately while keeping the local snapshot stream connected.
  await expect(page.getByText("WS REALTIME")).toBeVisible({ timeout: 45000 });
  // Keep native sockets for Next.js dev tools and the local snapshot stream.
  // A global Playwright WebSocket mock also intercepts their sends during reload.
  await page.addInitScript(() => {
    const NativeSocket = window.WebSocket;
    window.WebSocket = class extends NativeSocket {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols);
        if (new URL(this.url).host === "api.hyperliquid.xyz") this.close();
      }
    };
  });
  await page.reload();
  await check("ETH");
  await expect(page.getByText(/BARS \(REST\)/)).toBeVisible({ timeout: 20000 });
  const refresh = page.waitForResponse((r) => r.url().includes("/ETH/candles?") && r.ok(), {
    timeout: 50000,
  });
  await refresh;
  await page.getByRole("button", { name: /QUAD/ }).click();
  await expect(page.getByRole("button", { name: /^HYPE-PERP/ })).toBeVisible({ timeout: 15000 });
  expect(errors).toEqual([]);
});

test("expired session rotates once and can save watchlist and run backtest", async ({ page, context }) => {
  test.skip(process.env.ASTERIA_TEST_DB !== "temporary", "Requires a disposable database");
  const email = randomUUID() + "@example.com";
  const password = randomUUID() + "3a!";
  const registered = await context.request.post("/api/v1/auth/register", { data: { email, password } });
  expect(registered.ok()).toBeTruthy();
  const loggedIn = await context.request.post("/api/v1/auth/login", { data: { email, password } });
  expect(loggedIn.ok()).toBeTruthy();
  await context.clearCookies({ name: /^asteria_(access|csrf)_token$/ });
  let rotations = 0;
  page.on("request", (r) => {
    if (r.url().endsWith("/auth/refresh")) rotations++;
  });
  await page.goto("/terminal?symbol=BTC");
  await expect(page.getByRole("button", { name: /SIAPKAN TIKET LONG BTC/ })).toBeEnabled({ timeout: 30000 });
  await page.getByRole("button", { name: /☆ WATCH/ }).click();
  await expect(page.getByText(/disimpan ke Watchlist/)).toBeVisible({ timeout: 15000 });
  expect(rotations).toBe(1);
  await page.goto("/research");
  await page.getByRole("button", { name: "JALANKAN BACKTEST" }).click();
  await expect(page.getByText(/Uji OOS ·/)).toBeVisible({ timeout: 120000 });
});

test("public pages and guest states render without exceptions", async ({ page }) => {
  test.setTimeout(420000);
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  for (const route of [
    "",
    "dashboard",
    "screener",
    "analytics",
    "news",
    "whales",
    "derivatives",
    "desk",
    "research",
    "alerts",
    "portfolio",
    "login",
    "register",
    "settings",
  ]) {
    const response = await page.goto("/" + route);
    expect(response?.ok(), route).toBeTruthy();
    await expect(page.locator("main")).toBeVisible({ timeout: 20000 });
    if (route === "settings")
      await expect(page.getByText(/Login untuk mengelola risiko/)).toBeVisible({ timeout: 15000 });
    expect(errors, route).toEqual([]);
  }
});
