import { useEffect, useState } from "react";
import { apiMarketOrderbook, type OrderbookResponse } from "@/lib/api";
import { hyperliquidWs, type HyperliquidL2BookTick } from "@/lib/hyperliquid-ws";

export function useOrderBook(selectedSymbol: string) {
  const [book, setBook] = useState<OrderbookResponse | null>(null);
  const [wsBook, setWsBook] = useState<HyperliquidL2BookTick | null>(null);
  const activeWsBook = wsBook?.symbol === selectedSymbol ? wsBook : null;
  const liveOb = activeWsBook || (book?.symbol === selectedSymbol ? book.orderbook : null);
  const obSource = activeWsBook ? "hyperliquid_ws" : liveOb ? book?.source : "";

  // Subscribe to sub-second live L2 Orderbook via Hyperliquid WebSocket (with REST fallback)
  useEffect(() => {
    if (!selectedSymbol) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Discard the previous exchange subscription before accepting new ticks.
    setWsBook(null);
    return hyperliquidWs.subscribeL2Book(selectedSymbol, (tick) => {
      if (tick.symbol === selectedSymbol) {
        setWsBook(tick);
      }
    });
  }, [selectedSymbol]);

  useEffect(() => {
    if (!selectedSymbol) return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function update() {
      try {
        if (!document.hidden && hyperliquidWs.getState() !== "live") {
          const response = await apiMarketOrderbook(selectedSymbol, true, 5);
          if (!disposed) setBook(response.available ? response : null);
        }
      } catch {
        if (!disposed) setBook(null);
      } finally {
        if (!disposed) timer = setTimeout(update, 10000);
      }
    }
    void update();
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [selectedSymbol]);

  return { activeWsBook, liveOb, obSource };
}
