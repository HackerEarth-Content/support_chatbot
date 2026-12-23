import { memo, useEffect, useMemo, useState } from "react";
import { ArticleIcon, AlertIcon, ExternalIcon } from "@support/brand/icons";
import type { AssistantMessage, Source, UserMessage } from "../chatState";
import { renderMarkdown } from "../markdown";

export function UserBubble({ message }: { message: UserMessage }) {
  return (
    <div className="msg msg-user">
      <div className="bubble">
        {message.imageUrl && <img className="bubble-image" src={message.imageUrl} alt="Your screenshot" />}
        <p className="bubble-text">{message.text}</p>
      </div>
    </div>
  );
}

const READING_LABEL_MS = 900;

/** Thinking until the lookup returns, then reading, then evaluating until the first words. The
 * API's "read" and "answer" events arrive together, so a timer separates the last two. */
function ReplyStatus({ phase }: { phase: "waiting" | "reading" }) {
  const [evaluating, setEvaluating] = useState(false);
  useEffect(() => {
    if (phase !== "reading") return;
    const timer = setTimeout(() => setEvaluating(true), READING_LABEL_MS);
    return () => clearTimeout(timer);
  }, [phase]);
  return (
    <div className="reply-status" role="status">
      <span className="reply-status-bar" aria-hidden="true" />
      <span className="label">{phase === "waiting" ? "Thinking" : evaluating ? "Evaluating" : "Reading references"}</span>
    </div>
  );
}

type ReplyProps = {
  message: AssistantMessage;
  onRetry?: (message: AssistantMessage) => void;
};

export const Reply = memo(function Reply({ message, onRetry }: ReplyProps) {
  const streaming = message.phase === "writing";
  const html = useMemo(() => renderMarkdown(message.text, streaming), [message.text, streaming]);
  const pendingPhase = message.phase === "waiting" || message.phase === "reading" ? message.phase : null;

  return (
    <div className="msg msg-assistant" aria-busy={pendingPhase !== null || streaming}>
      {pendingPhase && <ReplyStatus phase={pendingPhase} />}
      {message.text && <div className="prose" dangerouslySetInnerHTML={{ __html: html }} />}
      {message.phase === "failed" && (
        <div className="reply-error" role="alert">
          <AlertIcon size={18} />
          <p>{message.error}</p>
          {onRetry && (
            <button type="button" className="btn-link" onClick={() => onRetry(message)}>
              Send again
            </button>
          )}
        </div>
      )}
      {message.phase === "done" && message.sources.length > 0 && <Sources sources={message.sources} />}
    </div>
  );
});

function Sources({ sources }: { sources: Source[] }) {
  return (
    <section className="sources" aria-label="Sources">
      <h3 className="label">From the help centre</h3>
      <ul>
        {sources.map((source) => (
          <li key={source.article_id}>
            <a className="source-card" href={source.url} target="_blank" rel="noopener noreferrer">
              <ArticleIcon size={18} />
              <span className="source-title">{source.title}</span>
              <ExternalIcon size={16} className="source-open" />
              <span className="visually-hidden">(opens in a new tab)</span>
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}

type FeedbackProps = {
  message: AssistantMessage;
  onRate: (message: AssistantMessage, solved: boolean) => Promise<void>;
  onHandoff: (() => void) | null;
  supportUrl: string | null;
};

/** "Did this solve your issue?": one answer per conversation. Once answered, only the outcome
 * line stays; the question is not offered again. */
export function Feedback({ message, onRate, onHandoff, supportUrl }: FeedbackProps) {
  const [state, setState] = useState<"idle" | "sending" | "failed">("idle");

  const rate = async (solved: boolean) => {
    setState("sending");
    try {
      await onRate(message, solved);
      setState("idle");
    } catch {
      setState("failed");
    }
  };

  if (message.rating === "up") {
    return (
      <div className="feedback">
        <p className="feedback-note" role="status">
          Thanks, glad that helped.
        </p>
      </div>
    );
  }
  if (message.rating === "down") {
    return (
      <div className="feedback">
        <p className="feedback-note" role="status">
          Sorry it didn't.{" "}
          {onHandoff ? (
            "Our support team can take it from here."
          ) : supportUrl ? (
            <a href={supportUrl} target="_blank" rel="noopener noreferrer">
              Contact HackerEarth support
            </a>
          ) : (
            "Please contact HackerEarth support."
          )}
        </p>
        {onHandoff && (
          <button type="button" className="btn-primary person-cta" onClick={onHandoff}>
            Talk to a person
          </button>
        )}
      </div>
    );
  }
  return (
    <div className="feedback">
      <div className="feedback-row" role="group" aria-labelledby={`solved-${message.id}`}>
        <span className="feedback-question" id={`solved-${message.id}`}>
          Did this solve your issue?
        </span>
        <button type="button" className="btn-link" disabled={state === "sending"} onClick={() => void rate(true)}>
          Yes
        </button>
        <button type="button" className="btn-link" disabled={state === "sending"} onClick={() => void rate(false)}>
          No
        </button>
      </div>
      {state === "failed" && (
        <p className="feedback-note" role="alert">
          Your answer didn't send. Try again.
        </p>
      )}
    </div>
  );
}
