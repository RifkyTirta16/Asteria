import { useState } from "react";
import type { ClosedTrade, OverviewResponse, PaperPosition } from "@/lib/api";
import { fmtPrice, fmtUsd, fmtCompactUsd } from "@/lib/formatters";
import { Button } from "@/components/ui/button";

interface BlotterProps {
  overview: OverviewResponse | null;
  positions: PaperPosition[];
  closedTrades: ClosedTrade[];
  portfolioError: string;
  handleClosePosition: (id: number) => Promise<void>;
}

export function Blotter({
  overview,
  positions,
  closedTrades,
  portfolioError,
  handleClosePosition,
}: BlotterProps) {
  const [bottomTab, setBottomTab] = useState<"positions" | "whales" | "trades">("positions");

  return (
    <section className="terminal-panel">
      <div className="flex items-center justify-between border-b border-[#1e2633] bg-[#0f141c] font-mono">
        <div className="flex items-center">
          {(
            [
              { id: "positions", label: `OPEN POSITIONS (${positions.length})` },
              { id: "whales", label: `WHALE RADAR (${overview?.whales?.length ?? 0})` },
              { id: "trades", label: `CLOSED TRADES (${closedTrades.length})` },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setBottomTab(tab.id)}
              className={`px-3.5 py-2 text-[11px] font-bold tracking-wider border-r border-[#18202c] ${
                bottomTab === tab.id
                  ? "bg-[#0a0d12] text-amber-400 border-t-2 border-t-amber-500"
                  : "text-[#8b9bb4] hover:text-[#e6edf3]"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
        {portfolioError && (
          <span className="px-3 text-[10px] text-amber-400 hidden sm:inline">{portfolioError}</span>
        )}
      </div>

      <div className="overflow-x-auto font-mono text-xs tabular-nums">
        {bottomTab === "positions" && (
          <table className="w-full">
            <thead>
              <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                <th className="text-left px-3 py-1.5">SYMBOL</th>
                <th className="text-left px-2 py-1.5">SIDE</th>
                <th className="text-right px-2 py-1.5">SIZE</th>
                <th className="text-right px-2 py-1.5">ENTRY</th>
                <th className="text-right px-2 py-1.5">STOP LOSS</th>
                <th className="text-right px-2 py-1.5">TAKE PROFIT</th>
                <th className="text-right px-2 py-1.5">MARGIN</th>
                <th className="text-right px-2 py-1.5">UNREALIZED PNL</th>
                <th className="text-right px-3 py-1.5">ACTION</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#141a24]">
              {positions.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-3 py-5 text-center text-[#697991]">
                    {portfolioError || "Tidak ada posisi paper terbuka."}
                  </td>
                </tr>
              ) : (
                positions.map((pos) => (
                  <tr key={pos.id} className="hover:bg-[#111722]">
                    <td className="px-3 py-2 font-bold text-amber-400">{pos.symbol}-PERP</td>
                    <td
                      className={`px-2 py-2 font-bold ${
                        pos.side === "LONG" ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {pos.side}
                    </td>
                    <td className="px-2 py-2 text-right">
                      {pos.size_coins.toFixed(4)} {pos.symbol}
                    </td>
                    <td className="px-2 py-2 text-right">{fmtPrice(pos.entry_price)}</td>
                    <td className="px-2 py-2 text-right text-red-300">{fmtPrice(pos.stop_loss)}</td>
                    <td className="px-2 py-2 text-right text-emerald-300">{fmtPrice(pos.take_profit)}</td>
                    <td className="px-2 py-2 text-right">{fmtUsd(pos.margin_locked_usd)}</td>
                    <td
                      className={`px-2 py-2 text-right font-bold ${
                        pos.unrealized_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {pos.unrealized_pnl_usd >= 0 ? "+" : ""}
                      {fmtUsd(pos.unrealized_pnl_usd)}
                    </td>
                    <td className="px-3 py-2 text-right">
                      <Button variant="outline" size="sm" onClick={() => handleClosePosition(pos.id)}>
                        CLOSE
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}

        {bottomTab === "whales" && (
          <table className="w-full">
            <thead>
              <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                <th className="text-left px-3 py-1.5">LABEL</th>
                <th className="text-left px-2 py-1.5">TYPE</th>
                <th className="text-right px-2 py-1.5">ACCOUNT VALUE</th>
                <th className="text-right px-2 py-1.5">NOTIONAL</th>
                <th className="text-right px-2 py-1.5">UW LONG</th>
                <th className="text-right px-2 py-1.5">UW SHORT</th>
                <th className="text-center px-3 py-1.5">SIGNAL QUALITY</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#141a24]">
              {(overview?.whales || []).length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-3 py-5 text-center text-[#697991]">
                    Belum ada snapshot whale di database.
                  </td>
                </tr>
              ) : (
                (overview?.whales || []).map((w) => (
                  <tr key={w.address} className="hover:bg-[#111722]">
                    <td className="px-3 py-2 font-semibold">{w.label}</td>
                    <td className="px-2 py-2 text-[11px] text-[#9fb0c7] uppercase">
                      {w.wallet_type.replace("_", " ")}
                    </td>
                    <td className="px-2 py-2 text-right text-cyan-300">
                      {fmtCompactUsd(w.account_value_usd)}
                    </td>
                    <td className="px-2 py-2 text-right">{fmtCompactUsd(w.total_notional_usd)}</td>
                    <td className="px-2 py-2 text-right">{w.underwater_long_pct.toFixed(0)}%</td>
                    <td className="px-2 py-2 text-right">{w.underwater_short_pct.toFixed(0)}%</td>
                    <td className="px-3 py-2 text-center uppercase text-amber-300">{w.signal_quality}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}

        {bottomTab === "trades" && (
          <table className="w-full">
            <thead>
              <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                <th className="text-left px-3 py-1.5">SYMBOL</th>
                <th className="text-left px-2 py-1.5">SIDE</th>
                <th className="text-right px-2 py-1.5">REALIZED PNL</th>
                <th className="text-right px-2 py-1.5">FEE</th>
                <th className="text-left px-2 py-1.5">REASON</th>
                <th className="text-right px-3 py-1.5">CLOSED UTC</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#141a24]">
              {closedTrades.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-3 py-5 text-center text-[#697991]">
                    Belum ada riwayat trade paper tertutup.
                  </td>
                </tr>
              ) : (
                closedTrades.map((t, idx) => (
                  <tr key={`${t.symbol}-${t.closed_at_utc}-${idx}`} className="hover:bg-[#111722]">
                    <td className="px-3 py-2 font-bold text-amber-400">{t.symbol}-PERP</td>
                    <td
                      className={t.side === "LONG" ? "px-2 py-2 text-emerald-400" : "px-2 py-2 text-red-400"}
                    >
                      {t.side}
                    </td>
                    <td
                      className={`px-2 py-2 text-right font-bold ${
                        t.realized_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {t.realized_pnl_usd >= 0 ? "+" : ""}
                      {fmtUsd(t.realized_pnl_usd)}
                    </td>
                    <td className="px-2 py-2 text-right text-[#9fb0c7]">-{fmtUsd(t.total_fee_usd)}</td>
                    <td className="px-2 py-2 text-[#a7b7ce]">{t.close_reason}</td>
                    <td className="px-3 py-2 text-right text-[#7c8da6]">{t.closed_at_utc}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
