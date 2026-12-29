import { expect, test } from "playwright/test";
import { randomUUID } from "node:crypto";

// REAL production Service Worker test — zero API route interception!
const baseURL = process.env.ASTERIA_TEST_URL || "http://127.0.0.1:3317";
const EXPECTED_STATIC_PATHS = new Set([
  "/offline.html",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-192.png",
  "/icons/icon-maskable-512.png",
]);

test.use({
  baseURL,
  launchOptions: { executablePath: process.env.CHROMIUM_PATH },
});

test("PWA manifest, icons, SW headers, strict static cache allowlist, offline fallback & zero queued writes", async ({
  page,
  context,
}) => {
  // 1. Verify manifest & icons over HTTP
  const manifestRes = await context.request.get("/manifest.webmanifest");
  expect(manifestRes.ok()).toBeTruthy();
  const manifest = (await manifestRes.json()) as {
    short_name: string;
    display: string;
    start_url: string;
    icons: Array<{ src: string; sizes: string; type: string; purpose?: string }>;
  };
  expect(manifest.short_name).toBe("Asteria");
  expect(manifest.display).toBe("standalone");
  expect(manifest.start_url).toBe("/");
  expect(manifest.icons.length).toBeGreaterThanOrEqual(4);

  for (const icon of manifest.icons) {
    const res = await context.request.get(icon.src);
    expect(res.ok(), icon.src).toBeTruthy();
    expect(res.headers()["content-type"]).toContain("image/png");
  }

  // 2. Verify SW headers prevent stale HTTP caching
  const swRes = await context.request.get("/sw.js");
  expect(swRes.ok()).toBeTruthy();
  expect(swRes.headers()["cache-control"]).toContain("no-store");
  expect(swRes.headers()["service-worker-allowed"]).toBe("/");

  // 3. Visit app and verify real production SW registration (no Web Push prompt)
  await page.goto("/mission-control");
  const swInfo = await page.evaluate(async () => {
    const reg = await navigator.serviceWorker.ready;
    return {
      scope: reg.scope,
      activeScript: reg.active?.scriptURL ?? "",
      notificationPermission: typeof Notification !== "undefined" ? Notification.permission : "unsupported",
    };
  });
  expect(swInfo.scope).toMatch(/\/$/);
  expect(swInfo.activeScript).toContain("/sw.js");
  expect(swInfo.notificationPermission).not.toBe("granted");

  // Trigger a second load (including query params) so the active SW controls this page
  await page.goto("/mission-control?tab=verify");
  await page.goto("/settings");
  const controlled = await page.evaluate(() => Boolean(navigator.serviceWorker.controller));
  expect(controlled).toBe(true);

  // 4. Inspect EVERY cache key and entry — strictly 5 allowlisted static public files
  const cacheSnapshot = await page.evaluate(async () => {
    const keys = await caches.keys();
    const entries: Record<string, string[]> = {};
    for (const key of keys) {
      const cache = await caches.open(key);
      const reqs = await cache.keys();
      entries[key] = reqs.map((r) => new URL(r.url).pathname + new URL(r.url).search);
    }
    return {
      keys,
      entries,
      localStorageKeys: Object.keys(localStorage),
      sessionStorageKeys: Object.keys(sessionStorage),
    };
  });

  const asteriaKeys = cacheSnapshot.keys.filter((k) => k.startsWith("asteria-static-"));
  expect(asteriaKeys).toEqual(["asteria-static-v1"]);
  const cachedPaths = cacheSnapshot.entries["asteria-static-v1"] ?? [];
  expect(new Set(cachedPaths)).toEqual(EXPECTED_STATIC_PATHS);
  expect(cachedPaths.length).toBe(EXPECTED_STATIC_PATHS.size);
  expect(cacheSnapshot.localStorageKeys).toEqual([]);
  expect(cacheSnapshot.sessionStorageKeys).toEqual([]);

  // 5. Offline navigation shows generic /offline.html with zero private/account/trading data
  const writeRequestsAfterOnline: string[] = [];
  page.on("request", (req) => {
    if (req.method() !== "GET" && req.method() !== "HEAD" && req.url().includes("/api/v1/")) {
      const pathname = new URL(req.url()).pathname;
      // Ignore normal guest single-use session refresh probe on fresh page load
      if (pathname !== "/api/v1/auth/refresh") {
        writeRequestsAfterOnline.push(`${req.method()} ${pathname}`);
      }
    }
  });

  await context.setOffline(true);
  await page.goto("/mission-control").catch(() => {});
  await expect(page.getByText("Koneksi Terputus — Mode Offline")).toBeVisible();
  const offlineText = await page.innerText("body");
  expect(offlineText).not.toMatch(/BTC-PERP|\$10,000|START BOT|EMERGENCY STOP|@example\.com|@asteria/i);

  // 6. Come back online and reload — zero queued write mutations fired
  await context.setOffline(false);
  await page.getByRole("button", { name: "Muat Ulang" }).click();
  await expect(page.getByRole("heading", { name: /MISSION CONTROL/i })).toBeVisible({ timeout: 30000 });
  await page.waitForTimeout(500);
  expect(writeRequestsAfterOnline).toEqual([]);
});

