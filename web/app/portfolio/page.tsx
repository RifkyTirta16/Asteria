"use client";

import { useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  apiPortfolio,
  apiPortfolioReset,
  apiClosePosition,
  type ClosedTrade,
  type PaperPosition,
} from "@/lib/api";

export default function PortfolioPage() {
  const [portfolio, setPortfolio] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let mounted = true;
    apiPortfolio()
      .then((data) => {
        if (mounted) {
          setPortfolio(data);
          setLoading(false);
        }
      })
      .catch(() => {
        if (mounted) {
          setError("Tidak dapat memuat portofolio dari backend");
          setLoading(false);
        }
      });
    return () => {
      mounted = false;
    };
  }, []);

  const handleReset = async () => {
    if (!window.confirm("Reset simulasi paper trading ke modal awal? Tindakan ini akan membuang semua posisi dan riwayat trade.")) return;
    try {
      await apiPortfolioReset();
      window.location.reload();
    } catch {
      alert("Gagal mereset simulasi paper");
    }
  };

  const handleClosePosition = async (positionId: number) => {
    try {
      await apiClosePosition(positionId);
      const refreshed = await apiPortfolio();
      setPortfolio(refreshed);
    } catch (err: any) {
      alert(err?.detail || "Gagal menutup posisi paper");
    }
  };

  const handleExportCsv = () => {
    const tradesList: ClosedTrade[] = portfolio?.recent_trades || [];
    if (tradesList.length === 0) return;
    const header = "symbol,side,realized_pnl_usd,total_fee_usd,close_reason,closed_at_utc";
    const rows = tradesList.map((t) =>
      [t.symbol, t.side, t.realized_pnl_usd, t.total_fee_usd, t.close_reason, t.closed_at_utc].join(",")
    );
    const blob = new Blob([[header, ...rows].join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "asteria_paper_trades.csv";
    link.click();
    URL.revokeObjectURL(url);
  };

  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
        <Navbar />
        <main className="max-w-7xl mx-auto p-6">
          <div className="text-center py-20">Memuat portofolio…</div>
        </main>
      </div>
    );
  }

  if (error || !portfolio) {
    return (
      <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
        <Navbar />
        <main className="max-w-7xl mx-auto p-6">
          <Card>
            <CardHeader>
              <CardTitle>Portfolio Tidak Tersedia</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-sm">{error}</p>
              <Button onClick={() => window.location.reload()} className="mt-4">Coba Lagi</Button>
            </CardContent>
          </Card>
        </main>
      </div>
    );
  }

  const positions: PaperPosition[] = portfolio.positions || [];
  const trades: ClosedTrade[] = portfolio.recent_trades || [];
  const unrealized = positions.reduce((s, p) => s + p.unrealized_pnl_usd, 0);
  const totalEquity = portfolio.equity_usd ?? portfolio.cash_balance;
  const dailyPnL = totalEquity - portfolio.initial_equity;
  const riskCfg = portfolio.risk_config || {};

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
      <Navbar />
      <main className="max-w-7xl mx-auto p-6">
        <div className="mb-6 flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-bold">Paper Portfolio</h1>
            <p className="text-muted-foreground text-sm">
              Simulasi isolated margin. Semua data adalah paper trading — tidak ada uang asli.
            </p>
          </div>
          <Button variant="outline" size="sm" onClick={handleReset}>
            Reset Simulasi Paper
          </Button>
        </div>

        {/* Overview Cards */}
        <div className="grid md:grid-cols-4 gap-6 mb-8">
          <Card>
            <CardHeader>
              <CardTitle className="text-sm font-medium">Ekuitas Total</CardTitle>
              <CardDescription className="text-xs">Saldo kas + unrealized PnL</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold">${totalEquity.toLocaleString(undefined, { minimumFractionDigits: 2 })}</div>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-sm font-medium">Unrealized PnL</CardTitle>
              <CardDescription className="text-xs">Posisi terbuka</CardDescription>
            </CardHeader>
            <CardContent>
              <div className={`text-2xl font-bold ${unrealized >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                ${unrealized >= 0 ? "+" : ""}${unrealized.toLocaleString(undefined, { minimumFractionDigits: 2 })}
              </div>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-sm font-medium">PnL Harian</CardTitle>
              <CardDescription className="text-xs">Realized + funding hari ini</CardDescription>
            </CardHeader>
            <CardContent>
              <div className={`text-2xl font-bold ${dailyPnL >= 0 ? "text-green-600 dark:text-green-400" : "text-red-600 dark:text-red-400"}`}>
                ${dailyPnL >= 0 ? "+" : ""}${dailyPnL.toLocaleString(undefined, { minimumFractionDigits: 2 })}
              </div>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-sm font-medium">Kill-Switch Harian</CardTitle>
              <CardDescription className="text-xs">5% dari peak ekuitas</CardDescription>
            </CardHeader>
            <CardContent>
              <div className={`text-2xl font-bold ${portfolio.kill_switch_active ? "text-red-600 dark:text-red-400" : "text-green-600 dark:text-green-400"}`}>
                {portfolio.kill_switch_active ? "AKTIF" : "AMAN"}
              </div>
            </CardContent>
          </Card>
        </div>

        <div className="grid lg:grid-cols-2 gap-6">
          <Card>
            <CardHeader>
              <CardTitle>Posisi Terbuka</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-gray-200 dark:border-gray-700">
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Simbol</th>
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Sisi</th>
                      <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Ukuran</th>
                      <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Entry</th>
                      <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Unrealized PnL</th>
                      <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Margin</th>
                      <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Aksi</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                    {positions.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="pb-4 text-center text-sm text-muted-foreground">Tidak ada posisi terbuka</td>
                      </tr>
                    ) : (
                      positions.map((p) => (
                        <tr key={p.id} className="hover:bg-gray-50 dark:hover:bg-gray-800/50">
                          <td className="py-3 font-medium">{p.symbol}</td>
                          <td className="py-3">{p.side}</td>
                          <td className="text-right py-3 font-mono">{p.size_coins.toFixed(4)} {p.symbol}</td>
                          <td className="text-right py-3 font-mono">${p.entry_price.toLocaleString()}</td>
                          <td className={`text-right py-3 font-mono ${p.unrealized_pnl_usd >= 0 ? "text-green-600" : "text-red-600"}`}>
                            ${p.unrealized_pnl_usd >= 0 ? "+" : ""}${p.unrealized_pnl_usd.toLocaleString(undefined, { minimumFractionDigits: 2 })}
                          </td>
                          <td className="text-right py-3 font-mono">${p.margin_locked_usd.toFixed(2)}</td>
                          <td className="text-right py-3">
                            <Button variant="outline" size="sm" onClick={() => handleClosePosition(p.id)}>
                              Tutup
                            </Button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Riwayat Trade Tertutup</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-gray-200 dark:border-gray-700">
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Simbol</th>
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Sisi</th>
                      <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Realized PnL</th>
                      <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Fee</th>
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Alasan Tutup</th>
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Waktu</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                    {trades.length === 0 ? (
                      <tr>
                        <td colSpan={6} className="pb-4 text-center text-sm text-muted-foreground">Belum ada trade tertutup</td>
                      </tr>
                    ) : (
                      trades.map((t) => (
                        <tr key={`${t.symbol}-${t.closed_at_utc}`} className="hover:bg-gray-50 dark:hover:bg-gray-800/50">
                          <td className="pb-3 font-medium">{t.symbol}</td>
                          <td className="pb-3">{t.side}</td>
                          <td className={`text-right pb-3 font-mono ${t.realized_pnl_usd >= 0 ? "text-green-600" : "text-red-600"}`}>
                            ${t.realized_pnl_usd >= 0 ? "+" : ""}${t.realized_pnl_usd.toLocaleString(undefined, { minimumFractionDigits: 2 })}
                          </td>
                          <td className="text-right pb-3 font-mono">-${t.total_fee_usd.toFixed(2)}</td>
                          <td className="pb-3 text-xs text-muted-foreground">{t.close_reason}</td>
                          <td className="pb-3 text-xs text-muted-foreground font-mono">{t.closed_at_utc}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
              <div className="mt-4 flex justify-end">
                <Button variant="outline" size="sm" onClick={handleExportCsv} disabled={trades.length === 0}>
                  Ekspor CSV
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Pengaturan Risiko Akun</CardTitle>
              <CardDescription className="text-xs">Koridor aman dipatuhi oleh server — user tidak dapat melemahkan aturan.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="p-4 rounded-lg border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/50">
                <div className="flex justify-between text-sm mb-2">
                  <span>Max Risiko per Trade</span>
                  <span className="font-mono">{((riskCfg.max_risk_per_trade_pct ?? 0.02) * 100).toFixed(2)}% ekuitas (cap ≤ 2.00%)</span>
                </div>
                <div className="flex justify-between text-sm mb-2">
                  <span>Leverage Cap</span>
                  <span className="font-mono">{(riskCfg.max_leverage ?? 10.0).toFixed(1)}x (cap ≤ 10.0x)</span>
                </div>
                <div className="flex justify-between text-sm mb-2">
                  <span>Min Risk:Reward</span>
                  <span className="font-mono">{(riskCfg.min_risk_reward ?? 2.0).toFixed(1)} (min ≥ 2.0)</span>
                </div>
                <div className="flex justify-between text-sm mb-2">
                  <span>Stop Loss Wajib</span>
                  <span className="font-mono text-green-600">✓ Aktif</span>
                </div>
                <div className="flex justify-between text-sm">
                  <span>Daily Drawdown Kill-Switch</span>
                  <span className={`font-mono ${portfolio.kill_switch_active ? "text-red-600" : "text-green-600"}`}>
                    {portfolio.kill_switch_active ? "⚠️ AKTIF (5%)" : "✓ Aktif (5%)"}
                  </span>
                </div>
              </div>
              <div className="mt-4 text-xs text-muted-foreground">
                Nilai risiko dikoreksi otomatis oleh server ke koridor aman. Untuk mengubah parameter,
                buka halaman Pengaturan.
              </div>
            </CardContent>
          </Card>
        </div>
      </main>
    </div>
  );
}
