"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import {
  apiMarketsScreener,
  apiWatchlistList,
  apiWatchlistAdd,
  apiWatchlistRemove,
  type ScreenerItem,
  type ScreenerResponse,
} from "@/lib/api";

type SortKey = "volume" | "oi" | "funding" | "change" | "premium" | "price" | "symbol";

function fmtPrice(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  if (val >= 1000) return "$" + val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (val >= 1) return "$" + val.toLocaleString(undefined, { minimumFractionDigits: 3, maximumFractionDigits: 4 });
  return "$" + val.toFixed(5);
}

function fmtCompactUsd(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const abs = Math.abs(val);
  const sign = val < 0 ? "-" : "";
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${abs.toFixed(0)}`;
}

function HighlightCard({
  title,
  items,
  metric,
  accent,
}: {
  title: string;
  items: ScreenerItem[];
  metric: "change" | "funding";
  accent: string;
}) {
  return (
    <section className="terminal-panel flex flex-col">
      <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
        <span>{title}</span>
        <span className="text-[10px] text-[#7c8da6]">LIQUID &ge; $500K VOL</span>
      </div>
      <div className="p-2 space-y-1 font-mono text-[11px] tabular-nums">
        {items.length === 0 ? (
          <div className="py-3 text-center text-[#697991]">Tidak ada data</div>
        ) : (
          items.map((it) => {
            const val = metric === "change" ? it.change_24h_pct : it.funding_rate_annualized_pct;
            return (
              <Link
                key={it.symbol}
                href={`/terminal?symbol=${encodeURIComponent(it.symbol)}`}
                className="flex items-center justify-between px-2 py-1 bg-[#070a0f] border border-[#141a24] hover:border-amber-500/60 transition-colors"
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span className="font-bold text-[#e6edf3]">{it.symbol}</span>
                  <span className="text-[10px] text-[#7c8da6]">{fmtPrice(it.mark_price)}</span>
                </div>
                <span className={`font-bold ${accent}`}>
                  {val !== null && val !== undefined
                    ? `${val >= 0 ? "+" : ""}${val.toFixed(metric === "change" ? 2 : 1)}%`
                    : "—"}
                </span>
              </Link>
            );
          })
        )}
      </div>
    </section>
  );
}

export default function ScreenerPage() {
  const [data, setData] = useState<ScreenerResponse | null>(null);
  const [query, setQuery] = useState("");
  const [sortBy, setSortBy] = useState<SortKey>("volume");
  const [order, setOrder] = useState<"desc" | "asc">("desc");
  const [limit, setLimit] = useState(100);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [watchedSet, setWatchedSet] = useState<Set<string>>(new Set());

  const loadWatchlist = useCallback(async () => {
    try {
      const res = await apiWatchlistList();
      setWatchedSet(new Set((res.items || []).map((i) => i.symbol.toUpperCase())));
    } catch {
      // unauthenticated — keep empty set
    }
  }, []);

  const toggleWatch = async (symbol: string) => {
    const sym = symbol.toUpperCase();
    try {
      if (watchedSet.has(sym)) {
        await apiWatchlistRemove(sym);
        setWatchedSet((prev) => {
          const next = new Set(prev);
          next.delete(sym);
          return next;
        });
      } else {
        await apiWatchlistAdd(sym);
        setWatchedSet((prev) => new Set(prev).add(sym));
      }
    } catch {
      setError("Login diperlukan untuk menyimpan simbol ke Watchlist.");
    }
  };

  const loadScreener = useCallback(async () => {
    try {
      const res = await apiMarketsScreener({
        q: query.trim() || undefined,
        sort: sortBy,
        order,
        limit,
      });
      setData(res);
      setError("");
    } catch (err: any) {
      setError(err?.detail || "Gagal memuat screener Hyperliquid.");
    } finally {
      setLoading(false);
    }
  }, [query, sortBy, order, limit]);

  useEffect(() => {
    loadScreener();
    loadWatchlist();
    const id = setInterval(loadScreener, 20000);
    return () => clearInterval(id);
  }, [loadScreener, loadWatchlist]);

  const toggleSort = (key: SortKey) => {
    if (sortBy === key) {
      setOrder((o) => (o === "desc" ? "asc" : "desc"));
    } else {
      setSortBy(key);
      setOrder(key === "symbol" ? "asc" : "desc");
    }
  };

  const sortIndicator = (key: SortKey) =>
    sortBy === key ? (order === "desc" ? " ▼" : " ▲") : "";

  const totals = data?.totals;
  const highlights = data?.highlights;
  const items = data?.items || [];

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Top Universe Strip */}
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono tabular-nums">
          <div className="flex flex-wrap items-center gap-4 text-xs">
            <span className="text-amber-400 font-bold tracking-widest">
              HYPERLIQUID FULL PERPETUALS SCREENER
            </span>
            <span className="text-[#7c8da6]">
              CONTRACTS: <strong className="text-cyan-300">{data?.universe_count ?? "—"}</strong>
            </span>
            <span className="text-[#7c8da6]">
              TOTAL OI: <strong className="text-[#e6edf3]">{fmtCompactUsd(totals?.total_oi_usd)}</strong>
            </span>
            <span className="text-[#7c8da6]">
              24H VOL: <strong className="text-[#e6edf3]">{fmtCompactUsd(totals?.total_volume_24h_usd)}</strong>
            </span>
            <span className="text-[#7c8da6]">
              BREADTH:{" "}
              <strong className="text-emerald-400">{totals?.gainers_count ?? 0}▲</strong> /{" "}
              <strong className="text-red-400">{totals?.losers_count ?? 0}▼</strong>
            </span>
            <span className="text-[#7c8da6]">
              FUNDING:{" "}
              <strong className="text-emerald-400">+{totals?.positive_funding_count ?? 0}</strong> /{" "}
              <strong className="text-red-400">-{totals?.negative_funding_count ?? 0}</strong>
            </span>
          </div>
          <div className="flex items-center gap-2">
            {data && (
              <span className="text-[10px] text-[#697991]">
                {data.cached ? "20s CACHE" : "LIVE FETCH"}
              </span>
            )}
            <Button variant="outline" size="sm" onClick={loadScreener}>
              REFRESH
            </Button>
          </div>
        </div>

        {error && (
          <div className="p-2.5 border border-red-500/50 bg-red-950/35 text-red-300 font-mono text-xs">
            {error}
          </div>
        )}

        {/* 4 Highlight Strips */}
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3">
          <HighlightCard
            title="TOP GAINERS (24H)"
            items={highlights?.top_gainers || []}
            metric="change"
            accent="text-emerald-400"
          />
          <HighlightCard
            title="TOP LOSERS (24H)"
            items={highlights?.top_losers || []}
            metric="change"
            accent="text-red-400"
          />
          <HighlightCard
            title="HIGHEST +FUNDING APR"
            items={highlights?.top_funding_pos || []}
            metric="funding"
            accent="text-amber-400"
          />
          <HighlightCard
            title="MOST NEGATIVE FUNDING"
            items={highlights?.top_funding_neg || []}
            metric="funding"
            accent="text-cyan-300"
          />
        </div>

        {/* Filter & Sort Controls */}
        <div className="terminal-panel p-2.5 flex flex-wrap items-center justify-between gap-2 font-mono text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter ticker (BTC, HYPE, DOGE…)"
              className="h-8 w-64 px-2.5 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3] placeholder:text-[#55647a] focus:outline-none focus:border-amber-500"
            />
            <div className="flex flex-wrap items-center gap-1">
              {(
                [
                  { k: "volume", label: "VOL 24H" },
                  { k: "oi", label: "OPEN INT" },
                  { k: "change", label: "24H %" },
                  { k: "funding", label: "FUND APR" },
                  { k: "premium", label: "PREMIUM" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.k}
                  type="button"
                  onClick={() => toggleSort(tab.k)}
                  className={`px-2 py-1 text-[10px] font-bold border transition-colors ${
                    sortBy === tab.k
                      ? "bg-amber-500 text-[#05070a] border-amber-400"
                      : "bg-[#0c1118] text-[#9fb0c7] border-[#243042] hover:text-[#e6edf3]"
                  }`}
                >
                  {tab.label}
                  {sortIndicator(tab.k)}
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2 text-[11px] text-[#8b9bb4]">
            <span>
              Menampilkan <strong className="text-[#e6edf3]">{items.length}</strong> dari{" "}
              {data?.filtered_count ?? 0} kontrak
            </span>
            <select
              value={limit}
              onChange={(e) => setLimit(Number(e.target.value))}
              className="h-7 px-2 bg-[#06090e] border border-[#243042] text-[11px] text-[#e6edf3]"
            >
              <option value={50}>TOP 50</option>
              <option value={100}>TOP 100</option>
              <option value={250}>ALL (250)</option>
            </select>
          </div>
        </div>

        {/* Full Universe Institutional Table */}
        <section className="terminal-panel">
          <div className="overflow-x-auto font-mono text-xs tabular-nums">
            <table className="w-full">
              <thead>
                <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                  <th
                    className="text-left px-3 py-2 cursor-pointer hover:text-amber-400"
                    onClick={() => toggleSort("symbol")}
                  >
                    CONTRACT{sortIndicator("symbol")}
                  </th>
                  <th
                    className="text-right px-2 py-2 cursor-pointer hover:text-amber-400"
                    onClick={() => toggleSort("price")}
                  >
                    MARK{sortIndicator("price")}
                  </th>
                  <th
                    className="text-right px-2 py-2 cursor-pointer hover:text-amber-400"
                    onClick={() => toggleSort("change")}
                  >
                    24H CHG{sortIndicator("change")}
                  </th>
                  <th
                    className="text-right px-2 py-2 cursor-pointer hover:text-amber-400"
                    onClick={() => toggleSort("funding")}
                  >
                    FUND APR{sortIndicator("funding")}
                  </th>
                  <th
                    className="text-right px-2 py-2 cursor-pointer hover:text-amber-400"
                    onClick={() => toggleSort("premium")}
                  >
                    PREMIUM{sortIndicator("premium")}
                  </th>
                  <th
                    className="text-right px-2 py-2 cursor-pointer hover:text-amber-400"
                    onClick={() => toggleSort("oi")}
                  >
                    OPEN INTEREST{sortIndicator("oi")}
                  </th>
                  <th
                    className="text-right px-2 py-2 cursor-pointer hover:text-amber-400"
                    onClick={() => toggleSort("volume")}
                  >
                    24H VOLUME{sortIndicator("volume")}
                  </th>
                  <th className="text-center px-2 py-2">MAX LEV</th>
                  <th className="text-right px-3 py-2">TERMINAL</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#141a24]">
                {loading && items.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="px-3 py-8 text-center text-[#697991]">
                      Memuat seluruh universe Hyperliquid perpetuals…
                    </td>
                  </tr>
                ) : items.length === 0 ? (
                  <tr>
                    <td colSpan={9} className="px-3 py-8 text-center text-[#697991]">
                      Tidak ada kontrak yang cocok dengan filter &ldquo;{query}&rdquo;.
                    </td>
                  </tr>
                ) : (
                  items.map((r) => {
                    const chg = r.change_24h_pct;
                    const apr = r.funding_rate_annualized_pct;
                    const prem = r.premium_bps;
                    return (
                      <tr key={r.symbol} className="hover:bg-[#111722] transition-colors">
                        <td className="px-3 py-2 font-bold">
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => toggleWatch(r.symbol)}
                              title={watchedSet.has(r.symbol) ? "Hapus dari Watchlist" : "Simpan ke Watchlist"}
                              className={`text-sm leading-none ${
                                watchedSet.has(r.symbol)
                                  ? "text-amber-400"
                                  : "text-[#4b5b73] hover:text-amber-300"
                              }`}
                            >
                              {watchedSet.has(r.symbol) ? "★" : "☆"}
                            </button>
                            <Link
                              href={`/terminal?symbol=${encodeURIComponent(r.symbol)}`}
                              className="text-amber-400 hover:text-amber-300"
                            >
                              {r.symbol}-PERP
                            </Link>
                          </div>
                        </td>
                        <td className="px-2 py-2 text-right text-cyan-300 font-semibold">
                          {fmtPrice(r.mark_price)}
                        </td>
                        <td
                          className={`px-2 py-2 text-right font-bold ${
                            chg === null
                              ? "text-[#697991]"
                              : chg >= 0
                                ? "text-emerald-400"
                                : "text-red-400"
                          }`}
                        >
                          {chg !== null ? `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%` : "—"}
                        </td>
                        <td
                          className={`px-2 py-2 text-right font-semibold ${
                            apr >= 0 ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {apr >= 0 ? "+" : ""}
                          {apr.toFixed(1)}%
                        </td>
                        <td
                          className={`px-2 py-2 text-right ${
                            prem === null
                              ? "text-[#697991]"
                              : prem >= 0
                                ? "text-emerald-300/90"
                                : "text-red-300/90"
                          }`}
                        >
                          {prem !== null ? `${prem >= 0 ? "+" : ""}${prem.toFixed(1)} bps` : "—"}
                        </td>
                        <td className="px-2 py-2 text-right text-[#cbd5e1]">
                          {fmtCompactUsd(r.open_interest_usd)}
                        </td>
                        <td className="px-2 py-2 text-right text-[#e6edf3]">
                          {fmtCompactUsd(r.volume_24h_usd)}
                        </td>
                        <td className="px-2 py-2 text-center">
                          <span className="px-1.5 py-0.5 bg-[#141a24] border border-[#243042] text-[10px] text-[#a7b7ce]">
                            {r.max_leverage ? `${r.max_leverage}x` : "—"}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-right">
                          <Link
                            href={`/terminal?symbol=${encodeURIComponent(r.symbol)}`}
                            className="px-2 py-0.5 bg-[#111722] border border-[#2b3648] hover:border-amber-500 text-[10px] text-cyan-300 font-bold"
                          >
                            CHART →
                          </Link>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>
      </main>

      <StatusBar />
    </div>
  );
}
