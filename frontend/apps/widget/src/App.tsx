import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import mark from "@support/brand/assets/he-mark.png";
import { ApiError } from "@support/brand/http";
import {
  ArrowDownIcon,
  CloseIcon,
  CodeIcon,
  LaptopIcon,
  MailIcon,
  PersonIcon,
  PlusIcon,
  TrophyIcon,
} from "@support/brand/icons";
import { ChatApi } from "./api";
import type { createBridge } from "./bridge";
import { NO_ACTIONS, TICKET_FLAGS, answerToRate, chatReducer, initialChat, isBusy, type AssistantMessage, type ChatMessage } from "./chatState";
import { Composer } from "./components/Composer";
import { HandoffPanel, type HandoffRequest } from "./components/HandoffPanel";
import { Feedback, Reply, UserBubble } from "./components/Messages";
import { NoticeBell } from "./components/NoticeBell";
import { errorCopy } from "./errors";
import type { PreparedScreenshot } from "./screenshot";
import { sessionTokens } from "./session";
import { transition } from "./transition";

type Bridge = ReturnType<typeof createBridge>;
type Props = { bridge: Bridge; apiBase: string; supportUrl: string | null; openAtStart: boolean; askAtStart: string | null };

const STORED_CONVERSATION = "hes:conversation"; // reopened after a reload
const FULL_CONVERSATION = "hes:full"; // the one that reached its message limit
const IMAGES_FULL = "hes:images"; // "<conversation>:<limit>" once no more images are taken
const TICKETED_CONVERSATION = "hes:ticket"; // "<conversation>:<ticket>" once sent to support
const TOPICS = [
  { icon: LaptopIcon, title: "Taking a test", about: "Link, browser, webcam", ask: "My test link isn't working. What should I do?" },
  { icon: TrophyIcon, title: "Hackathons", about: "Dates, teams, prizes", ask: "Which hackathons are running now?" },
  { icon: MailIcon, title: "Invites and results", about: "Emails, shortlists", ask: "I haven't received my test invite email. What should I do?" },
  { icon: CodeIcon, title: "Code and submissions", about: "Run, submit, saving", ask: "What is the difference between Compile and Submit?" },
];
const STICK_TO_BOTTOM_PX = 80;

