"use client";

export function StatusBar({ wsConnected }: { wsConnected?: boolean }) {
  return (
    <footer className="sticky bottom-0 z-40 flex flex-wrap items-center justify-between gap-2 px-3 h-6 bg-[#070a0f] border-t border-[#1e2633] font-mono text-[10px] text-[#7c8da6] select-none">
      <div className="flex items-center gap-3">
        <span className="text-amber-400 font-bold">ASTERIA v1.0</span>
        <span>ENGINE: PYTHON DETERMINISTIC + BYOK</span>
        <span className="hidden sm:inline text-red-400 font-semibold">
          PAPER_TRADING_ONLY=TRUE · LIVE_EXECUTION_HARD_DISABLED=TRUE
        </span>
      </div>
      <div className="flex items-center gap-3">
        {wsConnected !== undefined && (
          <span className={wsConnected ? "text-emerald-400" : "text-amber-400"}>
            WS: {wsConnected ? "CONNECTED" : "POLLING"}
          </span>
        )}
        <span className="text-emerald-400">● READY</span>
      </div>
    </footer>
  );
}
