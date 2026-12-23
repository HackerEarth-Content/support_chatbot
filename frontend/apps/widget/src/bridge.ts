// The widget runs in an iframe added by the host page's loader (embed.ts). It takes its config
// over postMessage, and only trusts messages from the host origin it was given in its URL.

export type WidgetConfig = { apiBase: string; supportUrl: string | null; open: boolean; ask: string | null };

const PREFIX = "hes:";

/** A question the host page's button asks on the user's behalf. */
const question = (value: unknown) => (typeof value === "string" && value.trim() ? value.trim().slice(0, 2000) : null);

function hostOrigin(): string | null {
  const origin = new URLSearchParams(location.search).get("host");
  try {
    return origin ? new URL(origin).origin : null;
  } catch {
    return null;
  }
}

export function createBridge() {
  const host = hostOrigin();
  let configured: ((config: WidgetConfig) => void) | null = null;
  const config = new Promise<WidgetConfig>((resolve) => (configured = resolve));

  window.addEventListener("message", (event) => {
    if (!host || event.origin !== host || event.source !== window.parent) return;
    const data = event.data as { type?: string } & Partial<WidgetConfig>;
    if (data.type === `${PREFIX}config` && typeof data.apiBase === "string") {
      configured?.({ apiBase: data.apiBase.replace(/\/$/, ""), supportUrl: data.supportUrl ?? null, open: data.open === true, ask: question(data.ask) });
    }
  });

  const post = (message: Record<string, unknown>) => {
    if (host) window.parent.postMessage({ ...message, type: PREFIX + message.type }, host);
  };

  return {
    embedded: host !== null,
    config,
    ready: () => post({ type: "ready" }),
    /** Each time the host opens the panel. Returns the unsubscribe. */
    onOpened: (callback: (ask: string | null) => void) => {
      const listener = (event: MessageEvent) => {
        if (event.origin === host && event.source === window.parent && event.data?.type === `${PREFIX}opened`) {
          callback(question(event.data.ask));
        }
      };
      window.addEventListener("message", listener);
      return () => window.removeEventListener("message", listener);
    },
    close: () => post({ type: "close" }),
  };
}
