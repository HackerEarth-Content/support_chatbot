import { useEffect, useRef, useState } from "react";
import { CheckIcon, CloseIcon } from "@support/brand/icons";
import { ApiError } from "@support/brand/http";

type Props = {
  draft: () => Promise<{ summary: string | null; emailRequired: boolean }>;
  confirm: (summary: string, contactEmail: string | null) => Promise<string>;
  onClose: () => void;
};

type Step =
  | { kind: "drafting" }
  | { kind: "editing"; error: string | null }
  | { kind: "sending" }
  | { kind: "sent"; ticketId: string };

const MAX = 2000;

/** "Talk to a person": the customer checks an AI-written note, then it becomes a ticket. */
export function HandoffPanel({ draft, confirm, onClose }: Props) {
  const [step, setStep] = useState<Step>({ kind: "drafting" });
  const [summary, setSummary] = useState("");
  const [emailRequired, setEmailRequired] = useState(false);
  const [email, setEmail] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    heading.current?.focus();
    let live = true;
    draft()
      .then(
        (drafted) =>
          live &&
          (setSummary(drafted.summary ?? ""), setEmailRequired(drafted.emailRequired), setStep({ kind: "editing", error: null })),
      )
      // No draft: write it yourself. Ask for an email too, as we can't tell if the token has one.
      .catch(() => live && (setEmailRequired(true), setStep({ kind: "editing", error: null })));
    return () => {
      live = false;
    };
  }, [draft]);

  const send = async () => {
    setStep({ kind: "sending" });
    try {
      setStep({ kind: "sent", ticketId: await confirm(summary.trim(), emailRequired ? email.trim() : null) });
    } catch (error) {
      const wait = error instanceof ApiError && error.retryAfterSeconds ? ` in ${error.retryAfterSeconds} seconds` : "";
      setStep({ kind: "editing", error: `Couldn't reach the support team. Try again${wait}.` });
    }
  };

  return (
    <section className="handoff" role="dialog" aria-modal="true" aria-labelledby="handoff-title"
      onKeyDown={(event) => event.key === "Escape" && step.kind !== "sending" && onClose()}>
      <header className="handoff-head">
        <h2 id="handoff-title" ref={heading} tabIndex={-1}>
          Talk to a person
        </h2>
        <button type="button" className="icon-btn" aria-label="Close" onClick={onClose} disabled={step.kind === "sending"}>
          <CloseIcon />
        </button>
      </header>

      {step.kind === "sent" ? (
        <div className="handoff-done" role="status">
          <span className="handoff-done-mark" aria-hidden="true">
            <CheckIcon />
          </span>
          <p className="handoff-done-title">Sent to the support team</p>
          <p>
            Ticket <span className="mono">{step.ticketId}</span>. The team will follow up with you by email.
          </p>
          <button type="button" className="btn-link" onClick={onClose}>
            Back to the conversation
          </button>
        </div>
      ) : (
        <form
          className="handoff-form"
          onSubmit={(event) => {
            event.preventDefault();
            void send();
          }}
        >
          <p className="handoff-intro">
            We'll create a support ticket with this note and your conversation. Check it and edit anything before
            you send.
          </p>
          <label htmlFor="handoff-summary" className="label">
            Note for the support team
          </label>
          <textarea
            id="handoff-summary"
            rows={8}
            maxLength={MAX}
            value={summary}
            disabled={step.kind !== "editing"}
            placeholder={step.kind === "drafting" ? "Writing a note from your conversation" : "Describe what you need help with"}
            onChange={(event) => setSummary(event.target.value)}
            aria-busy={step.kind === "drafting"}
          />
          {emailRequired && (
            <>
              <label htmlFor="handoff-email" className="label">
                Your email, so the team can reply
              </label>
              <input
                id="handoff-email"
                type="email"
                required
                autoComplete="email"
                value={email}
                disabled={step.kind !== "editing"}
                onChange={(event) => setEmail(event.target.value)}
              />
            </>
          )}
          {step.kind === "editing" && step.error && (
            <p className="handoff-error" role="alert">
              {step.error}
            </p>
          )}
          <div className="handoff-actions">
            <button
              type="submit"
              className="btn-primary"
              disabled={step.kind !== "editing" || summary.trim().length === 0 || (emailRequired && !email.includes("@"))}
            >
              {step.kind === "sending" ? "Sending" : "Send to support"}
            </button>
            <button type="button" className="btn-link" onClick={onClose} disabled={step.kind === "sending"}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
