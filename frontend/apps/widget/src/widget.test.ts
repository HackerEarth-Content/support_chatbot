import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@support/brand/http";
import { emailProblem } from "./email";
import { answerToRate, chatReducer, initialChat, isBusy, type ChatState } from "./chatState";
import { errorCopy, waitCopy } from "./errors";
import { renderMarkdown } from "./markdown";
import { scaledSize } from "./screenshot";
import { sessionTokens } from "./session";

describe("renderMarkdown", () => {
  it("keeps safe links, opens them in a new tab and drops scripts and images", () => {
    const html = renderMarkdown(
      "See [the article](https://help.example/a). <script>alert(1)</script><img src=x onerror=alert(1)> ![x](https://evil/x.png) [bad](javascript:alert(1))",
    );
    expect(html).toContain('href="https://help.example/a"');
    expect(html).toContain('target="_blank"');
    expect(html).toContain('rel="noopener noreferrer nofollow"');
    expect(html).not.toMatch(/script|onerror|<img|javascript:/);
  });

  it("steps model headings down and adds the caret only while writing", () => {
    expect(renderMarkdown("# Title").trim()).toBe("<h3>Title</h3>");
    expect(renderMarkdown("1. one\n2. two", true)).toContain('<span class="caret" aria-hidden="true"></span>');
    expect(renderMarkdown("text")).not.toContain("");
  });
});

describe("chatReducer", () => {
  const sent = (): ChatState =>
    chatReducer(initialChat(), {
      type: "sent",
      replyId: "r",
      user: { kind: "user", id: "u", text: "hi" },
    });

  it("builds a reply from events and ignores ones replayed by a resume", () => {
    let state = sent();
    expect(isBusy(state)).toBe(true);
    state = chatReducer(state, { type: "turn", replyId: "r", turnId: "t", eventId: 1 });
    state = chatReducer(state, { type: "status", replyId: "r", eventId: 2 });
    state = chatReducer(state, { type: "text", replyId: "r", delta: "Hel", eventId: 3 });
    state = chatReducer(state, { type: "text", replyId: "r", delta: "lo", eventId: 4 });
    state = chatReducer(state, { type: "text", replyId: "r", delta: "lo", eventId: 4 }); // replay
    const sources = [
      { article_id: "1", title: "A", url: "https://x/a" },
      { article_id: "1", title: "A", url: "https://x/a" },
    ];
    state = chatReducer(state, { type: "sources", replyId: "r", sources, eventId: 5 });
    state = chatReducer(state, { type: "done", replyId: "r", flags: [], eventId: 6 });
    const reply = state.messages[1];
    expect(reply).toMatchObject({ text: "Hello", phase: "done", turnId: "t", lastEventId: 6 });
    expect(reply?.kind === "assistant" && reply.sources).toHaveLength(1);
    expect(isBusy(state)).toBe(false);
    expect(answerToRate(state)).toBe("r");
    // A new question moves the feedback off the earlier reply, and waits for the new one.
    state = chatReducer(state, { type: "sent", replyId: "r2", user: { kind: "user", id: "u2", text: "more" } });
    expect(answerToRate(state)).toBe(null);
  });

  it("does not ask for feedback after a failure", () => {
    const state = chatReducer(sent(), { type: "failed", replyId: "r", error: "x" });
    expect(isBusy(state)).toBe(false);
    expect(answerToRate(state)).toBe(null);
  });

  it("asks for no rating under the safety reply", () => {
    let state = chatReducer(sent(), { type: "text", replyId: "r", delta: "Please talk to someone.", eventId: 1 });
    state = chatReducer(state, { type: "done", replyId: "r", flags: ["guard:self_harm"], eventId: 2 });
    expect(answerToRate(state)).toBe(null);
  });

  it("asks for no rating while the bot is asking a question", () => {
    let state = chatReducer(sent(), { type: "text", replyId: "r", delta: "Which test?", eventId: 1 });
    state = chatReducer(state, { type: "done", replyId: "r", flags: ["question"], eventId: 2 });
    expect(answerToRate(state)).toBe(null);
  });

  it("asks for no rating under a refused image", () => {
    let state = chatReducer(sent(), { type: "text", replyId: "r", delta: "Not related.", eventId: 1 });
    state = chatReducer(state, { type: "done", replyId: "r", flags: ["unrelated_image", "blocked"], eventId: 2 });
    expect(answerToRate(state)).toBe(null);
  });

  it("takes back a message the server refused", () => {
    expect(chatReducer(sent(), { type: "unsent", replyId: "r" }).messages).toEqual([]);
  });
});

