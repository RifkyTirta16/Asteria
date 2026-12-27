import type { OverviewMarketItem } from "@/lib/api";
import { fmtCompactUsd, fmtPrice } from "@/lib/formatters";
import type { useOrderBook } from "./use-order-book";

interface OrderBookProps {
  selectedSymbol: string;
  market?: OverviewMarketItem;
  book: ReturnType<typeof useOrderBook>;
}

export function OrderBook({ selectedSymbol, market, book }: OrderBookProps) {
  const { liveOb, obSource } = book;
  const ob = liveOb || market?.orderbook;
  const bidDepth = ob?.bid_depth_usd ?? 0;
  const askDepth = ob?.ask_depth_usd ?? 0;
  const totalDepth = bidDepth + askDepth;
  const bidPct = totalDepth > 0 ? (bidDepth / totalDepth) * 100 : 50;

  const asksLadder = [...(liveOb?.asks || [])].slice(0, 5).reverse();
  const bidsLadder = (liveOb?.bids || []).slice(0, 5);
  const maxLevelNotional = Math.max(
    1,
    ...asksLadder.map((l) => l.notional_usd),
    ...bidsLadder.map((l) => l.notional_usd),
  );

  return (
    <section className="terminal-panel">
      <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
        <span>L2 ORDERBOOK LADDER ({selectedSymbol})</span>
        <span className="text-[10px] text-[#8b9bb4]">
          {ob ? `${ob.spread_bps.toFixed(2)} BPS` : "—"}{" "}
          {obSource === "hyperliquid_ws" ? (
            <span className="text-emerald-400 font-bold">· WS LIVE</span>
          ) : obSource === "hyperliquid_live" ? (
            "· LIVE"
          ) : (
            ""
          )}
        </span>
      </div>
      <div className="p-2.5 font-mono text-[11px] tabular-nums space-y-2">
        {ob ? (
          <>
            {/* Top 5 Asks Ladder */}
            {asksLadder.length > 0 && (
              <div className="space-y-0.5">
                <div className="grid grid-cols-3 text-[9px] text-[#7c8da6] px-1">
                  <span>PRICE (USD)</span>
                  <span className="text-right">SIZE</span>
                  <span className="text-right">NOTIONAL</span>
                </div>
                {asksLadder.map((lv, idx) => {
                  const w = Math.max(4, Math.min(100, (lv.notional_usd / maxLevelNotional) * 100));
                  return (
                    <div key={`ask-${idx}`} className="relative grid grid-cols-3 px-1 py-0.5 overflow-hidden">
                      <div
                        className="absolute right-0 top-0 bottom-0 bg-red-500/18 pointer-events-none"
                        style={{ width: `${w}%` }}
                      />
                      <span className="relative text-red-300 font-semibold">{fmtPrice(lv.price)}</span>
                      <span className="relative text-right text-[#cbd5e1]">{lv.size.toFixed(3)}</span>
                      <span className="relative text-right text-[#9fb0c7]">
                        {fmtCompactUsd(lv.notional_usd)}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Spread / Best Bid-Ask Separator */}
            <div className="flex items-center justify-between px-2 py-1 bg-[#0d121b] border-y border-[#1e2633] text-[10px]">
              <span className="text-emerald-300 font-bold">BID {fmtPrice(ob.best_bid)}</span>
              <span className="text-amber-400">SPREAD {ob.spread_bps.toFixed(2)} BPS</span>
              <span className="text-red-300 font-bold">ASK {fmtPrice(ob.best_ask)}</span>
            </div>

            {/* Top 5 Bids Ladder */}
            {bidsLadder.length > 0 && (
              <div className="space-y-0.5">
                {bidsLadder.map((lv, idx) => {
                  const w = Math.max(4, Math.min(100, (lv.notional_usd / maxLevelNotional) * 100));
                  return (
                    <div key={`bid-${idx}`} className="relative grid grid-cols-3 px-1 py-0.5 overflow-hidden">
                      <div
                        className="absolute right-0 top-0 bottom-0 bg-emerald-500/18 pointer-events-none"
                        style={{ width: `${w}%` }}
                      />
                      <span className="relative text-emerald-300 font-semibold">{fmtPrice(lv.price)}</span>
                      <span className="relative text-right text-[#cbd5e1]">{lv.size.toFixed(3)}</span>
                      <span className="relative text-right text-[#9fb0c7]">
                        {fmtCompactUsd(lv.notional_usd)}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Visual Bid/Ask Depth Imbalance Bar */}
            <div className="pt-1">
              <div className="flex justify-between text-[10px] mb-1">
                <span className="text-emerald-400">
                  BID {bidPct.toFixed(1)}% ({fmtCompactUsd(bidDepth)})
                </span>
                <span className="text-red-400">
                  ASK {(100 - bidPct).toFixed(1)}% ({fmtCompactUsd(askDepth)})
                </span>
              </div>
              <div className="h-2 w-full bg-red-500/40 overflow-hidden flex border border-[#1e2633]">
                <div
                  className="h-full bg-emerald-500/80 transition-all"
                  style={{ width: `${Math.max(4, Math.min(96, bidPct))}%` }}
                />
              </div>
            </div>
          </>
        ) : (
          <div className="py-4 text-center text-[#697991]">Memuat orderbook L2 {selectedSymbol}…</div>
        )}
      </div>
    </section>
  );
}
