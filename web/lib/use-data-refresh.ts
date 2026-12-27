import { useEffect } from "react";

/**
 * Load on mount and whenever the memoized loader changes (e.g. a new filter).
 * Loaders own their UI error state. Slow requests skip ticks instead of stacking.
 * Periodic polling pauses while the browser tab is hidden and resumes when visible.
 */
export function useDataRefresh(load: () => Promise<void>, intervalMs?: number) {
  useEffect(() => {
    let active = true;
    let busy = false;
    let timer: ReturnType<typeof setInterval> | undefined;

    async function refresh() {
      if (!active || busy) return;
      busy = true;
      try {
        await load();
      } finally {
        busy = false;
      }
    }

    function startPolling() {
      if (intervalMs === undefined || timer !== undefined) return;
      timer = setInterval(() => {
        if (typeof document !== "undefined" && document.hidden) return;
        void refresh();
      }, intervalMs);
    }

    function stopPolling() {
      if (timer === undefined) return;
      clearInterval(timer);
      timer = undefined;
    }

    function handleVisibilityChange() {
      if (!active || intervalMs === undefined) return;
      if (document.hidden) {
        stopPolling();
      } else {
        void refresh();
        startPolling();
      }
    }

    if (typeof document === "undefined" || !document.hidden || intervalMs === undefined) {
      void refresh();
    }

    if (intervalMs !== undefined) {
      if (typeof document === "undefined" || !document.hidden) {
        startPolling();
      }
      if (typeof document !== "undefined") {
        document.addEventListener("visibilitychange", handleVisibilityChange);
      }
    }

    return () => {
      active = false;
      stopPolling();
      if (typeof document !== "undefined" && intervalMs !== undefined) {
        document.removeEventListener("visibilitychange", handleVisibilityChange);
      }
    };
  }, [load, intervalMs]);
}