describe("errorCopy", () => {
  it("says a wait in seconds, minutes or hours", () => {
    expect([45, 61, 21657].map(waitCopy)).toEqual(["45 seconds", "2 minutes", "7 hours"]);
  });

  it("says what to do for each refusal", () => {
    expect(errorCopy(new ApiError(429, "Too many requests", 12))).toContain("12 seconds");
    expect(errorCopy(new ApiError(429, "Conversation turn limit reached"))).toContain("Start a new one");
    expect(errorCopy(new ApiError(409, "Conversation has ended"))).toContain("has ended");
    expect(errorCopy(new TypeError("Failed to fetch"))).toContain("connection");
  });
});

describe("scaledSize", () => {
  it("fits the long side to 1568 and never upscales", () => {
    expect(scaledSize(3136, 1000)).toEqual([1568, 500]);
    expect(scaledSize(800, 600)).toEqual([800, 600]);
  });
});

describe("answerToRate", () => {
  const reply = (state: ChatState, id: string, text: string, flags: string[] = []): ChatState => {
    state = chatReducer(state, { type: "sent", replyId: id, user: { kind: "user", id: `u-${id}`, text: "q" } });
    state = chatReducer(state, { type: "text", replyId: id, delta: text, eventId: 1 });
    return chatReducer(state, { type: "done", replyId: id, flags, eventId: 2 });
  };

  it("asks once per conversation and keeps the answer under the reply it was given for", () => {
    let state = reply(initialChat(), "r1", "First answer");
    expect(answerToRate(state)).toBe("r1");
    state = chatReducer(state, { type: "rated", replyId: "r1", rating: "down" });
    state = reply(state, "r2", "Second answer");
    expect(answerToRate(state)).toBe("r1"); // not asked again under r2
  });

  it("asks under an answer that also opens the handoff form", () => {
    const state = reply(initialChat(), "r1", "No re-attempts after the window", ["handoff:action_request"]);
    expect(answerToRate(state)).toBe("r1");
  });

  it("never asks under a reply that a rule sent straight to support", () => {
    const state = reply(initialChat(), "r1", "This needs someone from support", ["handoff:asked_for_human"]);
    expect(answerToRate(state)).toBeNull();
  });

  it("asks again after a new conversation", () => {
    let state = reply(initialChat(), "r1", "Answer");
    state = chatReducer(state, { type: "rated", replyId: "r1", rating: "up" });
    state = reply(chatReducer(state, { type: "reset" }), "r2", "Answer");
    expect(answerToRate(state)).toBe("r2");
  });
});

describe("sessionTokens", () => {
  it("gets one session per tab and a new one only when refused", async () => {
    const kept = new Map<string, string>();
    vi.stubGlobal("sessionStorage", {
      getItem: (key: string) => kept.get(key) ?? null,
      setItem: (key: string, value: string) => kept.set(key, value),
      removeItem: (key: string) => kept.delete(key),
    });
    let issued = 0;
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) =>
      Response.json(init?.method === "POST" ? { token: `t${++issued}` } : { turnstile_site_key: null }),
    );
    const token = sessionTokens("https://api.test");

    expect(await Promise.all([token(false), token(false)])).toEqual(["t1", "t1"]);
    expect(await token(false)).toBe("t1");
    expect(await token(true)).toBe("t2");
    vi.unstubAllGlobals();
  });
});

describe("emailProblem", () => {
  it("accepts real addresses, including Gmail dots and tags", () => {
    for (const address of ["asha.rao@gmail.com", "asha.rao+test@gmail.com", "al@company.co.in"])
      expect(emailProblem(address)).toBeNull();
  });

  it("catches partial, misspelt and impossible Gmail addresses", () => {
    expect(emailProblem("asha@gmail")).toContain("full email");
    expect(emailProblem("asha.rao@gmial.com")).toBe("Did you mean asha.rao@gmail.com?");
    expect(emailProblem("asha@company.con")).toBe("Did you mean asha@company.com?");
    for (const address of ["asha@gmail.com", "asha..rao@gmail.com", "asha_rao1@gmail.com"])
      expect(emailProblem(address)).toContain("Gmail");
  });
});
