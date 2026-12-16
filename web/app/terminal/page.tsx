"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import { Navbar } from "@/components/navbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { createChart, ColorType, type IChartApi, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import {
  apiMarketsLatest,
  apiMarketHistory,
  apiPortfolio,
  apiHealth,
  apiSetKillSwitch,
  apiClosePosition,
  type MarketQuote,
  type MarketHistoryPoint,
  type PaperPosition,
} from "@/lib/api";

const SYMBOLS = ["BTC", "ETH", "SOL"] as const;

export default function TerminalPage() {
  const [selectedSymbol, setSelectedSymbol] = useState<(typeof SYMBOLS)[number]>("BTC");
  const [equity, setEquity] = useState<number | null>(null);
  const [dailyPnL, setDailyPnL] = useState<number | null>(null);
  const [killSwitch, setKillSwitch] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [markets, setMarkets] = useState<MarketQuote[]>([]);
  const [history, setHistory] = useState<MarketHistoryPoint[]>([]);
  const [positions, setPositions] = useState<PaperPosition[]>([]);
  const [apiReady, setApiReady] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [marketError, setMarketError] = useState("");
  const [portfolioError, setPortfolioError] = useState("");

  const chartContainerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Area"> | null>(null);

  const loadMarkets = useCallback(async () => {
    try {
      const data = await apiMarketsLatest();
      const rows = Object.values(data);
      setMarkets(rows);
      setMarketError(
        rows.length === 0
          ? "Belum ada snapshot pasar live di database — jalankan market ingestor."
          : ""
      );
    } catch (err: any) {
      setMarkets([]);
      setMarketError(err?.detail || "Backend pasar belum dapat dihubungi.");
    }
  }, []);

  const loadHistory = useCallback(async (sym: string) => {
    try {
      const pts = await apiMarketHistory(sym, 200);
      setHistory(pts);
    } catch {
      setHistory([]);
    }
  }, []);

  const loadPortfolio = useCallback(async () => {
    try {
      const data = await apiPortfolio();
      setEquity(data.equity_usd ?? data.cash_balance);
      setKillSwitch(data.kill_switch_active);
      setPositions(data.positions || []);
      setDailyPnL((data.equity_usd ?? data.cash_balance) - data.initial_equity);
      setPortfolioError("");
    } catch (err: any) {
      setPositions([]);
      setPortfolioError(
        err?.status === 401
          ? "Silakan login untuk melihat portofolio paper Anda."
          : err?.detail || "Portofolio belum tersedia."
      );
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    apiHealth()
      .then((health) => {
        if (mounted) setApiReady(health?.status === "ok");
      })
      .catch(() => {
        if (mounted) setApiReady(false);
      });
    return () => {
      mounted = false;
    };
  }, []);

  useEffect(() => {
    loadMarkets();
    loadPortfolio();
  }, [loadMarkets, loadPortfolio]);

  useEffect(() => {
    loadHistory(selectedSymbol);
  }, [selectedSymbol, loadHistory]);

  // WebSocket live fan-out from Redis Pub/Sub
  useEffect(() => {
    const base =
      process.env.NEXT_PUBLIC_WS_URL ||
      (typeof window !== "undefined" ? window.location.origin.replace(/^http/, "ws").replace(":3000", ":8000") : "ws://localhost:8000");
    const wsUrl = base.replace(/\/+$/, "") + "/api/v1/ws/live";
    let ws: WebSocket | null = null;
    if (typeof window !== "undefined" && "WebSocket" in window) {
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setWsConnected(true);
      ws.onclose = () => setWsConnected(false);
      ws.onerror = () => setWsConnected(false);
      ws.onmessage = () => {
        loadMarkets();
        loadHistory(selectedSymbol);
      };
    }
    return () => {
      ws?.close();
      setWsConnected(false);
    };
  }, [loadMarkets, loadHistory, selectedSymbol]);

  // Mount & cleanly dispose Lightweight Charts instance using refs (no stale closure leak)
  useEffect(() => {
    const container = chartContainerRef.current;
    if (!container) return;
    const chart = createChart(container, {
      layout: { background: { type: ColorType.Solid, color: "#0f172a" }, textColor: "#cbd5e1" },
      grid: { vertLines: { color: "#1e293b" }, horzLines: { color: "#1e293b" } },
      width: container.clientWidth || 640,
      height: 360,
      timeScale: { timeVisible: true, secondsVisible: false },
    });
    const areaSeries = chart.addAreaSeries({
      lineColor: "#38bdf8",
      topColor: "rgba(56, 189, 248, 0.35)",
      bottomColor: "rgba(56, 189, 248, 0.02)",
    });
    chartRef.current = chart;
    seriesRef.current = areaSeries;

    const handleResize = () => {
      if (chartContainerRef.current && chartRef.current) {
        chartRef.current.applyOptions({ width: chartContainerRef.current.clientWidth || 640 });
      }
    };
    window.addEventListener("resize", handleResize);
    return () => {
      window.removeEventListener("resize", handleResize);
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
    };
  }, []);

  // Push real DB market history into chart (ZERO hardcoded candles)
  useEffect(() => {
    if (!seriesRef.current) return;
    const dedup = new Map<number, number>();
    for (const pt of history) {
      const sec = Math.floor(pt.timestamp_ms / 1000);
      if (Number.isFinite(sec) && Number.isFinite(pt.mark_price)) {
        dedup.set(sec, pt.mark_price);
      }
    }
    const points = Array.from(dedup.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([sec, val]) => ({ time: sec as UTCTimestamp, value: val }));
    seriesRef.current.setData(points);
    if (points.length > 0) {
      chartRef.current?.timeScale().fitContent();
    }
  }, [history]);

  const handleToggleKillSwitch = async () => {
    setStatusMessage("");
    try {
      const res = await apiSetKillSwitch(!killSwitch);
      setKillSwitch(res.kill_switch_active);
      setStatusMessage(
        res.kill_switch_active
          ? "Kill-Switch diaktifkan di server — tiket baru diblokir."
          : "Kill-Switch dinonaktifkan."
      );
    } catch (err: any) {
      setStatusMessage(err?.detail || "Gagal mengubah Kill-Switch (pastikan sudah login).");
    }
  };

  const handleClosePosition = async (positionId: number) => {
    setStatusMessage("");
    try {
      const res = await apiClosePosition(positionId);
      setStatusMessage(
        `Posisi ${res.symbol} ditutup (paper). Realized PnL: $${Number(res.realized_pnl_usd).toFixed(2)}.`
      );
      await loadPortfolio();
    } catch (err: any) {
      setStatusMessage(err?.detail || "Gagal menutup posisi paper.");
    }
  };

  const regimeBadge = (regime: string | null | undefined) => {
    const colors: Record<string, string> = {
      trending: "bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400",
      ranging: "bg-blue-100 text-blue-800 dark:bg-blue-900/30 dark:text-blue-400",
      volatile_chop: "bg-orange-100 text-orange-800 dark:bg-orange-900/30 dark:text-orange-400",
    };
    return (
      <span className={`text-xs font-medium px-2 py-1 rounded-full ${colors[regime || ""] || "bg-gray-100 text-gray-700"}`}>
        {regime ? regime.replace("_", " ").toUpperCase() : "N/A"}
      </span>
    );
  };

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
      <Navbar />

      {/* Top Status Bar */}
      <div className="border-b border-gray-200 dark:border-gray-700 bg-gray-900 dark:bg-gray-950 p-4 text-gray-100">
        <div className="max-w-7xl mx-auto flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex flex-wrap items-center gap-6 text-sm">
            <div className="flex items-center gap-2">
              <span className={`w-2 h-2 rounded-full ${wsConnected ? "bg-green-500 animate-pulse" : "bg-gray-400"}`}></span>
              <span className={wsConnected ? "text-green-400" : "text-gray-400"}>
                Live WS: {wsConnected ? "Terhubung" : "Terputus"}
              </span>
            </div>
            <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-red-900/30 text-red-400 border border-red-500/40 text-xs font-bold uppercase tracking-wider">
              PAPER ONLY
            </span>
            <span className="flex items-center gap-2">
              <span className="font-semibold">Ekuitas</span>
              <span className="font-mono">{equity !== null ? `$${equity.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "—"}</span>
            </span>
            <span className={`flex items-center gap-2 ${(dailyPnL ?? 0) >= 0 ? "text-green-400" : "text-red-400"}`}>
              <span className="font-semibold">PnL Net</span>
              <span className="font-mono">
                {dailyPnL !== null
                  ? `${dailyPnL >= 0 ? "+" : ""}$${dailyPnL.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
                  : "—"}
              </span>
            </span>
            {apiReady ? (
              <Button variant={killSwitch ? "destructive" : "outline"} size="sm" onClick={handleToggleKillSwitch}>
                {killSwitch ? "Kill-Switch AKTIF" : "Aktifkan Kill-Switch"}
              </Button>
            ) : (
              <span className="text-xs text-gray-400">Menunggu backend...</span>
            )}
          </div>
        </div>
      </div>

      <div className="max-w-7xl mx-auto p-6 space-y-6">
        {statusMessage && (
          <div className="p-3 rounded-md border border-blue-200 bg-blue-50 text-blue-900 text-sm">
            {statusMessage}
          </div>
        )}

        {/* Chart + Positions */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <div className="lg:col-span-2">
            <Card>
              <CardHeader>
                <div className="flex items-center justify-between">
                  <CardTitle>{selectedSymbol}/USD Perp — Riwayat Harga DB Nyata</CardTitle>
                  <div className="flex gap-2">
                    {SYMBOLS.map((sym) => (
                      <Button
                        key={sym}
                        variant={selectedSymbol === sym ? "default" : "outline"}
                        size="sm"
                        onClick={() => setSelectedSymbol(sym)}
                      >
                        {sym}
                      </Button>
                    ))}
                  </div>
                </div>
              </CardHeader>
              <CardContent>
                <div ref={chartContainerRef} className="h-[360px] w-full rounded overflow-hidden" />
                {history.length === 0 && (
                  <p className="mt-2 text-xs text-muted-foreground">
                    Belum ada riwayat harga untuk {selectedSymbol} di database (jalur chart tidak memakai data sintetis; jalankan market ingestor).
                  </p>
                )}
              </CardContent>
            </Card>
          </div>

          <div className="lg:col-span-1">
            <Card>
              <CardHeader>
                <CardTitle>Posisi Terbuka (Paper)</CardTitle>
              </CardHeader>
              <CardContent>
                {portfolioError ? (
                  <p className="text-sm text-muted-foreground text-center py-4">{portfolioError}</p>
                ) : positions.length === 0 ? (
                  <p className="text-sm text-muted-foreground text-center py-4">Tidak ada posisi terbuka</p>
                ) : (
                  <div className="space-y-3">
                    {positions.map((pos) => (
                      <div key={pos.id} className="p-3 rounded-lg border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/50">
                        <div className="flex justify-between items-center mb-1">
                          <span className="font-medium">{pos.symbol}</span>
                          <span className={`text-xs font-bold ${pos.side === "LONG" ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                            {pos.side}
                          </span>
                        </div>
                        <div className="text-xs text-muted-foreground space-y-1">
                          <div className="flex justify-between">
                            <span>Ukuran</span>
                            <span className="font-mono">{pos.size_coins.toFixed(4)} {pos.symbol}</span>
                          </div>
                          <div className="flex justify-between">
                            <span>Entry</span>
                            <span className="font-mono">${pos.entry_price.toLocaleString()}</span>
                          </div>
                          <div className={`flex justify-between ${pos.unrealized_pnl_usd >= 0 ? "text-green-600" : "text-red-600"}`}>
                            <span>Unrealized PnL</span>
                            <span className="font-mono">${pos.unrealized_pnl_usd.toFixed(2)}</span>
                          </div>
                          <div className="flex justify-between">
                            <span>Margin</span>
                            <span className="font-mono">${pos.margin_locked_usd.toFixed(2)}</span>
                          </div>
                        </div>
                        <Button
                          variant="outline"
                          size="sm"
                          className="mt-3 w-full"
                          onClick={() => handleClosePosition(pos.id)}
                        >
                          Tutup Posisi (Paper)
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </div>

        {/* Market Data Table */}
        <Card>
          <CardHeader>
            <CardTitle>Data Pasar Langsung (Shared Ingestor)</CardTitle>
          </CardHeader>
          <CardContent>
            {marketError && (
              <div className="mb-3 p-3 rounded-md border border-orange-200 bg-orange-50 text-orange-800 text-sm">
                {marketError}
              </div>
            )}
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-gray-200 dark:border-gray-700">
                    <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Simbol</th>
                    <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Harga Mark</th>
                    <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Funding/h</th>
                    <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">OI (USD)</th>
                    <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Imbalance</th>
                    <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Rezim 1h</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                  {markets.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-4 text-center text-sm text-muted-foreground">
                        Tidak ada snapshot pasar (tidak ada data dummy yang ditampilkan).
                      </td>
                    </tr>
                  ) : (
                    markets.map((m) => (
                      <tr key={m.symbol} className="hover:bg-gray-50 dark:hover:bg-gray-800/50">
                        <td className="py-3 font-medium">{m.symbol}</td>
                        <td className="text-right py-3 font-mono">${m.mark_price.toLocaleString(undefined, { minimumFractionDigits: 2 })}</td>
                        <td className="text-right py-3 font-mono">{m.funding_rate_hourly.toFixed(6)}</td>
                        <td className="text-right py-3 font-mono">${m.open_interest_usd.toLocaleString()}</td>
                        <td className="text-right py-3 font-mono">{m.imbalance_ratio?.toFixed(2) ?? "—"}</td>
                        <td className="py-3">{regimeBadge(m.regime_1h)}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
