// The conversation as the widget shows it. Replies only ever grow (the API never retracts text),
// so a reply is its accumulated text plus where its stream stands.

export type Source = { article_id: string; title: string; url: string };

export type UserMessage = {
  kind: "user";
  id: string;
  text: string;
  imageUrl?: string;
};

export type ReplyPhase = "waiting" | "reading" | "writing" | "done" | "failed";

export type AssistantMessage = {
  kind: "assistant";
  id: string;
  turnId: string | null;
  text: string;
  phase: ReplyPhase;
  sources: Source[];
  flags: string[];
  error: string | null;
  rating: "up" | "down" | null;
  lastEventId: number;
};

export type ChatMessage = UserMessage | AssistantMessage;

export type ChatState = {
  conversationId: string | null;
  isCustomer: boolean;
  messages: ChatMessage[];
};

export type ChatAction =
  | { type: "conversation_started"; conversationId: string; isCustomer: boolean }
  | { type: "sent"; user: UserMessage; replyId: string }
  | { type: "turn"; replyId: string; turnId: string; eventId: number }
  | { type: "status"; replyId: string; eventId: number }
  | { type: "text"; replyId: string; delta: string; eventId: number }
  | { type: "sources"; replyId: string; sources: Source[]; eventId: number }
  | { type: "done"; replyId: string; flags: string[]; eventId: number }
  | { type: "failed"; replyId: string; error: string }
  | { type: "rated"; replyId: string; rating: "up" | "down" }
  | { type: "transcript"; conversationId: string; messages: ChatMessage[] }
  | { type: "reset" };

export const initialChat = (isCustomer = false): ChatState => ({
  conversationId: null,
  isCustomer,
  messages: [],
});

function updateReply(
  state: ChatState,
  replyId: string,
  eventId: number | null,
  change: (reply: AssistantMessage) => Partial<AssistantMessage>,
): ChatState {
  return {
    ...state,
    messages: state.messages.map((message) => {
      if (message.kind !== "assistant" || message.id !== replyId) return message;
      // A resumed stream can replay events already applied: skip them.
      if (eventId !== null && eventId <= message.lastEventId) return message;
      return { ...message, ...change(message), lastEventId: eventId ?? message.lastEventId };
    }),
  };
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "conversation_started":
      return { ...state, conversationId: action.conversationId, isCustomer: action.isCustomer };
    case "sent":
      return {
        ...state,
        messages: [
          ...state.messages,
          action.user,
          {
            kind: "assistant",
            id: action.replyId,
            turnId: null,
            text: "",
            phase: "waiting",
            sources: [],
            flags: [],
            error: null,
            rating: null,
            lastEventId: 0,
          },
        ],
      };
    case "turn":
      return updateReply(state, action.replyId, action.eventId, () => ({ turnId: action.turnId }));
    case "status":
      return updateReply(state, action.replyId, action.eventId, (r) => ({
        phase: r.text ? r.phase : "reading",
      }));
    case "text":
      return updateReply(state, action.replyId, action.eventId, (r) => ({
        text: r.text + action.delta,
        phase: "writing",
      }));
    case "sources": {
      const unique = new Map(action.sources.map((s) => [s.article_id, s]));
      return updateReply(state, action.replyId, action.eventId, () => ({ sources: [...unique.values()] }));
    }
    case "done":
      return updateReply(state, action.replyId, action.eventId, () => ({
        phase: "done",
        flags: action.flags,
      }));
    case "failed":
      return updateReply(state, action.replyId, null, () => ({ phase: "failed", error: action.error }));
    case "rated":
      return updateReply(state, action.replyId, null, () => ({ rating: action.rating }));
    case "transcript":
      return { ...state, conversationId: action.conversationId, messages: action.messages };
    case "reset":
      return initialChat(state.isCustomer);
  }
}

export const isBusy = (state: ChatState): boolean =>
  state.messages.some((m) => m.kind === "assistant" && (m.phase === "waiting" || m.phase === "reading" || m.phase === "writing"));

/** Replies a rule sent straight to support: they get the handoff form, not "Did this solve it?". */
export const RULE_HANDOFF_FLAGS = new Set(["handoff:action_request", "handoff:asked_for_human"]);
export const isRuleHandoff = (message: AssistantMessage) => message.flags.some((flag) => RULE_HANDOFF_FLAGS.has(flag));

/** "Did this solve your issue?" is asked once per conversation: under the latest finished reply
 * until it is answered, then the answer stays under the reply it was given for. */
export const answerToRate = (state: ChatState): string | null => {
  const answered = state.messages.find((m) => m.kind === "assistant" && m.rating !== null);
  if (answered) return answered.id;
  const last = state.messages.at(-1);
  return last?.kind === "assistant" && last.phase === "done" && last.text && !isRuleHandoff(last) ? last.id : null;
};
