/* Asteria M8 Service Worker — strict public static allowlist only.
 * Never caches APIs, health, readiness, RSC, private HTML, query URLs,
 * non-GET requests, WebSockets, or cross-origin resources.
 * No skipWaiting() hijack, no Web Push, no background sync queue.
 */
const CACHE_PREFIX = "asteria-static-";
const CACHE_NAME = "asteria-static-v1";
const STATIC_ALLOWLIST = [
  "/offline.html",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-192.png",
  "/icons/icon-maskable-512.png",
];
const ALLOWLIST_SET = new Set(STATIC_ALLOWLIST);

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ALLOWLIST)),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
          .map((key) => caches.delete(key)),
      ),
    ),
  );
});

function shouldBypass(request, url) {
  if (request.method !== "GET") return true;
  if (url.protocol !== "http:" && url.protocol !== "https:") return true;
  if (url.origin !== self.location.origin) return true;
  if (request.headers.has("authorization")) return true;
  if (request.headers.has("rsc")) return true;
  if (request.headers.has("next-router-prefetch")) return true;
  if (request.headers.has("next-router-state-tree")) return true;
  if (url.searchParams.has("_rsc")) return true;
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname === "/healthz" ||
    url.pathname === "/readyz" ||
    url.pathname.startsWith("/_next/")
  ) {
    return true;
  }
  return false;
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  let url;
  try {
    url = new URL(request.url);
  } catch {
    return;
  }

  if (shouldBypass(request, url)) return;

  // Navigations are strictly network-only and NEVER written to cache.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request, { cache: "no-store" }).catch(async () => {
        const offline = await caches.match("/offline.html");
        if (offline) return offline;
        return new Response("Offline", {
          status: 503,
          headers: { "content-type": "text/plain; charset=utf-8" },
        });
      }),
    );
    return;
  }

  // Only exact, queryless allowlisted public static assets may use Cache Storage.
  if (url.search === "" && ALLOWLIST_SET.has(url.pathname)) {
    event.respondWith(
      caches.open(CACHE_NAME).then(async (cache) => {
        const cached = await cache.match(url.pathname);
        if (cached) return cached;
        const response = await fetch(request);
        if (response.ok && response.type === "basic") {
          await cache.put(url.pathname, response.clone());
        }
        return response;
      }),
    );
  }
});
