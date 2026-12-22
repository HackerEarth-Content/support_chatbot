// The widget runs in an iframe; the host page's loader (embed.ts) holds the session token. The
// widget asks for a token over postMessage, and only trusts messages from the host origin it
// was given in its URL.

export type WidgetConfig = { apiBase: string; supportUrl: string | null; open: boolean };

const PREFIX = "hes:";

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
  const pending = new Map<string, (token: string) => void>();
  let configured: ((config: WidgetConfig) => void) | null = null;
  const config = new Promise<WidgetConfig>((resolve) => (configured = resolve));

  window.addEventListener("message", (event) => {
    if (!host || event.origin !== host || event.source !== window.parent) return;
    const data = event.data as { type?: string; id?: string; token?: string } & Partial<WidgetConfig>;
    if (data.type === `${PREFIX}config` && typeof data.apiBase === "string") {
      configured?.({ apiBase: data.apiBase.replace(/\/$/, ""), supportUrl: data.supportUrl ?? null, open: data.open === true });
    } else if (data.type === `${PREFIX}token` && data.id && typeof data.token === "string") {
      pending.get(data.id)?.(data.token);
      pending.delete(data.id);
    }
  });

  const post = (message: Record<string, unknown>) => {
    if (host) window.parent.postMessage({ ...message, type: PREFIX + message.type }, host);
  };

  return {
    embedded: host !== null,
    config,
    ready: () => post({ type: "ready" }),
    close: () => post({ type: "close" }),
    token: (refresh: boolean) =>
      new Promise<string>((resolve, reject) => {
        const id = crypto.randomUUID();
        pending.set(id, resolve);
        post({ type: "token-request", id, refresh });
        setTimeout(() => {
          if (pending.delete(id)) reject(new Error("token_timeout"));
        }, 10_000);
      }),
  };
}
