/** Cross-tab auth signal and BFCache restore helpers (zero storage APIs used). */

const AUTH_CHANNEL_NAME = "asteria-auth";

interface AuthChannelMessage {
  type: "logout";
  at: number;
}

export function broadcastSessionEnded(): void {
  if (typeof window === "undefined") return;
  if (typeof BroadcastChannel !== "undefined") {
    try {
      const channel = new BroadcastChannel(AUTH_CHANNEL_NAME);
      const message: AuthChannelMessage = { type: "logout", at: Date.now() };
      channel.postMessage(message);
      channel.close();
    } catch {
      // Ignore environments where BroadcastChannel is restricted
    }
  }
  window.dispatchEvent(new Event("asteria-session-expired"));
}

export function subscribeSessionEnded(handler: () => void): () => void {
  if (typeof window === "undefined" || typeof BroadcastChannel === "undefined") {
    return () => {};
  }
  let channel: BroadcastChannel | null = null;
  try {
    channel = new BroadcastChannel(AUTH_CHANNEL_NAME);
    channel.addEventListener("message", (event: MessageEvent<unknown>) => {
      const data = event.data;
      if (data && typeof data === "object" && "type" in data && data.type === "logout") {
        handler();
      }
    });
  } catch {
    return () => {};
  }
  return () => {
    channel?.close();
  };
}

export function subscribeBFCacheRestore(handler: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  const onPageShow = (event: PageTransitionEvent) => {
    if (event.persisted) {
      handler();
    }
  };
  window.addEventListener("pageshow", onPageShow);
  return () => {
    window.removeEventListener("pageshow", onPageShow);
  };
}
