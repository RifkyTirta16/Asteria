import { useEffect, useState } from "react";

// A successful handshake says nothing about market data reaching the browser.
export function useMarketStream(onSnapshot: () => void) {
  const [live, setLive] = useState(false);
  useEffect(() => {
    const url = new URL(process.env.NEXT_PUBLIC_WS_URL || window.location.origin);
    url.protocol = url.protocol === "https:" || url.protocol === "wss:" ? "wss:" : "ws:";
    if (!process.env.NEXT_PUBLIC_WS_URL && url.port === "3000") url.port = "8000";
    url.pathname = url.pathname.replace(/\/+$/, "") + "/api/v1/ws/live";
    let stopped = false;
    let retry: ReturnType<typeof setTimeout>;
    let timeout: ReturnType<typeof setTimeout>;
    let socket: WebSocket | undefined;
    let delay = 1000;
    function reconnect() {
      clearTimeout(timeout);
      if (stopped) return;
      setLive(false);
      retry = setTimeout(connect, delay);
      delay = Math.min(30000, delay * 2);
    }
    function connect() {
      if (stopped) return;
      try {
        const ws = new WebSocket(url);
        socket = ws;
        const arm = () => {
          clearTimeout(timeout);
          timeout = setTimeout(() => { setLive(false); ws.close(); }, 75000);
        };
        arm();
        ws.onclose = reconnect;
        ws.onmessage = (event) => {
          if (stopped || socket !== ws) return;
          let msg;
          try { msg = JSON.parse(event.data); } catch { return; }
          if (msg?.type !== "snapshot" || !msg.data?.markets) return;
          const age = Date.now() - Date.parse(msg.data.collected_at_utc);
          if (!Number.isFinite(age) || age > 90000 || age < -30000) return;
          delay = 1000;
          arm();
          setLive(true);
          onSnapshot();
        };
      } catch {
        reconnect();
      }
    }
    connect();
    return () => {
      stopped = true;
      clearTimeout(timeout);
      clearTimeout(retry);
      socket?.close();
    };
  }, [onSnapshot]);
  return live;
}
