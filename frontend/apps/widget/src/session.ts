// The widget's anonymous chat session (backend/api/session_routes.py). The token stays in this
// tab's sessionStorage, so a reload keeps the conversation. When the API has a Turnstile site
// key, a session is issued only after Cloudflare's bot check.

import { requestJson } from "@support/brand/http";
import type { TokenSource } from "./api";

const STORED_SESSION = "hes:session";
const TURNSTILE_SCRIPT = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

type Turnstile = { render: (box: HTMLElement, options: Record<string, unknown>) => void };
declare global {
  interface Window {
    turnstile?: Turnstile;
  }
}

function loadTurnstile(): Promise<Turnstile> {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    const failed = () => (script.remove(), reject(new Error("bot_check")));
    script.src = TURNSTILE_SCRIPT;
    script.onload = () => (window.turnstile ? resolve(window.turnstile) : failed());
    script.onerror = failed;
    document.head.append(script);
  });
}

/** Shows the check only if Cloudflare needs the person to do something. */
async function botCheck(siteKey: string): Promise<string> {
  const turnstile = await loadTurnstile();
  const box = document.createElement("div");
  box.className = "bot-check";
  document.body.append(box);
  try {
    return await new Promise<string>((resolve, reject) => {
      turnstile.render(box, {
        sitekey: siteKey,
        appearance: "interaction-only",
        callback: resolve,
        "error-callback": () => reject(new Error("bot_check")),
      });
    });
  } finally {
    box.remove();
  }
}

export function sessionTokens(apiBase: string): TokenSource {
  let pending: Promise<string> | null = null; // one session at a time, however many calls wait

  const create = async () => {
    const url = `${apiBase}/v1/session`;
    const { turnstile_site_key: siteKey } = await requestJson<{ turnstile_site_key: string | null }>(url, {});
    const { token } = await requestJson<{ token: string }>(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turnstile_token: siteKey ? await botCheck(siteKey) : null }),
    });
    sessionStorage.setItem(STORED_SESSION, token);
    return token;
  };

  return (refresh) => {
    if (refresh) sessionStorage.removeItem(STORED_SESSION);
    const stored = sessionStorage.getItem(STORED_SESSION);
    if (stored) return Promise.resolve(stored);
    pending ??= create().finally(() => (pending = null));
    return pending;
  };
}
