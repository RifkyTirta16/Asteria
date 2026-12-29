"use client";

import { useDataRefresh } from "@/lib/use-data-refresh";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, useCallback } from "react";
import {
  apiMe,
  apiLogout,
  apiMarketsOverview,
  apiAlertEventsList,
  type AuthUser,
  type OverviewMarketItem,
} from "@/lib/api";
import { broadcastSessionEnded, subscribeSessionEnded } from "@/lib/session-sync";

const DESK_TABS = [
  { href: "/dashboard", label: "DASHBOARD", key: "1", desc: "Multi-widget market, regime & whale pulse" },
  {
    href: "/mission-control",
    label: "MISSION CONTROL",
    key: "M",
    desc: "API health, DB readiness, snapshot freshness & autonomous guardrails",
  },
  {
    href: "/screener",
    label: "SCREENER",
    key: "2",
    desc: "Full Hyperliquid perpetuals universe screener (175+ contracts)",
  },
  {
    href: "/terminal",
    label: "CRYPTO",
    key: "3",
    desc: "Candlestick OHLC / Quad 2x2, L2 ladder & 1-Click Paper Copilot",
  },
  {
    href: "/derivatives",
    label: "DERIVATIVES",
    key: "4",
    desc: "Funding APR, OI, spread bps & 15m/1h/4h regime matrix",
  },
  {
    href: "/whales",
    label: "WHALES",
    key: "5",
    desc: "Classified mainnet vaults, bagholder alerts & delta feed",
  },
  {
    href: "/analytics",
    label: "ANALYTICS",
    key: "6",
    desc: "Cross-asset correlation heatmap, realized vol & beta vs BTC",
  },
  {
    href: "/news",
    label: "NEWS",
    key: "7",
    desc: "Live public crypto & macro RSS wire with category filters",
  },
  {
    href: "/alerts",
    label: "ALERTS",
    key: "A",
    desc: "Per-user Watchlist & real-time deterministic price/funding alerts",
  },
  {
    href: "/desk",
    label: "AI DESK",
    key: "8",
    desc: "2-stage Analyst -> Bear Skeptic -> Hardcoded RiskGate",
  },
  {
    href: "/arena",
    label: "ARENA",
    key: "G",
    desc: "Frozen-manifest multi-profile comparison & replay verification",
  },
  {
    href: "/research",
    label: "BACKTEST",
    key: "9",
    desc: "202.71d walk-forward benchmark & Graduation Gate",
  },
  {
    href: "/portfolio",
    label: "PORTFOLIO",
    key: "0",
    desc: "Isolated-margin paper positions, trades & kill-switch",
  },
  { href: "/settings", label: "SETTINGS", key: "-", desc: "Risk corridor & AES-256-GCM BYOK vault" },
];

