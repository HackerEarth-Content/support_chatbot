import { useState } from "react";
import type { AdminApi, ModeState, ServiceMode } from "../api";
import { ConfirmDialog, Panel, errorMessage } from "../components/ui";
import { fmtUsd } from "../format";

const MODES: { value: ServiceMode; title: string; body: string }[] = [
  { value: "normal", title: "On", body: "Answers from the help centre, with every safety check." },
  {
    value: "search_only",
    title: "Search only",
    body: "No model calls. Users get links to the closest help-centre articles.",
  },
  { value: "off", title: "Off", body: "No model calls. Users are asked to contact HackerEarth support." },
];

export function Controls({ api, mode, onModeChanged }: { api: AdminApi; mode: ModeState | null; onModeChanged: (m: ModeState) => void }) {
  const [choice, setChoice] = useState<ServiceMode | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);
  const [eraseId, setEraseId] = useState("");
  const [confirmErase, setConfirmErase] = useState(false);
  const [typed, setTyped] = useState("");

  const selected = choice ?? mode?.mode ?? "normal";

  const applyMode = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const state = await api.setMode(selected, reason.trim());
      onModeChanged(state);
      setChoice(null);
      setReason("");
      setMessage({ text: "Mode changed. Every server picks it up within about 10 seconds.", error: false });
    } catch (e) {
      setMessage({ text: errorMessage(e), error: true });
    } finally {
      setBusy(false);
    }
  };

  const erase = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const counts = await api.erase(eraseId.trim());
      const total = Object.values(counts).reduce((a, b) => a + b, 0);
      setMessage({ text: `Erased ${total} stored records for that user.`, error: false });
      setEraseId("");
    } catch (e) {
      setMessage({ text: errorMessage(e), error: true });
    } finally {
      setBusy(false);
      setConfirmErase(false);
      setTyped("");
    }
  };

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Controls</p>
          <h1>Switch the assistant off, or erase a user</h1>
        </div>
      </header>
      {message && (
        <p className={message.error ? "form-error banner-note" : "form-ok banner-note"} role={message.error ? "alert" : "status"}>
          {message.text}
        </p>
      )}
      <Panel
        title="Service mode"
        description={
          mode
            ? `Today's model spend: ${fmtUsd(mode.spent_today_usd)}${mode.daily_spend_cap_usd ? ` of a ${fmtUsd(mode.daily_spend_cap_usd, 0)} cap` : ""}.`
            : undefined
        }
      >
        {mode?.cause === "spend_cap" && (
          <p className="callout" data-tone="warning">
            The daily spend cap switched the assistant to search only. It comes back on at midnight UTC.
          </p>
        )}
        <form
          className="stack-form"
          onSubmit={(e) => {
            e.preventDefault();
            void applyMode();
          }}
        >
          <fieldset className="mode-options">
            <legend className="visually-hidden">Mode</legend>
            {MODES.map((m) => (
              <label key={m.value} className="mode-option" data-current={mode?.mode === m.value}>
                <input type="radio" name="mode" value={m.value} checked={selected === m.value} onChange={() => setChoice(m.value)} />
                <span className="mode-option-title">
                  {m.title}
                  {mode?.mode === m.value && <span className="label"> Now</span>}
                </span>
                <span className="mode-option-body">{m.body}</span>
              </label>
            ))}
          </fieldset>
          <div className="field">
            <label htmlFor="mode-reason">Reason, for the audit log</label>
            <input
              id="mode-reason"
              maxLength={500}
              required={selected !== "normal"}
              placeholder="Answers about billing are wrong after the pricing change"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </div>
          <div>
            <button type="submit" className="btn-primary" disabled={busy || selected === mode?.mode}>
              {selected === "normal" ? "Turn the assistant on" : selected === "off" ? "Turn the assistant off" : "Switch to search only"}
            </button>
          </div>
        </form>
      </Panel>

      <Panel title="Erase a user's data" description="Deletes their conversations, messages, screenshots and feedback. HubSpot tickets are not touched.">
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            setConfirmErase(true);
          }}
        >
          <div className="field field-grow">
            <label htmlFor="erase-id">Platform user id</label>
            <input id="erase-id" required maxLength={256} autoComplete="off" value={eraseId} onChange={(e) => setEraseId(e.target.value)} />
          </div>
          <button type="submit" className="btn-danger" disabled={busy || !eraseId.trim()}>
            Erase data
          </button>
        </form>
      </Panel>

      <ConfirmDialog
        open={confirmErase}
        title="Erase everything stored for this user?"
        confirmLabel="Erase permanently"
        danger
        busy={busy}
        confirmDisabled={typed.trim() !== eraseId.trim()}
        onCancel={() => (setConfirmErase(false), setTyped(""))}
        onConfirm={() => void erase()}
      >
        <p>This can't be undone. Type the user id to confirm.</p>
        <label className="visually-hidden" htmlFor="erase-confirm">
          User id
        </label>
        <input id="erase-confirm" autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} />
      </ConfirmDialog>
    </div>
  );
}
