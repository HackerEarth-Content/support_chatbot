// The chat API (backend/api/chat_routes.py). Replies stream as SSE over fetch, because
// EventSource cannot POST or send a bearer token.
//
// A message is POSTed once and never retried after the stream opens: a retry would send it again.
// If a customer's stream drops, the reply keeps running on the server and is resumed with GET
// .../turns/{turn}/events from the last event id. Community replies cannot be resumed.

import { EventStreamContentType, fetchEventSource } from "@microsoft/fetch-event-source";
import { ApiError, errorFrom, requestJson } from "@support/brand/http";
import type { Source } from "./chatState";

export type TokenSource = (refresh: boolean) => Promise<string>;

export type StreamHandlers = {
  onTurn: (turnId: string, eventId: number) => void;
  onStatus: (eventId: number) => void;
  onText: (delta: string, eventId: number) => void;
  onSources: (sources: Source[], eventId: number) => void;
  onDone: (flags: string[], eventId: number) => void;
};

export type TranscriptMessage = {
  id: number;
  role: "user" | "assistant";
  text: string;
  cited_article_ids: string[];
  created_at: string;
};

/** A pinned notice the support team shows to everyone. */
export type Banner = { id: number; body: string };

class StreamClosedError extends Error {}
class FatalStreamError extends Error {}

const RESUME_ATTEMPTS = 5;

export class ChatApi {
  constructor(
    private readonly base: string,
    private readonly token: TokenSource,
  ) {}

  private async authorised(refresh = false): Promise<Record<string, string>> {
    return { Authorization: `Bearer ${await this.token(refresh)}` };
  }

  /** JSON request; one retry with a fresh token on 401. */
  private async call<T>(path: string, init: RequestInit = {}): Promise<T> {
    const send = async (refresh: boolean) =>
      requestJson<T>(`${this.base}${path}`, {
        ...init,
        headers: { "Content-Type": "application/json", ...(await this.authorised(refresh)), ...init.headers },
      });
    try {
      return await send(false);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return send(true);
      throw error;
    }
  }

  banners() {
    return this.call<Banner[]>("/v1/conversations/banners");
  }

  startConversation() {
    return this.call<{ id: string; resumable: boolean }>("/v1/conversations", { method: "POST" });
  }

  transcript(conversationId: string) {
    return this.call<TranscriptMessage[]>(`/v1/conversations/${conversationId}/messages`);
  }

  rate(conversationId: string, turnId: string, rating: "up" | "down", comment?: string) {
    return this.call<void>(`/v1/conversations/${conversationId}/turns/${turnId}/feedback`, {
      method: "PUT",
      body: JSON.stringify({ rating, comment: comment || null }),
    });
  }

  resolve(conversationId: string, resolved: boolean) {
    return this.call<void>(`/v1/conversations/${conversationId}/resolution`, {
      method: "PUT",
      body: JSON.stringify({ resolved }),
    });
  }

  draftHandoff(conversationId: string) {
    return this.call<{ summary: string | null; email_required: boolean }>(`/v1/conversations/${conversationId}/handoff/draft`, {
      method: "POST",
    });
  }

  confirmHandoff(conversationId: string, summary: string, contactEmail: string | null) {
    return this.call<{ ticket_id: string }>(`/v1/conversations/${conversationId}/handoff`, {
      method: "POST",
      body: JSON.stringify({ summary, contact_email: contactEmail }),
    });
  }

