"use client";

import { useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { apiWhalesLatest } from "@/lib/api";

interface Whale {
  address: string;
  label: string;
  wallet_type: string;
  account_value_usd: number;
  total_notional_usd: number;
  underwater_long_pct: number;
  underwater_short_pct: number;
  signal_quality: string;
}

export default function WhalesPage() {
  const [whales, setWhales] = useState<Whale[]>([]);
  const [loading, setLoading] = useState(true);
  const [note, setNote] = useState("");

  useEffect(() => {
    let mounted = true;
    apiWhalesLatest(50)
      .then((data) => {
        if (mounted) {
          setNote(data.note || "");
          const whalesData = data.whales || [];
          if (whalesData.length > 0) {
            setWhales(
              whalesData.map((w: any) => ({
                address: w.address,
                label: w.label || w.wallet,
                wallet_type: w.wallet_type,
                account_value_usd: w.account_value_usd,
                total_notional_usd: w.total_notional_usd,
                underwater_long_pct: w.underwater_long_pct,
                underwater_short_pct: w.underwater_short_pct,
                signal_quality: w.signal_quality,
              }))
            );
          }
          setLoading(false);
        }
      })
      .catch(() => {
        if (mounted) {
          setNote("Tidak dapat menghubungi backend whale data");
          setLoading(false);
        }
      });
    return () => {
      mounted = false;
    };
  }, []);

  const totalTVL = whales.reduce((s, w) => s + w.account_value_usd, 0);
  const bagholderCount = whales.filter((w) => w.underwater_long_pct > 50 || w.underwater_short_pct > 50).length;

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
      <Navbar />
      <main className="max-w-7xl mx-auto p-6">
        <div className="flex items-center justify-between mb-6">
          <div>
            <h1 className="text-2xl font-bold">Whale & On-Chain Radar</h1>
            <p className="text-muted-foreground text-sm">
              Pantau posisi whale, delta notional, dan indikator kesehatan posisi.
              Posisi underwater (bagholder) dapat menyalahi sinyal whale.
            </p>
          </div>
          <Button variant="outline" size="sm" onClick={() => window.location.reload()}>
            Refresh
          </Button>
        </div>

        {note && (
          <div className="mb-4 p-3 rounded-md border border-orange-200 bg-orange-50 text-orange-800 text-sm">
            {note}
          </div>
        )}

        <div className="grid md:grid-cols-3 gap-6 mb-8">
          <Card>
            <CardHeader>
              <CardTitle className="text-sm font-medium">Total Whale TVL</CardTitle>
              <CardDescription className="text-xs">Gabungan semua wallet terklasifikasi</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="text-3xl font-bold">${(totalTVL / 1e6).toFixed(1)}M</div>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-sm font-medium">Wallet Terlacak</CardTitle>
              <CardDescription className="text-xs">Jumlah whale snapshot</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="text-3xl font-bold">{whales.length}</div>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-sm font-medium">Bagholder Alert</CardTitle>
              <CardDescription className="text-xs">Wallet dengan posisi nyangkut &gt;50%</CardDescription>
            </CardHeader>
            <CardContent>
              <div className={`text-3xl font-bold ${bagholderCount > 0 ? "text-orange-500 dark:text-orange-400" : "text-green-600 dark:text-green-400"}`}>
                {bagholderCount}
              </div>
            </CardContent>
          </Card>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Whale Position Snapshots</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-gray-200 dark:border-gray-700">
                    <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Address</th>
                    <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Label</th>
                    <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Tipe</th>
                    <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Nilai Akun</th>
                    <th className="text-right pb-3 text-gray-500 dark:text-gray-400 font-medium">Notional</th>
                    <th className="text-center pb-3 text-gray-500 dark:text-gray-400 font-medium">Underwater Long</th>
                    <th className="text-center pb-3 text-gray-500 dark:text-gray-400 font-medium">Kualitas Sinyal</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                  {loading ? (
                    <tr>
                      <td colSpan={7} className="pb-4 text-center text-sm text-muted-foreground">
                        Memuat data whale…
                      </td>
                    </tr>
                  ) : whales.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="pb-4 text-center text-sm text-muted-foreground">
                        Tidak ada data whale (jalankan market ingestor untuk menyediakan snapshot).
                      </td>
                    </tr>
                  ) : (
                    whales.map((w) => (
                      <tr key={w.address} className="hover:bg-gray-50 dark:hover:bg-gray-800/50">
                        <td className="pb-3 font-mono text-xs">{w.address}</td>
                        <td className="pb-3 font-medium">{w.label}</td>
                        <td className="pb-3 text-xs capitalize">{w.wallet_type.replace("_", " ")}</td>
                        <td className="text-right pb-3 font-mono">${w.account_value_usd.toLocaleString()}</td>
                        <td className="text-right pb-3 font-mono">${w.total_notional_usd.toLocaleString()}</td>
                        <td className="text-center pb-3 font-mono">{w.underwater_long_pct}%</td>
                        <td className="text-center pb-3">
                          <span className={`px-2 py-1 rounded text-xs font-medium ${
                            w.signal_quality === "high"
                              ? "bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400"
                              : w.signal_quality === "neutral"
                                ? "bg-gray-100 text-gray-800 dark:bg-gray-800/30 dark:text-gray-400"
                                : "bg-orange-100 text-orange-800 dark:bg-orange-900/30 dark:text-orange-400"
                          }`}>
                            {w.signal_quality}
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
