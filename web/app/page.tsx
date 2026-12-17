import Link from "next/link";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";

const DESKS = [
  {
    code: "01",
    name: "DASHBOARD",
    href: "/dashboard",
    desc: "Multi-widget Hyperliquid perpetuals, 15m/1h/4h regime matrix, Market Pulse gauge & whale delta feed.",
  },
  {
    code: "02",
    name: "PERPS SCREENER",
    href: "/screener",
    desc: "Full Hyperliquid perpetuals universe (150+ contracts), top gainers/losers, funding APR & instant chart jump.",
  },
  {
    code: "03",
    name: "CRYPTO DESK (1× / 2×2)",
    href: "/terminal",
    desc: "Live OHLCV candlestick & Quad 2x2 split charts, top-5 L2 depth ladder & 1-Click Paper Copilot.",
  },
  {
    code: "04",
    name: "QUANT ANALYTICS",
    href: "/analytics",
    desc: "Cross-asset Pearson correlation heatmap, Beta vs BTC, annualized realized volatility & funding carry.",
  },
  {
    code: "05",
    name: "LIVE NEWS WIRE",
    href: "/news",
    desc: "Real-time crypto & macro RSS wire (CoinDesk, Cointelegraph, Decrypt, The Block) with category filters.",
  },
  {
    code: "06",
    name: "WHALE RADAR",
    href: "/whales",
    desc: "Mainnet vault classification (DIR/MM/ALLOC), underwater bagholder alerts & notional delta timeline.",
  },
  {
    code: "07",
    name: "AI RESEARCH DESK",
    href: "/desk",
    desc: "2-stage Analyst -> Bear Skeptic debate strictly gated by hardcoded Python RiskGate rules.",
  },
  {
    code: "08",
    name: "BACKTEST LAB",
    href: "/research",
    desc: "Honest 202.71d walk-forward (1h+4h) results, multi-fold stability & 6-criterion Graduation Gate.",
  },
  {
    code: "09",
    name: "DERIVATIVES MATRIX",
    href: "/derivatives",
    desc: "Basis Mark vs Oracle, funding 1h/APR, Open Interest & complete multi-timeframe ADX/ER/ATR breakdown.",
  },
];

export default function LandingPage() {
  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-4 max-w-[1440px] w-full mx-auto space-y-6 py-8">
        {/* Hero Terminal Banner */}
        <section className="terminal-panel p-6 md:p-8 space-y-5">
          <div className="flex flex-wrap items-center gap-2 font-mono text-[11px]">
            <span className="px-2 py-0.5 bg-amber-500 text-[#05070a] font-black tracking-widest">
              ASTERIA TERMINAL v1.0
            </span>
            <span className="px-2 py-0.5 bg-cyan-950/70 border border-cyan-500/40 text-cyan-300">
              HYPERLIQUID LIVE FEED
            </span>
            <span className="px-2 py-0.5 bg-red-950/70 border border-red-500/40 text-red-300 font-bold">
              100% PAPER TRADING ONLY
            </span>
          </div>

          <h1 className="text-3xl md:text-5xl font-bold tracking-tight font-mono">
            Institutional Crypto Futures{" "}
            <span className="text-amber-400">AI &amp; Whale Terminal</span>
          </h1>

          <p className="text-sm md:text-base text-[#9fb0c7] max-w-3xl leading-relaxed">
            Workspace riset derivatif perpetual kripto, intelijen whale Hyperliquid mainnet, debat AI
            dua tahap (Analyst → Bear Skeptic), dan simulator paper trading isolated-margin dengan
            validasi <code className="text-cyan-300">Python Deterministic RiskGate</code>.
          </p>

          <div className="flex flex-wrap gap-3 pt-1">
            <Link href="/dashboard">
              <Button size="lg">LAUNCH DASHBOARD</Button>
            </Link>
            <Link href="/terminal">
              <Button variant="outline" size="lg">
                OPEN CRYPTO DESK
              </Button>
            </Link>
            <Link href="/login">
              <Button variant="secondary" size="lg">
                OPERATOR LOGIN
              </Button>
            </Link>
          </div>
        </section>

        {/* 6 Terminal Desks Matrix */}
        <section className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {DESKS.map((d) => (
            <Link
              key={d.href}
              href={d.href}
              className="terminal-panel hover:border-amber-500/70 transition-colors flex flex-col"
            >
              <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                <span>
                  {d.code} · {d.name}
                </span>
                <span className="text-[10px] text-cyan-400">OPEN →</span>
              </div>
              <div className="p-3 text-xs text-[#9fb0c7] leading-relaxed">{d.desc}</div>
            </Link>
          ))}
        </section>

        {/* Hard Safety Guardrail */}
        <section className="p-4 border border-red-500/40 bg-red-950/20 font-mono text-xs space-y-1">
          <div className="text-red-400 font-bold tracking-widest">
            SAFETY LOCK — PAPER_TRADING_ONLY=TRUE · LIVE_EXECUTION_HARD_DISABLED=TRUE
          </div>
          <p className="text-[#cbd5e1] leading-relaxed">
            Asteria dirancang khusus untuk riset kuantitatif dan simulasi paper trading. Tidak ada eksekusi
            uang nyata, tidak ada penyimpanan private key exchange, dan seluruh aturan risiko (SL wajib,
            risk ≤ 2%, R:R ≥ 2.0, leverage ≤ 10x, kill-switch 5%) ditegakkan oleh kode deterministik Python.
          </p>
        </section>
      </main>

      <StatusBar />
    </div>
  );
}
