"use client";

import { useEffect } from "react";
import { apiMe } from "@/lib/api";
import { subscribeBFCacheRestore, subscribeSessionEnded } from "@/lib/session-sync";

export function PwaLifecycle() {
  useEffect(() => {
    const canRegisterSw =
      process.env.NODE_ENV === "production" &&
      typeof window !== "undefined" &&
      window.isSecureContext &&
      "serviceWorker" in navigator;

    if (canRegisterSw) {
      navigator.serviceWorker.register("/sw.js", { scope: "/", updateViaCache: "none" }).catch(() => {
        // Non-fatal: app stays fully usable without Service Worker
      });
    }

    const unsubscribeLogout = subscribeSessionEnded(() => {
      window.dispatchEvent(new Event("asteria-session-expired"));
    });

    const unsubscribeBFCache = subscribeBFCacheRestore(() => {
      apiMe().catch(() => {
        window.dispatchEvent(new Event("asteria-session-expired"));
      });
    });

    return () => {
      unsubscribeLogout();
      unsubscribeBFCache();
    };
  }, []);

  return null;
}
