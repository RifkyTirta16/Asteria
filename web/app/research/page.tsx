"use client";

import { useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { apiResearchReports, type ResearchReport } from "@/lib/api";

export default function ResearchPage() {
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let mounted = true;
    apiResearchReports()
      .then((data) => {
        if (mounted) {
          setReport(data);
          setLoading(false);
        }
      })
      .catch((err: any) => {
        if (mounted) {
          setError(
            err?.status === 401
              ? "Silakan login untuk melihat laporan riset & Graduation Gate."
              : err?.detail || "Tidak dapat memuat laporan riset dari backend"
          );
          setLoading(false);
        }
      });
    return () => {
      mounted = false;
    };
  }, []);

  if (loading) {
    return (
      <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
        <Navbar />
        <main className="max-w-7xl mx-auto p-6">
          <div className="text-center py-20">Memuat laporan riset…</div>
        </main>
      </div>
    );
  }

  if (error || !report) {
    return (
      <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
        <Navbar />
        <main className="max-w-7xl mx-auto p-6">
          <Card>
            <CardHeader>
              <CardTitle>Laporan Riset Tidak Tersedia</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-sm">{error}</p>
              <Button onClick={() => window.location.reload()} className="mt-4">
                Coba Lagi
              </Button>
            </CardContent>
          </Card>
        </main>
      </div>
    );
  }

  const gate = report.graduation_gate;
  const checks = gate.checks || [];
  const summary = report.summary;

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
      <Navbar />
      <main className="max-w-7xl mx-auto p-6 space-y-6">
        <div>
          <h1 className="text-2xl font-bold">Research &amp; Graduation Gate Lab</h1>
          <p className="text-muted-foreground text-sm">
            Benchmark walk-forward 180+ hari (`1h+4h`) dan evaluasi objektif 6 kriteria Graduation Gate.
            Hasil Out-of-Sample negatif dilaporkan apa adanya tanpa dipoles.
          </p>
        </div>

        <div className="p-4 rounded-lg border border-orange-300 bg-orange-50 dark:bg-orange-950/30 text-orange-900 dark:text-orange-200 text-sm">
          <div className="font-semibold">{gate.verdict || "PAPER ONLY"}</div>
          <div className="mt-1 text-xs opacity-90">{report.note}</div>
        </div>

        {summary && (
          <div className="grid md:grid-cols-4 gap-4">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm font-medium">Rentang Evaluasi</CardTitle>
                <CardDescription className="text-xs">{summary.symbols.join(", ")} (1h+4h)</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold font-mono">{summary.evaluation_days ?? "—"} hari</div>
                <div className="text-xs text-muted-foreground mt-1">
                  {summary.evaluation_bars_1h ?? "—"} bar 1h • {summary.ranging_share_pct ?? "—"}% rezim ranging
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-sm font-medium">OOS `regime_filtered`</CardTitle>
                <CardDescription className="text-xs">Net Return &amp; PF (40% OOS)</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold font-mono text-red-600 dark:text-red-400">
                  {summary.regime_filtered_oos?.net_return_pct?.toFixed(2) ?? "—"}%
                </div>
                <div className="text-xs text-muted-foreground mt-1">
                  PF {summary.regime_filtered_oos?.profit_factor?.toFixed(2) ?? "—"} • MaxDD{" "}
                  {summary.regime_filtered_oos?.max_drawdown_pct?.toFixed(2) ?? "—"}% ({summary.regime_filtered_oos?.total_trades ?? 0} trade)
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-sm font-medium">OOS `baseline_legacy`</CardTitle>
                <CardDescription className="text-xs">Pembanding tanpa filter rezim</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold font-mono text-red-600 dark:text-red-400">
                  {summary.baseline_legacy_oos?.net_return_pct?.toFixed(2) ?? "—"}%
                </div>
                <div className="text-xs text-muted-foreground mt-1">
                  PF {summary.baseline_legacy_oos?.profit_factor?.toFixed(2) ?? "—"} • MaxDD{" "}
                  {summary.baseline_legacy_oos?.max_drawdown_pct?.toFixed(2) ?? "—"}% ({summary.baseline_legacy_oos?.total_trades ?? 0} trade)
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle className="text-sm font-medium">OOS Buy &amp; Hold</CardTitle>
                <CardDescription className="text-xs">Equal-weight BTC/ETH/SOL</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold font-mono text-red-600 dark:text-red-400">
                  {summary.regime_filtered_oos?.buy_and_hold_return_pct?.toFixed(2) ?? "—"}%
                </div>
                <div className="text-xs text-muted-foreground mt-1">
                  Live execution: TERKUNCI (Paper Only)
                </div>
              </CardContent>
            </Card>
          </div>
        )}

        <Card>
          <CardHeader>
            <CardTitle>
              Graduation Gate Status ({gate.passed} / {gate.total} lulus)
            </CardTitle>
            <CardDescription>
              Sistem dikunci keras di mode Paper Trading (`LIVE_EXECUTION_HARD_DISABLED = True`) sampai seluruh 6 kriteria lulus secara objektif.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {checks.length === 0 ? (
              <p className="text-sm text-muted-foreground">Tidak ada data evaluasi check.</p>
            ) : (
              checks.map((c) => (
                <div key={c.name} className="py-3 border-b border-gray-100 dark:border-gray-800 last:border-0">
                  <div className="flex items-center justify-between text-sm">
                    <span className="font-medium">{c.name}</span>
                    <span
                      className={`font-mono text-xs font-bold px-2 py-0.5 rounded ${
                        c.passed
                          ? "bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400"
                          : "bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-400"
                      }`}
                    >
                      {c.passed ? "LULUS" : "GAGAL"}
                    </span>
                  </div>
                  <div className="mt-1 flex flex-wrap gap-4 text-xs font-mono text-muted-foreground">
                    <span>Aktual: {c.actual}</span>
                    <span>Syarat: {c.threshold}</span>
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">{c.detail}</div>
                </div>
              ))
            )}
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