test("Real 2-account isolation with temp DB: Cache-Control private/no-store, logout, Back button, offline reload & zero Account A leak into Account B", async ({
  page,
  context,
}) => {
  test.skip(process.env.ASTERIA_TEST_DB !== "temporary", "Requires a disposable database");

  const emailA = `acct-a-${randomUUID()}@example.com`;
  const emailB = `acct-b-${randomUUID()}@example.com`;
  const password = `${randomUUID()}Aa1!`;

  expect(
    (await context.request.post("/api/v1/auth/register", { data: { email: emailA, password } })).ok(),
  ).toBeTruthy();
  expect(
    (await context.request.post("/api/v1/auth/register", { data: { email: emailB, password } })).ok(),
  ).toBeTruthy();

  // Login Account A and browse /mission-control + /settings with active SW
  expect(
    (await context.request.post("/api/v1/auth/login", { data: { email: emailA, password } })).ok(),
  ).toBeTruthy();

  const monitoringResPromise = page.waitForResponse(
    (res) => res.url().endsWith("/api/v1/monitoring/status"),
    { timeout: 15000 },
  );

  await page.goto("/mission-control");
  await expect(page.getByTestId("mobile-monitoring-card")).toBeVisible();
  await expect(page.getByText(emailA)).toBeVisible({ timeout: 15000 });
  const monitoringRes = await monitoringResPromise;
  const monitoringCacheControl = monitoringRes.headers()["cache-control"] ?? "";
  expect(monitoringCacheControl).toContain("private");
  expect(monitoringCacheControl).toContain("no-store");

  await page.goto("/settings");
  await expect(page.getByTestId("telegram-monitoring-panel")).toBeVisible({ timeout: 15000 });
  // Without an active Telegram poller process, real API returns available=false and blocks pairing cleanly
  await expect(page.getByTestId("telegram-worker-offline-banner")).toBeVisible({ timeout: 15000 });
  await expect(page.getByRole("button", { name: "BUAT TAUTAN TELEGRAM" })).toBeDisabled();

  // Logout Account A
  await page.getByRole("button", { name: "LOGOUT" }).click();
  await expect(page).toHaveURL(/\/login/, { timeout: 15000 });

  // Back button must NOT restore Account A private data
  await page.goBack();
  await expect(page.getByText(/Login untuk mengelola risiko/)).toBeVisible({ timeout: 15000 });
  expect(await page.innerText("body")).not.toContain(emailA);

  // Offline reload after logout serves generic /offline.html
  await context.setOffline(true);
  await page.reload().catch(() => {});
  await expect(page.getByText("Koneksi Terputus — Mode Offline")).toBeVisible();
  expect(await page.innerText("body")).not.toContain(emailA);
  await context.setOffline(false);

  // Login Account B and verify zero Account A leakage in DOM, Cache Storage, or Web Storage
  expect(
    (await context.request.post("/api/v1/auth/login", { data: { email: emailB, password } })).ok(),
  ).toBeTruthy();
  await page.goto("/settings");
  await expect(page.getByTestId("telegram-monitoring-panel")).toBeVisible({ timeout: 15000 });
  // Without an active Telegram poller process, real API returns available=false and blocks pairing cleanly
  await expect(page.getByTestId("telegram-worker-offline-banner")).toBeVisible({ timeout: 15000 });
  await expect(page.getByRole("button", { name: "BUAT TAUTAN TELEGRAM" })).toBeDisabled();
  await expect(page.getByText(emailB)).toBeVisible();
  expect(await page.innerText("body")).not.toContain(emailA);

  const storageAudit = await page.evaluate(async () => {
    const keys = await caches.keys();
    const cachedUrls: string[] = [];
    for (const key of keys) {
      const c = await caches.open(key);
      for (const req of await c.keys()) {
        cachedUrls.push(new URL(req.url).pathname + new URL(req.url).search);
      }
    }
    const idb = typeof indexedDB.databases === "function" ? await indexedDB.databases() : [];
    return {
      cachedUrls,
      ls: JSON.stringify(localStorage),
      ss: JSON.stringify(sessionStorage),
      idbCount: idb.length,
    };
  });

  expect(new Set(storageAudit.cachedUrls)).toEqual(EXPECTED_STATIC_PATHS);
  expect(storageAudit.ls).toBe("{}");
  expect(storageAudit.ss).toBe("{}");
  expect(storageAudit.idbCount).toBe(0);
});
