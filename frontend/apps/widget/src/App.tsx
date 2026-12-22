import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import mark from "@support/brand/assets/he-mark.png";
import { ApiError } from "@support/brand/http";
import { ArrowDownIcon, CloseIcon, PersonIcon, PlusIcon } from "@support/brand/icons";
import { ChatApi } from "./api";
import type { createBridge } from "./bridge";
import { RULE_HANDOFF_FLAGS, answerToRate, chatReducer, initialChat, isBusy, type AssistantMessage, type ChatMessage } from "./chatState";
import { Banners } from "./components/Banners";
import { Composer } from "./components/Composer";
import { HandoffPanel } from "./components/HandoffPanel";
import { Feedback, Reply, UserBubble } from "./components/Messages";
import { errorCopy } from "./errors";
import type { PreparedScreenshot } from "./screenshot";

type Bridge = ReturnType<typeof createBridge>;
type Props = { bridge: Bridge; apiBase: string; supportUrl: string | null; openAtStart: boolean };

const STORED_CONVERSATION = "hes:conversation"; // customers only: their transcript can be reloaded
const SUGGESTIONS = ["My test link isn't working", "What are the system requirements for a test?", "When does the hackathon end?"];
const STICK_TO_BOTTOM_PX = 80;

export function App({ bridge, apiBase, supportUrl, openAtStart }: Props) {
  const api = useMemo(() => new ChatApi(apiBase, bridge.token), [apiBase, bridge]);
  const [state, dispatch] = useReducer(chatReducer, undefined, () => initialChat());
  const [handoffOpen, setHandoffOpen] = useState(false);
  const [ticketId, setTicketId] = useState<string | null>(null);
  const [ended, setEnded] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  const [atBottom, setAtBottom] = useState(true);
  const [focusSignal, setFocusSignal] = useState(0);
  const [open, setOpen] = useState(openAtStart);
  const log = useRef<HTMLDivElement>(null);
  const sent = useRef(new Map<string, { text: string; shot: PreparedScreenshot | null }>());
  const aborter = useRef<AbortController | null>(null);
  const busy = isBusy(state);

  // Customers come back to their conversation after a reload.
  useEffect(() => {
    const stored = sessionStorage.getItem(STORED_CONVERSATION);
    if (!stored) return;
    api
      .transcript(stored)
      .then((rows) => {
        const messages: ChatMessage[] = rows.map((row) =>
          row.role === "user"
            ? { kind: "user", id: `m${row.id}`, text: row.text }
            : {
                kind: "assistant", id: `m${row.id}`, turnId: null, text: row.text, phase: "done",
                sources: [], flags: [], error: null, rating: null, lastEventId: 0,
              },
        );
        dispatch({ type: "conversation_started", conversationId: stored, isCustomer: true });
        dispatch({ type: "transcript", conversationId: stored, messages });
      })
      .catch(() => sessionStorage.removeItem(STORED_CONVERSATION));
  }, [api]);

  useEffect(() => {
    const onOpened = (event: MessageEvent) => {
      if (event.source === window.parent && event.data?.type === "hes:opened") {
        setOpen(true);
        setFocusSignal((n) => n + 1);
      }
    };
    window.addEventListener("message", onOpened);
    return () => window.removeEventListener("message", onOpened);
  }, []);

  useEffect(() => () => aborter.current?.abort(), []);

  // Follow the reply while the reader is at the bottom; leave them be if they scrolled up.
  useEffect(() => {
    const element = log.current;
    if (element && atBottom) element.scrollTop = element.scrollHeight;
  }, [state.messages, atBottom]);

  const onScroll = () => {
    const element = log.current;
    if (element) setAtBottom(element.scrollHeight - element.scrollTop - element.clientHeight < STICK_TO_BOTTOM_PX);
  };

  const ensureConversation = useCallback(async () => {
    if (state.conversationId) return { id: state.conversationId, isCustomer: state.isCustomer };
    const created = await api.startConversation();
    dispatch({ type: "conversation_started", conversationId: created.id, isCustomer: created.resumable });
    if (created.resumable) sessionStorage.setItem(STORED_CONVERSATION, created.id);
    return { id: created.id, isCustomer: created.resumable };
  }, [api, state.conversationId, state.isCustomer]);

  const send = useCallback(
    async (text: string, shot: PreparedScreenshot | null) => {
      const replyId = crypto.randomUUID();
      sent.current.set(replyId, { text, shot });
      dispatch({
        type: "sent",
        replyId,
        user: { kind: "user", id: crypto.randomUUID(), text, imageUrl: shot?.previewUrl },
      });
      setAtBottom(true);
      setAnnouncement("");
      const controller = new AbortController();
      aborter.current = controller;
      let reply = "";
      try {
        const conversation = await ensureConversation();
        await api.send(
          conversation.id,
          { text, ...(shot ? { screenshot: shot.base64 } : {}) },
          {
            onTurn: (turnId, eventId) => dispatch({ type: "turn", replyId, turnId, eventId }),
            onStatus: (eventId) => dispatch({ type: "status", replyId, eventId }),
            onText: (delta, eventId) => {
              reply += delta;
              dispatch({ type: "text", replyId, delta, eventId });
            },
            onSources: (sources, eventId) => dispatch({ type: "sources", replyId, sources, eventId }),
            onDone: (flags, eventId) => {
              dispatch({ type: "done", replyId, flags, eventId });
              // A rule sent this message straight to support: open the form at once.
              if (flags.some((flag) => RULE_HANDOFF_FLAGS.has(flag))) setHandoffOpen(true);
            },
          },
          { resumable: conversation.isCustomer, signal: controller.signal },
        );
        setAnnouncement(plainText(reply).slice(0, 600));
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 409 && error.message.includes("ended")) setEnded(true);
        if (error instanceof ApiError && error.status === 429 && error.message.includes("turn limit")) setEnded(true);
        dispatch({ type: "failed", replyId, error: errorCopy(error) });
        setAnnouncement(errorCopy(error));
      }
    },
    [api, ensureConversation],
  );

  const retry = useCallback(
    (message: AssistantMessage) => {
      const original = sent.current.get(message.id);
      if (original) void send(original.text, original.shot);
    },
    [send],
  );

  // One answer to "Did this solve your issue?" per conversation: it rates the reply and settles
  // the conversation, and the question is not asked again.
  const rate = async (message: AssistantMessage, solved: boolean) => {
    if (!state.conversationId) return;
    const rating = solved ? "up" : "down";
    await Promise.all([
      api.resolve(state.conversationId, solved),
      // Replies restored after a reload have no turn id, so only the conversation is settled.
      message.turnId && api.rate(state.conversationId, message.turnId, rating),
    ]);
    dispatch({ type: "rated", replyId: message.id, rating });
    setEnded(true); // the review closes this chat; "Talk to a person" stays available
  };

  const startOver = () => {
    aborter.current?.abort();
    sessionStorage.removeItem(STORED_CONVERSATION);
    sent.current.clear();
    setEnded(false);
    setTicketId(null);
    setHandoffOpen(false);
    dispatch({ type: "reset" });
    setFocusSignal((n) => n + 1);
  };

  const draft = useCallback(async () => {
    if (!state.conversationId) return { summary: null, emailRequired: false };
    const drafted = await api.draftHandoff(state.conversationId);
    return { summary: drafted.summary, emailRequired: drafted.email_required };
  }, [api, state.conversationId]);
  const confirm = useCallback(
    async (summary: string, contactEmail: string | null) => {
      const id = (await api.confirmHandoff(state.conversationId!, summary, contactEmail)).ticket_id;
      setTicketId(id);
      return id;
    },
    [api, state.conversationId],
  );

  const rateable = answerToRate(state);
  const canHandOff = state.conversationId !== null && state.messages.length > 0 && !ticketId;
  const empty = state.messages.length === 0;

  return (
    <div className="widget">
      <header className="widget-head">
        <img className="widget-mark" src={mark} alt="" width={32} height={32} />
        <div className="widget-title">
          <h1>HE Support AI</h1>
        </div>
        <div className="widget-actions">
          {canHandOff && (
            <button type="button" className="icon-btn" aria-label="Talk to a person" title="Talk to a person" onClick={() => setHandoffOpen(true)}>
              <PersonIcon />
            </button>
          )}
          {!empty && (
            <button type="button" className="icon-btn" aria-label="New conversation" title="New conversation" onClick={startOver}>
              <PlusIcon />
            </button>
          )}
          {bridge.embedded && (
            <button type="button" className="icon-btn" aria-label="Close support" onClick={() => (setOpen(false), bridge.close())}>
              <CloseIcon />
            </button>
          )}
        </div>
      </header>

      <Banners api={api} open={open} />

      <div className="widget-log" ref={log} onScroll={onScroll}>
        {empty ? (
          <div className="welcome">
            <h2>
              Ask about <em className="pop">your test, an event or your account.</em>
            </h2>
            <p>Answers come from the HackerEarth help centre, with links to the articles used.</p>
            <ul className="suggestions" aria-label="Common questions">
              {SUGGESTIONS.map((question) => (
                <li key={question}>
                  <button type="button" className="suggestion" onClick={() => void send(question, null)}>
                    {question}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <ol className="messages" aria-label="Conversation">
            {state.messages.map((message) => (
              <li key={message.id}>
                {message.kind === "user" ? (
                  <UserBubble message={message} />
                ) : (
                  <Reply message={message} onRetry={retry} />
                )}
                {message.kind === "assistant" && canHandOff && message.flags.includes("handoff:no_answer") && (
                  <button type="button" className="btn-link inline" onClick={() => setHandoffOpen(true)}>
                    Talk to a person
                  </button>
                )}
                {message.kind === "assistant" && message.id === rateable && (
                  <Feedback
                    message={message}
                    onRate={rate}
                    onHandoff={canHandOff ? () => setHandoffOpen(true) : null}
                    supportUrl={supportUrl}
                  />
                )}
              </li>
            ))}
          </ol>
        )}
        {ticketId && !handoffOpen && (
          <p className="ticket-note" role="status">
            Ticket <span className="mono">{ticketId}</span> is with the support team. They'll follow up by email.
          </p>
        )}
      </div>

      {!atBottom && !empty && (
        <button type="button" className="jump" onClick={() => setAtBottom(true)}>
          <ArrowDownIcon size={16} />
          Latest
        </button>
      )}

      <div className="widget-foot">
        {ended ? (
          <div className="ended">
            <p>This conversation has ended.</p>
            <button type="button" className="btn-primary" onClick={startOver}>
              Start a new conversation
            </button>
          </div>
        ) : (
          <Composer busy={busy} disabled={false} onSend={(text, shot) => void send(text, shot)} focusSignal={focusSignal} />
        )}
        <p className="ai-notice">AI answers can be wrong. Check the linked articles for anything important.</p>
      </div>

      {handoffOpen && state.conversationId && (
        <HandoffPanel draft={draft} confirm={confirm} onClose={() => (setHandoffOpen(false), setFocusSignal((n) => n + 1))} />
      )}

      <div className="visually-hidden" aria-live="polite">
        {announcement}
      </div>
    </div>
  );
}

// Screen readers get the reply as words, without markdown symbols.
function plainText(markdown: string): string {
  return markdown
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[*_`#>]+/g, "")
    .replace(/^\s*(?:[-+]|\d+\.)\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}
