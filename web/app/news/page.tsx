"use client";

import { useDataRefresh } from "@/lib/use-data-refresh";
import { useCallback, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { apiErrorDetail, apiNewsLatest, type NewsResponse } from "@/lib/api";

const TAGS = ["ALL", "BTC", "ETH", "SOL", "DERIVATIVES", "MACRO", "REGULATION", "DEFI", "WHALES"] as const;

export default function NewsPage() {
  const [tag, setTag] = useState<string>("ALL");
  const [query, setQuery] = useState("");
  const [data, setData] = useState<NewsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadNews = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiNewsLatest({
        tag,
        q: query.trim() || undefined,
        limit: 50,
      });
      setData(res);
      setError("");
    } catch (err: unknown) {
      setError(apiErrorDetail(err) || "Gagal memuat berita kripto & makro live.");
    } finally {
      setLoading(false);
    }
  }, [tag, query]);

  useDataRefresh(loadNews);

  const items = data?.items || [];
  const sources = data?.sources_status || [];

  const sentimentStyle = (s: string) => {
    if (s === "BULLISH") return "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40";
    if (s === "BEARISH") return "bg-red-950/70 text-red-300 border border-red-500/40";
    return "bg-[#141a24] text-[#9fb0c7] border border-[#243042]";
  };

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Header Bar */}
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              CRYPTO &amp; MACRO LIVE NEWS WIRE
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Feed RSS publik real-time (CoinDesk, Cointelegraph, Decrypt, The Block) — nol berita palsu, status sumber dilaporkan jujur.
            </div>
          </div>
          <div className="flex items-center gap-2">
            {data?.fetched_at_utc && (
              <span className="text-[10px] text-[#697991] tabular-nums">
                SYNC {data.fetched_at_utc.slice(11, 19)} UTC {data.cached ? "(CACHE)" : ""}
              </span>
            )}
            <Button variant="outline" size="sm" onClick={loadNews} disabled={loading}>
              {loading ? "LOADING…" : "REFRESH"}
            </Button>
          </div>
        </div>

        {/* Source Health Bar */}
        {sources.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 font-mono text-[10px]">
            <span className="text-[#7c8da6]">SOURCES:</span>
            {sources.map((s) => (
              <span
                key={s.source}
                title={s.error || "OK"}
                className={`px-2 py-0.5 border ${
                  s.status === "ok"
                    ? "bg-emerald-950/50 border-emerald-500/40 text-emerald-300"
                    : "bg-red-950/50 border-red-500/40 text-red-300"
                }`}
              >
                {s.source}: {s.status === "ok" ? `OK (${s.count})` : `ERR`}
              </span>
            ))}
          </div>
        )}

        {/* Filter & Search Bar */}
        <div className="terminal-panel p-2.5 flex flex-wrap items-center justify-between gap-2 font-mono text-xs">
          <div className="flex flex-wrap items-center gap-1">
            {TAGS.map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => setTag(t)}
                className={`px-2 py-1 text-[10px] font-bold border transition-colors ${
                  tag === t
                    ? "bg-amber-500 text-[#05070a] border-amber-400"
                    : "bg-[#0c1118] text-[#9fb0c7] border-[#243042] hover:text-[#e6edf3]"
                }`}
              >
                {t}
              </button>
            ))}
          </div>
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Cari berita (ETF, Fed, BTC…)"
            className="h-8 w-64 px-2.5 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3] placeholder:text-[#55647a] focus:outline-none focus:border-amber-500"
          />
        </div>

        {error && (
          <div className="p-2.5 border border-red-500/50 bg-red-950/35 text-red-300 font-mono text-xs">
            {error}
          </div>
        )}

        {data?.sentiment_note && (
          <div className="px-3 py-1.5 border border-[#1e2633] bg-[#080b10] font-mono text-[10px] text-[#7c8da6]">
            NOTE: {data.sentiment_note}
          </div>
        )}

        {/* Live News Wire List */}
        <section className="terminal-panel divide-y divide-[#141a24]">
          {loading && items.length === 0 ? (
            <div className="p-10 text-center font-mono text-xs text-[#7c8da6]">
              Mengambil berita live dari feed RSS publik…
            </div>
          ) : items.length === 0 ? (
            <div className="p-10 text-center font-mono text-xs text-[#697991]">
              Tidak ada headline yang tersedia untuk filter ini (atau seluruh feed RSS sedang tidak dapat dijangkau).
            </div>
          ) : (
            items.map((item, idx) => (
              <article
                key={`${item.source}-${item.link}-${idx}`}
                className="p-3 hover:bg-[#0e141e] transition-colors flex flex-col sm:flex-row sm:items-start justify-between gap-3"
              >
                <div className="space-y-1.5 min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
                    <span className="px-1.5 py-0.5 bg-[#141b26] border border-[#283447] text-amber-400 font-bold">
                      {item.source}
                    </span>
                    <span className="text-[#7c8da6] tabular-nums">
                      {item.published_at_utc
                        ? item.published_at_utc.replace("T", " ").slice(0, 16) + " UTC"
                        : "TIME N/A"}
                    </span>
                    <span className={`px-1.5 py-0.5 font-bold ${sentimentStyle(item.sentiment_heuristic)}`}>
                      {item.sentiment_heuristic}
                    </span>
                    {item.tags.map((tg) => (
                      <span
                        key={tg}
                        className="px-1.5 py-0.5 bg-[#090d14] border border-[#1e2633] text-cyan-300"
                      >
                        {tg}
                      </span>
                    ))}
                  </div>

                  <h2 className="text-sm font-semibold text-[#e6edf3] leading-snug">
                    {item.link ? (
                      <a
                        href={item.link}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="hover:text-amber-300 transition-colors"
                      >
                        {item.title}
                      </a>
                    ) : (
                      item.title
                    )}
                  </h2>

                  {item.summary && (
                    <p className="text-xs text-[#8b9bb4] leading-relaxed line-clamp-2">{item.summary}</p>
                  )}
                </div>

                {item.link && (
                  <a
                    href={item.link}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="shrink-0 self-start px-2.5 py-1 bg-[#111722] border border-[#2b3648] hover:border-amber-500 font-mono text-[10px] font-bold text-cyan-300"
                  >
                    READ →
                  </a>
                )}
              </article>
            ))
          )}
        </section>
      </main>

      <StatusBar />
    </div>
  );
}
