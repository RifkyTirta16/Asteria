import { useEffect, useRef, useState } from "react";
import type { ChartInterval } from "@/lib/use-live-candles";
import {
  apiErrorDetail,
  apiCopilotCancel,
  apiCopilotConfirm,
  apiCopilotPrepare,
  type CopilotTicket,
} from "@/lib/api";
import { fmtPrice, fmtUsd } from "@/lib/formatters";
import { Button } from "@/components/ui/button";

interface OrderTicketProps {
  selectedSymbol: string;
  interval: ChartInterval;
  killSwitch: boolean;
  portfolioError: string;
  loadPortfolio: () => Promise<void>;
  setStatusTone: (tone: "info" | "ok" | "err") => void;
  setStatusMessage: (message: string) => void;
}

export function OrderTicket({
  selectedSymbol,
  interval,
  killSwitch,
  portfolioError,
  loadPortfolio,
  setStatusTone,
  setStatusMessage,
}: OrderTicketProps) {
  const ticketVersion = useRef(0);
  const [orderSide, setOrderSide] = useState<"LONG" | "SHORT">("LONG");
  const [orderLeverage, setOrderLeverage] = useState("3");
  const [ticket, setTicket] = useState<CopilotTicket | null>(null);
  const [ticketBusy, setTicketBusy] = useState(false);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- A ticket belongs to one symbol, side, leverage and timeframe.
    setTicket(null);
    setStatusMessage("");
    ticketVersion.current++;
  }, [selectedSymbol, orderSide, orderLeverage, interval, setStatusMessage]);

  const handlePrepareTicket = async () => {
    const version = ++ticketVersion.current;
    setTicketBusy(true);
    setStatusMessage("");
    setTicket(null);
    try {
      const lev = Math.max(1, Math.min(10, parseFloat(orderLeverage) || 3));
      const res = await apiCopilotPrepare({
        symbol: selectedSymbol,
        side: orderSide,
        leverage: lev,
        allow_live_fetch: true,
      });
      if (version !== ticketVersion.current || res.symbol !== selectedSymbol || res.side !== orderSide)
        return;
      setTicket(res);
      setStatusTone("info");
      setStatusMessage(`Tiket ${res.ticket_id} disiapkan (TTL ${res.ttl_seconds}s, drift guard 30 bps).`);
    } catch (err: unknown) {
      setStatusTone("err");
      setStatusMessage(
        apiErrorDetail(err) ||
          "Gagal menyiapkan tiket Paper Copilot (pastikan login & simbol aktif di ingestor).",
      );
    } finally {
      setTicketBusy(false);
    }
  };

  const handleConfirmTicket = async () => {
    if (!ticket || ticket.symbol !== selectedSymbol || ticket.side !== orderSide) return;
    setTicketBusy(true);
    try {
      const res = await apiCopilotConfirm({
        ticket_id: ticket.ticket_id,
        confirm_token: ticket.confirm_token,
      });
      setTicket(null);
      setStatusTone("ok");
      setStatusMessage(
        `PAPER FILLED: ${res.side} ${res.symbol} @ ${fmtPrice(res.entry_price)} (drift ${res.drift_bps} bps).`,
      );
      await loadPortfolio();
    } catch (err: unknown) {
      setStatusTone("err");
      setStatusMessage(apiErrorDetail(err) || "Konfirmasi tiket ditolak server.");
    } finally {
      setTicketBusy(false);
    }
  };

  const handleCancelTicket = async () => {
    if (!ticket || ticket.symbol !== selectedSymbol || ticket.side !== orderSide) return;
    setTicketBusy(true);
    try {
      await apiCopilotCancel({ ticket_id: ticket.ticket_id, confirm_token: ticket.confirm_token });
      setTicket(null);
      setStatusTone("info");
      setStatusMessage("Tiket dibatalkan.");
    } catch (err: unknown) {
      setStatusTone("err");
      setStatusMessage(apiErrorDetail(err) || "Gagal membatalkan tiket.");
    } finally {
      setTicketBusy(false);
    }
  };

  return (
    <section className="terminal-panel">
      <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
        <span>1-CLICK PAPER COPILOT TICKET</span>
        <span className="text-[10px] text-red-400">PAPER ONLY</span>
      </div>
      <div className="p-3 font-mono text-xs space-y-2.5 tabular-nums">
        <div className="grid grid-cols-2 gap-1.5">
          <button
            type="button"
            onClick={() => setOrderSide("LONG")}
            className={`py-1.5 text-xs font-bold border transition-colors ${
              orderSide === "LONG"
                ? "bg-emerald-600 text-white border-emerald-400"
                : "bg-[#0d131c] text-[#8b9bb4] border-[#243042] hover:text-emerald-300"
            }`}
          >
            LONG {selectedSymbol}
          </button>
          <button
            type="button"
            onClick={() => setOrderSide("SHORT")}
            className={`py-1.5 text-xs font-bold border transition-colors ${
              orderSide === "SHORT"
                ? "bg-red-600 text-white border-red-400"
                : "bg-[#0d131c] text-[#8b9bb4] border-[#243042] hover:text-red-300"
            }`}
          >
            SHORT {selectedSymbol}
          </button>
        </div>

        <div className="flex items-center justify-between gap-2">
          <label className="text-[10px] text-[#8b9bb4] uppercase">LEVERAGE (1X–10X)</label>
          <div className="flex items-center gap-1">
            {["2", "3", "5", "10"].map((lv) => (
              <button
                key={lv}
                type="button"
                onClick={() => setOrderLeverage(lv)}
                className={`px-2 py-0.5 text-[11px] border ${
                  orderLeverage === lv
                    ? "bg-amber-500 text-[#05070a] border-amber-400 font-bold"
                    : "bg-[#0c1118] text-[#9fb0c7] border-[#243042]"
                }`}
              >
                {lv}x
              </button>
            ))}
          </div>
        </div>

        <Button
          onClick={handlePrepareTicket}
          disabled={ticketBusy || killSwitch || !selectedSymbol || !!portfolioError}
          className="w-full"
        >
          {ticketBusy ? "EVALUATING RISKGATE…" : `SIAPKAN TIKET ${orderSide} ${selectedSymbol}`}
        </Button>

        {ticket && ticket.symbol === selectedSymbol && ticket.side === orderSide && (
          <div className="p-2.5 bg-[#0f131b] border border-amber-500/50 space-y-2 text-[11px]">
            <div className="flex items-center justify-between text-amber-400 font-bold">
              <span>TICKET {ticket.ticket_id.slice(0, 12)}</span>
              <span>TTL {ticket.ttl_seconds}s</span>
            </div>
            <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-[#cbd5e1]">
              <div className="flex justify-between">
                <span className="text-[#7c8da6]">Mark</span>
                <span>{fmtPrice(ticket.prepared_mark_price)}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-[#7c8da6]">Size</span>
                <span>
                  {ticket.position_size_coins?.toFixed(4)} {ticket.symbol}
                </span>
              </div>
              <div className="flex justify-between">
                <span className="text-red-400">Stop Loss</span>
                <span className="text-red-300">{fmtPrice(ticket.stop_loss)}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-emerald-400">Take Profit</span>
                <span className="text-emerald-300">{fmtPrice(ticket.take_profit)}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-[#7c8da6]">Margin</span>
                <span>{fmtUsd(ticket.margin_required_usd)}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-[#7c8da6]">Max Risk</span>
                <span className="text-amber-300">{fmtUsd(ticket.max_loss_usd)}</span>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-2 pt-1">
              <Button size="sm" onClick={handleConfirmTicket} disabled={ticketBusy}>
                KONFIRMASI PAPER
              </Button>
              <Button variant="outline" size="sm" onClick={handleCancelTicket} disabled={ticketBusy}>
                BATALKAN
              </Button>
            </div>
          </div>
        )}

        <p className="text-[10px] text-[#697991] leading-snug">
          SL/TP otomatis berbasis 2.2× ATR-14 &amp; R:R ≥ 2.8, dikunci RiskGate (risk ≤ 2%, drift ≤ 30 bps).
        </p>
      </div>
    </section>
  );
}
