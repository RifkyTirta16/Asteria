import { useEffect } from "react";

/**
 * Load on mount and whenever the memoized loader changes (e.g. a new filter).
 * Loaders own their UI error state. Slow requests skip ticks instead of stacking.
 */
export function useDataRefresh(load: () => Promise<void>, intervalMs?: number) {
  useEffect(() => {
    let busy = false;
    async function refresh() {
      if (busy) return;
      busy = true;
      try {
        await load();
      } finally {
        busy = false;
      }
    }
    void refresh();
    if (intervalMs === undefined) return;
    const timer = setInterval(refresh, intervalMs);
    return () => clearInterval(timer);
  }, [load, intervalMs]);
}
