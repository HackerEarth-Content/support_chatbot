import { useEffect, useRef, useState } from "react";
import { CheckIcon } from "@support/brand/icons";
import { ApiError } from "@support/brand/http";
import { waitCopy } from "../errors";

export type HandoffRequest = { contact_email: string; test_reference: string; details: string };

type Props = {
  open: () => Promise<string>;
  confirm: (request: HandoffRequest) => Promise<void>;
  onClose: () => void;
  onStartOver: () => void;
  needsDetails: boolean; // no chat to send, so the words are all support gets
};

type Step = { kind: "editing"; error: string | null } | { kind: "sending" } | { kind: "sent" };

/** The sliding bar always plays in full, however quickly the request is accepted. */
const SEND_ANIMATION_MS = 1500;

/** Stricter than the browser's own check, which accepts "name@domain". */
const EMAIL = /^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/;

/** "Talk to a person": the user leaves an email, then it becomes a ticket. */
export function HandoffPanel({ open, confirm, onClose, onStartOver, needsDetails }: Props) {
  const [step, setStep] = useState<Step>({ kind: "editing", error: null });
  const [email, setEmail] = useState("");
  const [emailLeft, setEmailLeft] = useState(false); // judged only once they move on
  const [testReference, setTestReference] = useState("");
  const [details, setDetails] = useState("");
  const firstField = useRef<HTMLInputElement>(null);

  useEffect(() => {
    firstField.current?.focus({ preventScroll: true });
    // Only fills in what the user hasn't typed; the form works without it.
    open()
      .then((known) => setTestReference((typed) => typed || known))
      .catch(() => {});
  }, [open]);

  const emailOk = EMAIL.test(email.trim());
  const emailWrong = emailLeft && email !== "" && !emailOk;

  const send = async () => {
    setStep({ kind: "sending" });
    try {
      await Promise.all([
        confirm({ contact_email: email.trim(), test_reference: testReference.trim(), details: details.trim() }),
        new Promise((done) => setTimeout(done, SEND_ANIMATION_MS)),
      ]);
      setStep({ kind: "sent" });
    } catch (error) {
      const wait = error instanceof ApiError && error.retryAfterSeconds ? ` in ${waitCopy(error.retryAfterSeconds)}` : "";
      const message =
        error instanceof ApiError && error.status === 422
          ? "Check your email address: it can't receive mail."
          : `Couldn't reach the support team. Try again${wait}.`;
      setStep({ kind: "editing", error: message });
    }
  };

  return (
    <section className="handoff" role="dialog" aria-label="Talk to a person"
      onKeyDown={(event) => event.key === "Escape" && step.kind !== "sending" && onClose()}>
      {step.kind === "sent" ? (
        <div className="handoff-done" role="status">
          <span className="handoff-done-mark" aria-hidden="true">
            <CheckIcon />
          </span>
          <p className="handoff-done-title">Your request has been sent</p>
          <p>The support team will follow up with you by email.</p>
          <button type="button" className="btn-primary" autoFocus onClick={onStartOver}>
            Start a new conversation
          </button>
        </div>
      ) : (
        <form
          className="handoff-form"
          onSubmit={(event) => {
            event.preventDefault();
            if (emailOk) void send();
          }}
        >
          <label htmlFor="handoff-email" className="label">
            Your email, so the team can reply{" "}
            <span className="required" aria-hidden="true">*</span>
          </label>
          <input
            id="handoff-email"
            ref={firstField}
            type="email"
            required
            autoComplete="email"
            value={email}
            disabled={step.kind !== "editing"}
            onChange={(event) => setEmail(event.target.value)}
            onBlur={() => setEmailLeft(true)}
            aria-invalid={emailWrong}
            aria-describedby={emailWrong ? "handoff-email-error" : undefined}
          />
          {emailWrong && (
            <p id="handoff-email-error" className="handoff-error" role="alert">
              Enter a full email address, like name@example.com.
            </p>
          )}
          <label htmlFor="handoff-test" className="label">
            Test or event name, or test link
          </label>
          <input
            id="handoff-test"
            maxLength={300}
            aria-describedby="handoff-test-hint"
            value={testReference}
            disabled={step.kind !== "editing"}
            onChange={(event) => setTestReference(event.target.value)}
          />
          <p id="handoff-test-hint" className="handoff-intro">
            Optional. It helps us find the problem faster.
          </p>
          <label htmlFor="handoff-details" className="label">
            What went wrong{" "}
            {needsDetails ? <span className="required" aria-hidden="true">*</span> : "(optional)"}
          </label>
          <textarea
            id="handoff-details"
            rows={3}
            maxLength={1000}
            required={needsDetails}
            placeholder="For example, the exact error message"
            value={details}
            disabled={step.kind !== "editing"}
            onChange={(event) => setDetails(event.target.value)}
          />
          {!needsDetails && <p className="handoff-intro">Your chat is sent to the support team with this request.</p>}
          {step.kind === "sending" && (
            <div className="handoff-sending" role="status">
              <span className="handoff-sending-bar" aria-hidden="true" />
              <span className="label">Sending your request</span>
            </div>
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
              disabled={step.kind !== "editing" || !emailOk || (needsDetails && !details.trim())}
            >
              Send to support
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
