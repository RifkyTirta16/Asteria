"use client";

import { useEffect, useState } from "react";
import { apiHealth, apiReady } from "@/lib/api";

export function StatusBar({ wsConnected }: { wsConnected?: boolean }) {
  const [status, setStatus] = useState("CHECKING");
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function check() {
      try {
        const [health, ready] = await Promise.all([apiHealth(), apiReady()]);
        if (!active) return;
        setStatus(health.status === "ok" && ready.status === "ready"
          ? health.redis_connected ? "API READY · REDIS" : "API READY · LOCAL"
          : "API DEGRADED");
      } catch {
        if (active) setStatus("API UNAVAILABLE");
      } finally {
        if (active) timer = setTimeout(check, 30000);
      }
    }
    void check();
    return () => { active = false; clearTimeout(timer); };
  }, []);
  return (
    <footer className="sticky bottom-0 z-40 flex items-center justify-between gap-3 px-3 h-6 bg-[#070a0f] border-t border-[#1e2633] font-mono text-[10px] text-[#7c8da6] select-none overflow-hidden whitespace-nowrap">
      <div className="flex items-center gap-3 min-w-0 truncate">
        <span className="text-amber-400 font-bold shrink-0">ASTERIA v1.0</span>
        <span className="hidden md:inline shrink-0">ENGINE: PYTHON DETERMINISTIC + BYOK</span>
        <span className="hidden sm:inline text-red-400 font-semibold truncate">
          PAPER_TRADING_ONLY=TRUE · LIVE_EXECUTION_HARD_DISABLED=TRUE
        </span>
      </div>
      <div className="flex items-center gap-3 shrink-0">
        {wsConnected !== undefined && (
          <span className={wsConnected ? "text-emerald-400" : "text-amber-400"}>
            WS: {wsConnected ? "CONNECTED" : "POLLING"}
          </span>
        )}
        <span className={status.startsWith("API READY") ? "text-emerald-400" : "text-amber-400"}>● {status}</span>
      </div>
    </footer>
  );
}