  /**
   * Sends a message and follows its reply to the end. Resolves when `done` arrives; rejects with
   * ApiError (refused before streaming) or Error (stream lost and not resumable).
   */
  async send(
    conversationId: string,
    body: { text: string; screenshot?: string },
    handlers: StreamHandlers,
    options: { resumable: boolean; signal: AbortSignal },
  ): Promise<void> {
    let turnId: string | null = null;
    let lastEventId = 0;
    let finished = false;
    const tracked: StreamHandlers = {
      ...handlers,
      onTurn: (id, eventId) => {
        turnId = id;
        handlers.onTurn(id, eventId);
      },
      onDone: (flags, eventId) => {
        finished = true;
        handlers.onDone(flags, eventId);
      },
    };
    const onEvent = (eventId: number) => (lastEventId = Math.max(lastEventId, eventId));

    const post = async (refresh: boolean) =>
      this.stream(
        `${this.base}/v1/conversations/${conversationId}/messages`,
        {
          method: "POST",
          // The time zone lets the bot state deadlines in the user's local time.
          body: JSON.stringify({
            ...body,
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
            page_url: new URLSearchParams(location.search).get("page"),
          }),
          headers: await this.authorised(refresh),
        },
        tracked,
        onEvent,
        options.signal,
      );
    try {
      try {
        await post(false);
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 401)) throw error;
        await post(true); // refused before anything ran, so sending again is safe
      }
    } catch (error) {
      if (error instanceof ApiError || options.signal.aborted) throw error;
      if (!options.resumable || turnId === null) throw new Error("connection_lost");
    }
    if (finished) return;
    if (!options.resumable || turnId === null) throw new Error("connection_lost");
    await this.resume(conversationId, turnId, () => lastEventId, tracked, onEvent, options.signal);
  }

  private async resume(
    conversationId: string,
    turnId: string,
    after: () => number,
    handlers: StreamHandlers,
    onEvent: (eventId: number) => void,
    signal: AbortSignal,
  ): Promise<void> {
    let finished = false;
    const tracked = { ...handlers, onDone: (flags: string[], id: number) => ((finished = true), handlers.onDone(flags, id)) };
    for (let attempt = 0; attempt < RESUME_ATTEMPTS && !finished; attempt++) {
      if (attempt > 0) await new Promise((r) => setTimeout(r, Math.min(8000, 500 * 2 ** attempt)));
      if (signal.aborted) return;
      try {
        await this.stream(
          `${this.base}/v1/conversations/${conversationId}/turns/${turnId}/events?after=${after()}`,
          { method: "GET", headers: await this.authorised(attempt > 0) },
          tracked,
          onEvent,
          signal,
        );
      } catch (error) {
        if (error instanceof ApiError && error.status !== 401 && error.status < 500) throw error;
      }
    }
    if (!finished) throw new Error("connection_lost");
  }

  /** One SSE connection, never retried by the library. */
  private stream(
    url: string,
    init: { method: string; body?: string; headers: Record<string, string> },
    handlers: StreamHandlers,
    onEvent: (eventId: number) => void,
    signal: AbortSignal,
  ): Promise<void> {
    return fetchEventSource(url, {
      method: init.method,
      body: init.body,
      headers: { ...init.headers, ...(init.body ? { "Content-Type": "application/json" } : {}) },
      signal,
      openWhenHidden: true, // never reconnect (and re-POST) when the tab is hidden
      async onopen(response) {
        const type = response.headers.get("content-type") ?? "";
        if (response.ok && type.startsWith(EventStreamContentType)) return;
        throw new FatalStreamError("", { cause: await errorFrom(response) });
      },
      onmessage(message) {
        const eventId = Number(message.id) || 0;
        if (!message.event) return;
        onEvent(eventId);
        const data = message.data ? JSON.parse(message.data) : null;
        switch (message.event) {
          case "metadata":
            handlers.onTurn(data.turn_id, eventId);
            break;
          case "status":
            handlers.onStatus(eventId);
            break;
          case "text":
            handlers.onText(String(data.delta ?? ""), eventId);
            break;
          case "sources":
            handlers.onSources(Array.isArray(data) ? data : [], eventId);
            break;
          case "done":
            handlers.onDone(Array.isArray(data?.flags) ? data.flags : [], eventId);
            break;
          case "error":
            throw new FatalStreamError("", { cause: new ApiError(500, String(data?.message ?? "")) });
        }
      },
      onclose() {
        throw new StreamClosedError(); // closed by the server: the caller decides about resuming
      },
      onerror(error) {
        if (error instanceof FatalStreamError) throw error.cause;
        throw error; // a thrown error stops the library's automatic retry
      },
    }).catch((error) => {
      if (error instanceof StreamClosedError) return;
      throw error;
    });
  }
}
