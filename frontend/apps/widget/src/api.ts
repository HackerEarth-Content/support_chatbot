// The chat API (backend/api/chat_routes.py). Replies stream as SSE over fetch, because
// EventSource cannot POST or send a bearer token.
//
// A message is POSTed once and never retried after the stream opens: a retry would send it again.
// If the stream drops, the reply keeps running on the server and is resumed with GET
// .../turns/{turn}/events from the last event id.

import { EventStreamContentType, fetchEventSource } from "@microsoft/fetch-event-source";
import { ApiError, errorFrom, requestJob, requestJson } from "@support/brand/http";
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
  private async call<T>(path: string, init: RequestInit = {}, jobs?: string): Promise<T> {
    const send = async (refresh: boolean) => {
      const request = {
        ...init,
        headers: { "Content-Type": "application/json", ...(await this.authorised(refresh)), ...init.headers },
      };
      const url = `${this.base}${path}`;
      return jobs
        ? requestJob<T>(url, request, (id) => `${this.base}${jobs}/${id}`)
        : requestJson<T>(url, request);
    };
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
    return this.call<{ id: string }>("/v1/conversations", { method: "POST" });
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

  openHandoffForm(conversationId: string) {
    return this.call<{ test_reference: string }>(`/v1/conversations/${conversationId}/handoff/form`, {
      method: "POST",
    });
  }

  confirmHandoff(conversationId: string, request: { contact_email: string; test_reference: string; details: string }) {
    const conversation = `/v1/conversations/${conversationId}`;
    return this.call<{ ticket_id: string }>(
      `${conversation}/handoff`,
      { method: "POST", body: JSON.stringify(request) },
      `${conversation}/jobs`,
    );
  }

  /**
   * Sends a message and follows its reply to the end. Resolves when `done` arrives; rejects with
   * ApiError (refused before streaming) or Error (stream lost).
   */
  async send(
    conversationId: string,
    body: { text: string; screenshot?: string },
    handlers: StreamHandlers,
    signal: AbortSignal,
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

    // The same id on every attempt, so sending again never makes a second reply.
    const clientMessageId = crypto.randomUUID();
    const post = async (refresh: boolean) =>
      this.stream(
        `${this.base}/v1/conversations/${conversationId}/messages`,
        {
          method: "POST",
          // The time zone lets the bot state deadlines in the user's local time.
          body: JSON.stringify({
            ...body,
            client_message_id: clientMessageId,
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
            page_url: new URLSearchParams(location.search).get("page"),
          }),
          headers: await this.authorised(refresh),
        },
        tracked,
        onEvent,
        signal,
      );
    // A stream lost before its first event is sent once more; after that it is resumed.
    for (let attempt = 0; attempt < 2 && turnId === null; attempt++) {
      try {
        try {
          await post(false);
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 401)) throw error;
          await post(true); // refused before anything ran, so sending again is safe
        }
        break;
      } catch (error) {
        if (error instanceof ApiError || signal.aborted) throw error;
      }
    }
    if (finished) return;
    if (turnId === null) throw new Error("connection_lost");
    await this.resume(conversationId, turnId, () => lastEventId, tracked, onEvent, signal);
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