export function App({ bridge, apiBase, supportUrl, openAtStart, askAtStart }: Props) {
  const api = useMemo(() => new ChatApi(apiBase, sessionTokens(apiBase)), [apiBase]);
  const [state, dispatch] = useReducer(chatReducer, undefined, () => initialChat());
  const [handoffOpen, setHandoffOpen] = useState(false);
  const [ticketId, setTicketId] = useState<string | null>(null);
  const [ended, setEnded] = useState(false);
  const [full, setFull] = useState(false);
  const [imageLimit, setImageLimit] = useState<number | null>(null);
  const markImagesFull = useCallback((id: string, limit: number) => {
    sessionStorage.setItem(IMAGES_FULL, `${id}:${limit}`);
    setImageLimit(limit);
  }, []);
  const markFull = useCallback((id: string) => {
    sessionStorage.setItem(FULL_CONVERSATION, id);
    setFull(true);
    setEnded(true);
  }, []);
  const [announcement, setAnnouncement] = useState("");
  const [atBottom, setAtBottom] = useState(true);
  const [focusSignal, setFocusSignal] = useState(0);
  const [homeError, setHomeError] = useState<string | null>(null);
  const [open, setOpen] = useState(openAtStart);
  const log = useRef<HTMLDivElement>(null);
  const sent = useRef(new Map<string, { text: string; shot: PreparedScreenshot | null }>());
  const aborter = useRef<AbortController | null>(null);
  const busy = isBusy(state);

  // A reload in the same tab brings the conversation back.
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
        dispatch({ type: "conversation_started", conversationId: stored });
        dispatch({ type: "transcript", conversationId: stored, messages });
        if (sessionStorage.getItem(FULL_CONVERSATION) === stored) markFull(stored);
        const [imagesFor, limit] = sessionStorage.getItem(IMAGES_FULL)?.split(":") ?? [];
        if (imagesFor === stored) markImagesFull(stored, Number(limit));
        const [ticketFor, ticket] = sessionStorage.getItem(TICKETED_CONVERSATION)?.split(":") ?? [];
        if (ticketFor === stored) {
          setTicketId(ticket ?? null);
          setEnded(true);
        }
      })
      .catch(() => sessionStorage.removeItem(STORED_CONVERSATION));
  }, [api, markFull, markImagesFull]);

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
    if (state.conversationId) return state.conversationId;
    const { id } = await api.startConversation();
    dispatch({ type: "conversation_started", conversationId: id });
    sessionStorage.setItem(STORED_CONVERSATION, id);
    return id;
  }, [api, state.conversationId]);

  const send = useCallback(
    async (text: string, shot: PreparedScreenshot | null) => {
      const replyId = crypto.randomUUID();
      sent.current.set(replyId, { text, shot });
      const show = () => {
        dispatch({
          type: "sent",
          replyId,
          user: { kind: "user", id: crypto.randomUUID(), text, imageUrl: shot?.previewUrl },
        });
        setAtBottom(true);
        setAnnouncement("");
      };
      // Only the first message changes screens. Waited for, so the reply can't overtake it.
      if (log.current?.querySelector(".welcome")) await transition(show);
      else show();
      const controller = new AbortController();
      aborter.current = controller;
      let reply = "";
      let conversationId: string | undefined;
      try {
        conversationId = await ensureConversation();
        await api.send(
          conversationId,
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
              if (flags.includes("limit_reached")) markFull(conversationId!);
              const images = flags.find((flag) => flag.startsWith("images_full:"));
              if (images) markImagesFull(conversationId!, Number(images.split(":")[1]));
            },
          },
          controller.signal,
        );
        setAnnouncement(plainText(reply).slice(0, 600));
      } catch (error) {
        if (controller.signal.aborted) return;
        // 404: this tab got a new session, and the old conversation is not its own.
        if (error instanceof ApiError && error.status === 404) setEnded(true);
        if (error instanceof ApiError && error.status === 409 && error.message.includes("ended")) setEnded(true);
        // Only reached if the limit was lowered mid-chat: the notice replaces the error and its retry.
        if (error instanceof ApiError && error.status === 429 && error.message.includes("turn limit")) {
          dispatch({ type: "unsent", replyId });
          markFull(conversationId!);
          return;
        }
        dispatch({ type: "failed", replyId, error: errorCopy(error) });
        setAnnouncement(errorCopy(error));
      }
    },
    [api, ensureConversation, markFull, markImagesFull],
  );

  // A question from the host page's button: sent as if typed, unless the chat can't take one now.
  const ask = useRef<(question: string | null) => void>(() => {});
  ask.current = (question) => {
    if (question && !busy && !ended) void send(question, null);
  };
  useEffect(
    () =>
      bridge.onOpened((question) => {
        setOpen(true);
        setFocusSignal((n) => n + 1);
        ask.current(question);
      }),
    [bridge],
  );
  const askedAtStart = useRef(false);
  useEffect(() => {
    // Clicked before the widget had loaded. A chat being restored is left as it was.
    if (askedAtStart.current || sessionStorage.getItem(STORED_CONVERSATION)) return;
    askedAtStart.current = true;
    ask.current(askAtStart);
  }, [askAtStart]);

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
    void transition(() => {
      setEnded(false);
      setFull(false);
      setImageLimit(null);
      setTicketId(null);
      setHandoffOpen(false);
      dispatch({ type: "reset" });
      setFocusSignal((n) => n + 1);
    });
  };

  const openForm = useCallback(async () => {
    if (!state.conversationId) return "";
    return (await api.openHandoffForm(state.conversationId)).test_reference;
  }, [api, state.conversationId]);
  const confirm = useCallback(
    async (request: HandoffRequest) => {
      const { ticket_id } = await api.confirmHandoff(state.conversationId!, request);
      sessionStorage.setItem(TICKETED_CONVERSATION, `${state.conversationId}:${ticket_id}`);
      setTicketId(ticket_id);
      setEnded(true);
    },
    [api, state.conversationId],
  );

  // From the home screen there is no chat yet, and a ticket needs one to hang from.
  const talkToPerson = async () => {
    try {
      await ensureConversation();
      setHandoffOpen(true);
    } catch (error) {
      setAnnouncement(errorCopy(error));
      setHomeError(errorCopy(error));
    }
  };

  const covered = handoffOpen; // by the support form, below the header
  const rateable = answerToRate(state);
  const canHandOff = state.conversationId !== null && state.messages.length > 0 && !ticketId;
  const empty = state.messages.length === 0;
  const latest = state.messages.at(-1);

  // On the home screen the question box sits under the headline; in a chat, at the bottom.
  const composer = (
    <Composer imageLimit={imageLimit} busy={busy} disabled={false} onSend={(text, shot) => void send(text, shot)} focusSignal={focusSignal} />
  );

  return (
    <div className="widget">
      <header className="widget-head">
        <img className="widget-mark" src={mark} alt="" width={32} height={32} />
        <div className="widget-title">
          <h1>HE Support AI</h1>
        </div>
        <div className="widget-actions">
          <NoticeBell api={api} open={open} />
          {!empty && (
            <button type="button" className="icon-btn" aria-label="New conversation" title="New conversation" onClick={startOver} disabled={handoffOpen}>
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

      <div className="widget-log" ref={log} onScroll={onScroll} inert={covered}>
        {empty ? (
          <div className="welcome">
            <div className="welcome-hero">
              <h2>Need help with a test?</h2>
              <p>Ask about a test, your code or a hackathon.</p>
            </div>
            <div className="welcome-ask">{composer}</div>
            <ul className="topics" aria-label="Common topics">
              {TOPICS.map(({ icon: TopicIcon, title, about, ask: question }) => (
                <li key={title}>
                  <button type="button" className="topic" disabled={busy} onClick={() => void send(question, null)}>
                    <TopicIcon size={24} />
                    <strong>{title}</strong>
                    <span>{about}</span>
                  </button>
                </li>
              ))}
            </ul>
            {!ticketId && (
              <div className="welcome-person">
                <PersonIcon />
                <span>Need our support team?</span>
                <button type="button" className="btn-link" onClick={() => void talkToPerson()}>
                  Talk to a person
                </button>
                {homeError && <p role="alert">{homeError}</p>}
              </div>
            )}
          </div>
        ) : (
          <ol className="messages" aria-label="Conversation">
            {state.messages.map((message) => (
              <li key={message.id}>
                {message.kind === "user" ? (
                  <UserBubble message={message} />
                ) : (
                  <Reply message={message} onRetry={ended ? undefined : retry} />
                )}
                {message.kind === "assistant" && message.id === rateable && !ticketId && (
                  <Feedback
                    message={message}
                    onRate={rate}
                    onHandoff={canHandOff ? () => setHandoffOpen(true) : null}
                    supportUrl={supportUrl}
                  />
                )}
                {/* After the vote, set apart from the reply. A "No" shows its own button. */}
                {message.kind === "assistant" &&
                  canHandOff &&
                  !message.rating &&
                  !message.flags.some((flag) => NO_ACTIONS.has(flag)) &&
                  ((message === latest && message.phase === "done") || message.flags.includes("handoff:no_answer")) &&
                  (message === latest && message.flags.some((flag) => TICKET_FLAGS.has(flag)) ? (
                    <button type="button" className="btn-primary person-cta" onClick={() => setHandoffOpen(true)}>
                      Raise a support ticket
                    </button>
                  ) : (
                    <p className="still-stuck">
                      <span>Still stuck?</span>
                      <button type="button" className="btn-link" onClick={() => setHandoffOpen(true)}>
                        {message.flags.some((flag) => TICKET_FLAGS.has(flag) || flag === "handoff:no_answer")
                          ? "Raise a support ticket"
                          : "Talk to a person"}
                      </button>
                    </p>
                  ))}
              </li>
            ))}
          </ol>
        )}
      </div>

      {!atBottom && !empty && (
        <button type="button" className="jump" onClick={() => setAtBottom(true)}>
          <ArrowDownIcon size={16} />
          Latest
        </button>
      )}

      <div className="widget-foot" inert={covered}>
        {ended ? (
          <div className="ended">
            <p role="status">
              {ticketId
                ? "Your request is with the support team. They'll follow up by email."
                : full
                  ? "This conversation has reached its message limit."
                  : "This conversation has ended."}
            </p>
            {/* After a "No", reaching a person is the one primary action. */}
            <button
              type="button"
              className={!ticketId && latest?.kind === "assistant" && latest.rating === "down" ? "btn-link" : "btn-primary"}
              onClick={startOver}
            >
              Start a new conversation
            </button>
          </div>
        ) : (
          !empty && composer
        )}
        <p className="ai-notice">AI answers can be wrong. Check the linked articles for anything important.</p>
      </div>

      {handoffOpen && state.conversationId && (
        <HandoffPanel open={openForm} confirm={confirm} needsDetails={empty} onStartOver={startOver} onClose={() => {
          // Sent from the home screen: there is no chat to go back to.
          if (ticketId && empty) return startOver();
          setHandoffOpen(false);
          setFocusSignal((n) => n + 1);
        }} />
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
