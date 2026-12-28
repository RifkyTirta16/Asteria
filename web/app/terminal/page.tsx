"use client";

import { useDataRefresh } from "@/lib/use-data-refresh";
import { fmtPrice, fmtUsd, fmtCompactUsd } from "@/lib/formatters";
import { useSearchParams } from "next/navigation";
import { useLiveCandles, type ChartInterval } from "@/lib/use-live-candles";
import { useMarketStream } from "@/lib/use-market-stream";
import { Suspense, useCallback, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import {
  apiErrorDetail,
  apiErrorStatus,
  apiMarketsOverview,
  apiMarketsScreener,
  apiPortfolio,
  apiSetKillSwitch,
  apiClosePosition,
  apiWatchlistList,
  apiWatchlistAdd,
  apiWatchlistRemove,
  type OverviewResponse,
  type ScreenerItem,
  type PaperPosition,
  type ClosedTrade,
} from "@/lib/api";
import { useOrderBook } from "@/components/terminal/use-order-book";
import { OrderBook } from "@/components/terminal/order-book";
import { ChartPanel } from "@/components/terminal/chart-panel";
import { OrderTicket } from "@/components/terminal/order-ticket";
import { Blotter } from "@/components/terminal/blotter";

const QUICK_SYMBOLS = ["BTC", "ETH", "SOL", "HYPE", "DOGE", "SUI", "XRP"] as const;
const INTERVALS: readonly ChartInterval[] = ["1m", "5m", "15m", "1h", "4h", "1d"] as const;
type IntervalKey = ChartInterval;

export default function TerminalPage() {
  return (
    <Suspense fallback={<p className="p-4">Memuat terminal…</p>}>
      <Terminal />
    </Suspense>
  );
}

function Terminal() {
  const symbol = useSearchParams().get("symbol")?.trim().toUpperCase() || "BTC";
  const selectedSymbol = /^[A-Z0-9]{1,24}$/.test(symbol) ? symbol : "";
  const setSelectedSymbol = (next: string) => {
    if (next === selectedSymbol) return;
    const url = new URL(window.location.href);
    url.searchParams.set("symbol", next);
    window.history.pushState(null, "", url);
  };
  const [customTicker, setCustomTicker] = useState("");
  const [interval, setIntervalState] = useState<IntervalKey>("1h");
  const [chartLayout, setChartLayout] = useState<"single" | "quad">("single");

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [screenerMap, setScreenerMap] = useState<Record<string, ScreenerItem>>({});
  // Leave enough bars before the visible window to seed the EMA-50 overlay.
  const candles = useLiveCandles(selectedSymbol, interval, 160, !!selectedSymbol && chartLayout === "single");
  const { data: candleData, liveTick, wsState: candleWsState } = candles;
  const book = useOrderBook(selectedSymbol);
  const { activeWsBook } = book;

  const [equity, setEquity] = useState<number | null>(null);
  const [netPnl, setNetPnl] = useState<number | null>(null);
  const [killSwitch, setKillSwitch] = useState(false);
  const [positions, setPositions] = useState<PaperPosition[]>([]);
  const [closedTrades, setClosedTrades] = useState<ClosedTrade[]>([]);
  const [portfolioError, setPortfolioError] = useState("");

  const [statusMessage, setStatusMessage] = useState("");
  const [statusTone, setStatusTone] = useState<"info" | "ok" | "err">("info");
  const [watchedSet, setWatchedSet] = useState<Set<string>>(new Set());

  const loadWatchlist = useCallback(async () => {
    try {
      const res = await apiWatchlistList();
      setWatchedSet(new Set((res.items || []).map((i) => i.symbol.toUpperCase())));
    } catch {
      // ignore if unauthenticated
    }
  }, []);

  const handleToggleWatch = async () => {
    const sym = selectedSymbol.toUpperCase();
    try {
      if (watchedSet.has(sym)) {
        await apiWatchlistRemove(sym);
        setWatchedSet((prev) => {
          const next = new Set(prev);
          next.delete(sym);
          return next;
        });
        setStatusTone("info");
        setStatusMessage(`${sym}-PERP dihapus dari Watchlist.`);
      } else {
        await apiWatchlistAdd(sym);
        setWatchedSet((prev) => new Set(prev).add(sym));
        setStatusTone("ok");
        setStatusMessage(`${sym}-PERP disimpan ke Watchlist.`);
      }
    } catch (err: unknown) {
      setStatusTone("err");
      setStatusMessage(apiErrorDetail(err) || "Login diperlukan untuk mengelola Watchlist.");
    }
  };

  const loadOverviewAndScreener = useCallback(async () => {
    try {
      const [ovRes, scrRes] = await Promise.allSettled([
        apiMarketsOverview(),
        apiMarketsScreener({ limit: 250 }),
      ]);
      if (ovRes.status === "fulfilled") {
        setOverview(ovRes.value);
      }
      if (scrRes.status === "fulfilled") {
        const map: Record<string, ScreenerItem> = {};
        for (const it of scrRes.value.items || []) {
          map[it.symbol.toUpperCase()] = it;
        }
        setScreenerMap(map);
      }
    } catch {
      // preserve previous snapshot
    }
  }, []);

  const wsConnected = useMarketStream(loadOverviewAndScreener);

  const loadPortfolio = useCallback(async () => {
    try {
      const data = await apiPortfolio();
      const eq = data.equity_usd ?? data.cash_balance;
      setEquity(eq);
      setNetPnl(eq - data.initial_equity);
      setKillSwitch(data.kill_switch_active);
      setPositions(data.positions || []);
      setClosedTrades(data.recent_trades || []);
      setPortfolioError("");
    } catch (err: unknown) {
      setEquity(null);
      setNetPnl(null);
      setPositions([]);
      setClosedTrades([]);
      setPortfolioError(
        apiErrorStatus(err) === 401
          ? "Login diperlukan untuk melihat portofolio paper & membuka tiket Copilot."
          : apiErrorDetail(err) || "Portofolio belum tersedia.",
      );
    }
  }, []);

  useDataRefresh(loadOverviewAndScreener, 15000);
  useDataRefresh(loadPortfolio, 15000);
  useDataRefresh(loadWatchlist);

  const handleCustomTickerSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = customTicker.trim().toUpperCase();
    if (/^[A-Z0-9]{1,24}$/.test(cleaned)) {
      setSelectedSymbol(cleaned);
      setCustomTicker("");
    } else {
      setStatusTone("err");
      setStatusMessage("Simbol tidak valid.");
    }
  };

  const handleToggleKillSwitch = async () => {
    setStatusMessage("");
    try {
      const res = await apiSetKillSwitch(!killSwitch);
      setKillSwitch(res.kill_switch_active);
      setStatusTone(res.kill_switch_active ? "err" : "ok");
      setStatusMessage(
        res.kill_switch_active
          ? "KILL-SWITCH AKTIF — seluruh tiket order baru diblokir di server."
          : "Kill-Switch dinonaktifkan.",
      );
    } catch (err: unknown) {
      setStatusTone("err");
      setStatusMessage(apiErrorDetail(err) || "Gagal mengubah Kill-Switch (pastikan sudah login).");
    }
  };

  const handleClosePosition = async (positionId: number) => {
    setStatusMessage("");
    try {
      const res = await apiClosePosition(positionId);
      setStatusTone("ok");
      setStatusMessage(
        `Posisi ${res.symbol} ditutup (paper). Realized PnL: ${
          Number(res.realized_pnl_usd) >= 0 ? "+" : ""
        }${fmtUsd(Number(res.realized_pnl_usd))}.`,
      );
      await loadPortfolio();
    } catch (err: unknown) {
      setStatusTone("err");
      setStatusMessage(apiErrorDetail(err) || "Gagal menutup posisi paper.");
    }
  };

  if (!selectedSymbol)
    return (
      <>
        <Navbar />
        <p role="alert" className="p-4">
          Simbol tidak valid.{" "}
          <a href="/terminal" className="underline">
            Kembali ke BTC
          </a>
        </p>
      </>
    );

  const dbMarket = overview?.markets?.[selectedSymbol];
  const scrMarket = screenerMap[selectedSymbol];
  const markPrice =
    liveTick?.close ??
    activeWsBook?.mid_price ??
    dbMarket?.mark_price ??
    scrMarket?.mark_price ??
    candleData?.indicators?.last_close;
  const apr =
    dbMarket?.funding_rate_annualized_pct ??
    scrMarket?.funding_rate_annualized_pct ??
    (dbMarket ? dbMarket.funding_rate_hourly * 24 * 365 * 100 : null);
  const openInterest = dbMarket?.open_interest_usd ?? scrMarket?.open_interest_usd;
  const ind = candleData?.indicators || dbMarket?.timeframes?.[interval];

  const isWatched = watchedSet.has(selectedSymbol.toUpperCase());

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Top Pair + Controls + Account Strip */}
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2.5 font-mono text-xs tabular-nums">
          <div className="flex flex-wrap items-center gap-2.5">
            {/* Quick Symbol Switcher */}
            <div className="flex items-center border border-[#243042] bg-[#06090e] overflow-x-auto">
              {QUICK_SYMBOLS.map((sym) => (
                <button
                  key={sym}
                  type="button"
                  onClick={() => setSelectedSymbol(sym)}
                  className={`px-2 py-1 text-[11px] font-bold tracking-wider transition-colors ${
                    selectedSymbol === sym
                      ? "bg-amber-500 text-[#05070a]"
                      : "text-[#9fb0c7] hover:bg-[#141c29] hover:text-[#e6edf3]"
                  }`}
                >
                  {sym}
                </button>
              ))}
              {!QUICK_SYMBOLS.some((item) => item === selectedSymbol) && (
                <span className="px-2 py-1 text-[11px] font-bold bg-amber-500 text-[#05070a]">
                  {selectedSymbol}
                </span>
              )}
            </div>

            {/* Any Hyperliquid Ticker Jump + Watchlist Pin */}
            <form onSubmit={handleCustomTickerSubmit} className="flex items-center">
              <input
                value={customTicker}
                onChange={(e) => setCustomTicker(e.target.value)}
                placeholder="Ticker…"
                className="h-7 w-20 px-2 bg-[#06090e] border border-[#243042] text-[11px] uppercase text-[#e6edf3] placeholder:text-[#55647a] focus:outline-none focus:border-amber-500"
              />
              <button
                type="submit"
                className="h-7 px-2 bg-[#141b26] border border-l-0 border-[#243042] hover:border-amber-500 text-[10px] font-bold text-amber-400"
              >
                GO
              </button>
            </form>
            <button
              type="button"
              onClick={handleToggleWatch}
              className={`h-7 px-2 border text-[10px] font-bold transition-colors ${
                isWatched
                  ? "bg-amber-500/20 border-amber-400 text-amber-300"
                  : "bg-[#0c1118] border-[#243042] text-[#8b9bb4] hover:border-amber-500/60"
              }`}
            >
              {isWatched ? "★ WATCHING" : "☆ WATCH"}
            </button>

            {/* Interval Switcher */}
            <div className="flex items-center border border-[#243042] bg-[#06090e]">
              {INTERVALS.map((tf) => (
                <button
                  key={tf}
                  type="button"
                  onClick={() => setIntervalState(tf)}
                  className={`px-2 py-1 text-[11px] font-bold uppercase transition-colors ${
                    interval === tf
                      ? "bg-cyan-500/20 text-cyan-300 border-b-2 border-cyan-400"
                      : "text-[#7c8da6] hover:text-[#e6edf3]"
                  }`}
                >
                  {tf}
                </button>
              ))}
            </div>

            {/* Layout Mode: SINGLE vs QUAD 2x2 */}
            <div className="flex items-center border border-[#243042] bg-[#06090e]">
              <button
                type="button"
                onClick={() => setChartLayout("single")}
                className={`px-2 py-1 text-[10px] font-bold ${
                  chartLayout === "single"
                    ? "bg-amber-500 text-[#05070a]"
                    : "text-[#8b9bb4] hover:text-[#e6edf3]"
                }`}
              >
                1× SINGLE
              </button>
              <button
                type="button"
                onClick={() => setChartLayout("quad")}
                className={`px-2 py-1 text-[10px] font-bold ${
                  chartLayout === "quad"
                    ? "bg-amber-500 text-[#05070a]"
                    : "text-[#8b9bb4] hover:text-[#e6edf3]"
                }`}
              >
                2×2 QUAD
              </button>
            </div>

            {/* Live Stats */}
            <div className="flex flex-wrap items-center gap-3.5 pl-1">
              <div>
                <div className="text-[9px] text-[#7c8da6]">MARK ({selectedSymbol})</div>
                <div className="text-sm font-bold text-cyan-300">{fmtPrice(markPrice)}</div>
              </div>
              <div>
                <div className="text-[9px] text-[#7c8da6]">FUND APR</div>
                <div className={`font-bold ${(apr ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                  {apr !== null && apr !== undefined ? `${apr >= 0 ? "+" : ""}${apr.toFixed(1)}%` : "—"}
                </div>
              </div>
              <div className="hidden md:block">
                <div className="text-[9px] text-[#7c8da6]">OPEN INT</div>
                <div className="text-[#e6edf3] font-semibold">{fmtCompactUsd(openInterest)}</div>
              </div>
              <div className="hidden xl:block">
                <div className="text-[9px] text-[#7c8da6]">ADX / ER</div>
                <div className="text-[#e6edf3]">
                  {ind?.adx_14 !== null && ind?.adx_14 !== undefined ? ind.adx_14.toFixed(1) : "—"} /{" "}
                  {ind?.efficiency_ratio_20 !== null && ind?.efficiency_ratio_20 !== undefined
                    ? ind.efficiency_ratio_20.toFixed(2)
                    : "—"}
                </div>
              </div>
              <div className="hidden xl:block">
                <div className="text-[9px] text-[#7c8da6]">REGIME</div>
                <div className="text-amber-400 font-bold uppercase">
                  {(ind?.regime || dbMarket?.regime_1h || "N/A").replace("_", " ")}
                </div>
              </div>
            </div>
          </div>

          {/* Account Equity & High-Contrast Kill-Switch */}
          <div className="flex flex-wrap items-center gap-3">
            <div className="text-right">
              <div className="text-[9px] text-[#7c8da6]">PAPER EQUITY</div>
              <div className="font-bold text-[#e6edf3]">{equity !== null ? fmtUsd(equity) : "—"}</div>
            </div>
            <div className="text-right">
              <div className="text-[9px] text-[#7c8da6]">NET PNL</div>
              <div className={`font-bold ${(netPnl ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                {netPnl !== null ? `${netPnl >= 0 ? "+" : ""}${fmtUsd(netPnl)}` : "—"}
              </div>
            </div>
            <Button
              variant={killSwitch ? "destructive" : "outline"}
              size="sm"
              onClick={handleToggleKillSwitch}
              className={
                killSwitch
                  ? "bg-red-600 text-white border-red-400"
                  : "border-red-500/60 bg-[#1a0d10] text-red-300 hover:bg-red-950/80 hover:text-red-100"
              }
            >
              {killSwitch ? "KILL-SWITCH AKTIF" : "AKTIFKAN KILL-SWITCH"}
            </Button>
          </div>
        </div>

        {statusMessage && (
          <div
            className={`px-3 py-2 font-mono text-xs border ${
              statusTone === "err"
                ? "border-red-500/50 bg-red-950/40 text-red-300"
                : statusTone === "ok"
                  ? "border-emerald-500/50 bg-emerald-950/40 text-emerald-300"
                  : "border-cyan-500/50 bg-cyan-950/35 text-cyan-200"
            }`}
          >
            {statusMessage}
          </div>
        )}

        {/* Primary 12-Col Terminal Workspace */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          <ChartPanel
            selectedSymbol={selectedSymbol}
            setSelectedSymbol={setSelectedSymbol}
            chartLayout={chartLayout}
            interval={interval}
            candles={candles}
            dbMarket={dbMarket}
          />
          <div className="xl:col-span-4 space-y-3">
            <OrderBook selectedSymbol={selectedSymbol} market={dbMarket} book={book} />
            <OrderTicket
              selectedSymbol={selectedSymbol}
              interval={interval}
              killSwitch={killSwitch}
              portfolioError={portfolioError}
              loadPortfolio={loadPortfolio}
              setStatusTone={setStatusTone}
              setStatusMessage={setStatusMessage}
            />
          </div>
        </div>

        <Blotter
          overview={overview}
          positions={positions}
          closedTrades={closedTrades}
          portfolioError={portfolioError}
          handleClosePosition={handleClosePosition}
        />
      </main>

      <StatusBar wsConnected={wsConnected || candleWsState === "live"} />
    </div>
  );
}