export function Navbar() {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<AuthUser | null>(null);
  const [authLoaded, setAuthLoaded] = useState(false);
  const [utcNow, setUtcNow] = useState("");
  const [tickerMarkets, setTickerMarkets] = useState<OverviewMarketItem[]>([]);
  const [feed, setFeed] = useState("CHECKING");
  const [alertCount, setAlertCount] = useState<{ owner: number; count: number } | null>(null);
  const unreadAlerts = user && alertCount && alertCount.owner === user.user_id ? alertCount.count : 0;
  const [cmdOpen, setCmdOpen] = useState(false);
  const [cmdQuery, setCmdQuery] = useState("");

  useEffect(() => {
    let mounted = true;
    const expired = () => setUser(null);
    window.addEventListener("asteria-session-expired", expired);
    const unsubscribeBroadcast = subscribeSessionEnded(expired);
    apiMe()
      .then((u) => {
        if (mounted) {
          setUser(u);
          setAuthLoaded(true);
        }
      })
      .catch(() => {
        if (mounted) {
          setUser(null);
          setAuthLoaded(true);
        }
      });
    return () => {
      window.removeEventListener("asteria-session-expired", expired);
      unsubscribeBroadcast();
      mounted = false;
    };
  }, [pathname]);

  useEffect(() => {
    const tick = () => {
      const now = new Date();
      setUtcNow(now.toISOString().replace("T", " ").slice(0, 19) + " UTC");
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, []);

  const loadTicker = useCallback(async () => {
    try {
      const ov = await apiMarketsOverview();
      const markets = Object.values(ov.markets || {});
      setTickerMarkets(markets);
      setFeed(
        markets.length &&
          markets.every((m) => {
            const age = Date.now() - Date.parse(m.recorded_at_utc || "");
            return age >= -30000 && age < 90000;
          })
          ? "LIVE"
          : "STALE",
      );
    } catch {
      setFeed("OFFLINE");
    }
  }, []);

  useDataRefresh(loadTicker, 15000);

  useEffect(() => {
    if (!user) return;
    let mounted = true;
    const checkAlerts = () => {
      apiAlertEventsList(1)
        .then((res) => {
          if (mounted) setAlertCount({ owner: user.user_id, count: res.unread_count || 0 });
        })
        .catch(() => {
          // ignore transient poll failures
        });
    };
    checkAlerts();
    const id = setInterval(checkAlerts, 30000);
    window.addEventListener("asteria-alerts-updated", checkAlerts);
    return () => {
      mounted = false;
      clearInterval(id);
      window.removeEventListener("asteria-alerts-updated", checkAlerts);
    };
  }, [user, pathname]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
        setCmdQuery("");
      } else if (e.key === "Escape") {
        setCmdOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleLogout = async () => {
    try {
      await apiLogout();
    } catch {
      // ignore if already logged out
    }
    setUser(null);
    broadcastSessionEnded();
    router.push("/login");
  };

  const trimmedCmd = cmdQuery.trim();
  const filteredCommands = DESK_TABS.filter(
    (t) =>
      t.label.toLowerCase().includes(trimmedCmd.toLowerCase()) ||
      t.desc.toLowerCase().includes(trimmedCmd.toLowerCase()),
  );
  const tickerCandidate = /^[A-Za-z0-9]{1,24}$/.test(trimmedCmd) ? trimmedCmd.toUpperCase() : "";

  return (
    <>
      <header className="sticky top-0 z-50 bg-[#05070a] border-b border-[#1e2633] font-mono select-none">
        {/* Row 1: Top Command Bar */}
        <div className="flex items-center justify-between gap-3 px-3 h-9 border-b border-[#141a24] bg-[#070a0f]">
          <div className="flex items-center gap-3 min-w-0">
            <Link href="/" className="flex items-center gap-2 shrink-0">
              <span className="px-1.5 py-0.5 bg-amber-500 text-[#05070a] text-[11px] font-black tracking-widest">
                ASTERIA
              </span>
              <span className="hidden lg:inline text-[11px] text-[#8b9bb4] tracking-wider">
                CRYPTO FUTURES &amp; WHALE DESK
              </span>
            </Link>

            <button
              type="button"
              onClick={() => {
                setCmdOpen(true);
                setCmdQuery("");
              }}
              className="hidden sm:flex items-center justify-between gap-2 h-6 px-2 bg-[#0c1118] border border-[#232d3f] hover:border-amber-500/60 text-[11px] text-[#7c8da6] w-40 lg:w-56 transition-colors shrink-0"
            >
              <span className="whitespace-nowrap truncate">Jump / ticker…</span>
              <kbd className="px-1 bg-[#161e2b] text-[#a7b7ce] text-[10px] border border-[#283447] shrink-0">
                Ctrl+K
              </kbd>
            </button>

            <span
              className={`hidden lg:inline-flex text-[11px] ${feed === "LIVE" ? "text-emerald-400" : "text-amber-400"}`}
            >
              ● {feed}
            </span>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2.5 text-[11px] shrink-0">
            <span className="hidden xl:inline text-[#7c8da6] tabular-nums">{utcNow}</span>
            {authLoaded && user && (
              <>
                <Link
                  href="/settings#telegram"
                  prefetch={false}
                  className={`px-1.5 sm:px-2 py-0.5 border text-[10px] font-bold tracking-wider transition-colors ${
                    pathname === "/settings"
                      ? "bg-amber-500/20 border-amber-400 text-amber-300"
                      : "bg-[#111722] border-[#243042] text-[#8b9bb4] hover:border-amber-500/60"
                  }`}
                >
                  <span className="sm:hidden">TG</span>
                  <span className="hidden sm:inline">TELEGRAM</span>
                </Link>
                <Link
                  href="/alerts"
                  className={`px-1.5 sm:px-2 py-0.5 border text-[10px] font-bold tracking-wider transition-colors ${
                    unreadAlerts > 0
                      ? "bg-amber-500/20 border-amber-400 text-amber-300"
                      : "bg-[#111722] border-[#243042] text-[#8b9bb4] hover:border-amber-500/60"
                  }`}
                >
                  ALERTS{unreadAlerts > 0 ? ` (${unreadAlerts})` : ""}
                </Link>
              </>
            )}
            <span className="px-1.5 sm:px-2 py-0.5 bg-red-950/70 border border-red-500/50 text-red-400 text-[10px] font-bold tracking-wider sm:tracking-widest whitespace-nowrap">
              <span className="sm:hidden">PAPER</span>
              <span className="hidden sm:inline">PAPER ONLY</span>
            </span>

            {authLoaded && user ? (
              <div className="flex items-center gap-2">
                <span className="hidden sm:inline text-[#a7b7ce] max-w-[160px] truncate">{user.email}</span>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="px-2 py-0.5 bg-[#161e2b] border border-red-500/40 text-red-300 hover:bg-red-950/50 text-[10px] font-bold uppercase tracking-wider"
                >
                  LOGOUT
                </button>
              </div>
            ) : (
              <div className="flex items-center gap-1.5">
                <Link
                  href="/login"
                  className="px-2 py-0.5 bg-[#111722] border border-[#2b3648] text-[#d8e1ec] hover:border-amber-500 text-[10px] font-bold uppercase tracking-wider"
                >
                  LOGIN
                </Link>
                <Link
                  href="/register"
                  className="px-2 py-0.5 bg-amber-500 text-[#05070a] hover:bg-amber-400 text-[10px] font-bold uppercase tracking-wider"
                >
                  REGISTER
                </Link>
              </div>
            )}
          </div>
        </div>

        {/* Row 2: Horizontal Desk Tab Bar */}
        <nav className="flex items-center overflow-x-auto bg-[#090c12] border-b border-[#18202c] px-1">
          {DESK_TABS.map((tab) => {
            const active = pathname === tab.href || (pathname === "/" && tab.href === "/dashboard");
            return (
              <Link
                key={tab.href}
                href={tab.href}
                aria-current={active ? "page" : undefined}
                className={`px-2.5 py-1.5 text-[10px] font-bold tracking-wider whitespace-nowrap border-r border-[#141b26] transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-amber-400 ${
                  active
                    ? "bg-amber-500 text-[#05070a]"
                    : "text-[#9fb0c7] hover:bg-[#121824] hover:text-[#e6edf3]"
                }`}
              >
                {tab.label}
              </Link>
            );
          })}
        </nav>

        {/* Row 3: Live Ticker Tape */}
        <div className="flex items-center gap-5 overflow-x-auto px-3 h-7 bg-[#05070a] text-[11px] tabular-nums">
          <span className="text-[10px] font-bold text-amber-500/90 tracking-widest shrink-0">
            HYPERLIQUID PERPS
          </span>
          {tickerMarkets.length === 0 ? (
            <span className="text-[#697991]">Menunggu snapshot pasar dari shared ingestor…</span>
          ) : (
            tickerMarkets.map((m) => {
              const apr = m.funding_rate_annualized_pct ?? m.funding_rate_hourly * 24 * 365 * 100;
              const imb = m.imbalance_ratio ?? 0;
              const regime = (m.regime_1h || "N/A").toUpperCase();
              return (
                <Link
                  key={m.symbol}
                  href={`/terminal?symbol=${m.symbol}`}
                  className="flex items-center gap-2 shrink-0 hover:text-amber-300 transition-colors"
                >
                  <span className="font-bold text-[#e6edf3]">{m.symbol}-PERP</span>
                  <span className="text-cyan-300 font-semibold">
                    $
                    {m.mark_price.toLocaleString(undefined, {
                      minimumFractionDigits: 2,
                      maximumFractionDigits: 3,
                    })}
                  </span>
                  <span className={apr >= 0 ? "text-emerald-400" : "text-red-400"}>
                    FND {apr >= 0 ? "+" : ""}
                    {apr.toFixed(1)}%
                  </span>
                  <span className={imb >= 0 ? "text-emerald-400/80" : "text-red-400/80"}>
                    OB {imb >= 0 ? "+" : ""}
                    {imb.toFixed(2)}
                  </span>
                  <span className="px-1 bg-[#121824] border border-[#243042] text-[10px] text-[#a7b7ce]">
                    {regime}
                  </span>
                </Link>
              );
            })
          )}
        </div>
      </header>

      {/* Command Palette Modal (Ctrl+K) */}
      {cmdOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/75 flex items-start justify-center pt-20 px-4"
          onClick={() => setCmdOpen(false)}
        >
          <div
            className="w-full max-w-lg bg-[#0b0f17] border border-amber-500/60 shadow-2xl font-mono"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between px-3 py-2 border-b border-[#1e2633] bg-[#0f141d]">
              <span className="text-[11px] font-bold text-amber-400 tracking-widest">
                ASTERIA COMMAND PALETTE
              </span>
              <span className="text-[10px] text-[#7c8da6]">ESC to close</span>
            </div>
            <div className="p-2 border-b border-[#1e2633]">
              <input
                autoFocus
                value={cmdQuery}
                onChange={(e) => setCmdQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    if (filteredCommands.length > 0) {
                      setCmdOpen(false);
                      router.push(filteredCommands[0].href);
                    } else if (tickerCandidate) {
                      setCmdOpen(false);
                      router.push(`/terminal?symbol=${encodeURIComponent(tickerCandidate)}`);
                    }
                  }
                }}
                placeholder="Ketik desk (screener, analytics, news, crypto…) atau ticker (HYPE, DOGE, SUI)…"
                className="w-full h-8 px-2.5 bg-[#05070a] border border-[#283447] text-xs text-[#e6edf3] focus:outline-none focus:border-amber-500"
              />
            </div>
            <div className="max-h-72 overflow-y-auto divide-y divide-[#141a24]">
              {tickerCandidate && (
                <button
                  type="button"
                  onClick={() => {
                    setCmdOpen(false);
                    router.push(`/terminal?symbol=${encodeURIComponent(tickerCandidate)}`);
                  }}
                  className="w-full flex items-center justify-between px-3 py-2 text-left bg-[#0c141d] hover:bg-[#142030] transition-colors"
                >
                  <div>
                    <div className="text-xs font-bold text-cyan-300">OPEN CHART: {tickerCandidate}-PERP</div>
                    <div className="text-[11px] text-[#8b9bb4]">
                      Buka candlestick OHLCV + L2 Orderbook live di Crypto Desk
                    </div>
                  </div>
                  <span className="text-[10px] text-cyan-400">/terminal?symbol={tickerCandidate}</span>
                </button>
              )}
              {filteredCommands.map((item) => (
                <button
                  key={item.href}
                  type="button"
                  onClick={() => {
                    setCmdOpen(false);
                    router.push(item.href);
                  }}
                  className="w-full flex items-center justify-between px-3 py-2 text-left hover:bg-[#141c29] transition-colors"
                >
                  <div>
                    <div className="text-xs font-bold text-amber-400">{item.label}</div>
                    <div className="text-[11px] text-[#8b9bb4]">{item.desc}</div>
                  </div>
                  <span className="text-[10px] text-[#697991]">{item.href}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
