import { useState } from "react";
import type { AdminApi, AuditEntry, ModeState, ServiceMode } from "../api";
import { ConfirmDialog, ErrorNote, Loading, Panel, errorMessage } from "../components/ui";
import { fmtDateTime, fmtUsd } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

const MODES: { value: ServiceMode; title: string; body: string }[] = [
  { value: "normal", title: "On", body: "Answers from the help centre, with every safety check." },
  {
    value: "search_only",
    title: "Search only",
    body: "No model calls. Users get links to the closest help-centre articles.",
  },
  { value: "off", title: "Off", body: "No model calls. Users are asked to contact HackerEarth support." },
];

/** A change waiting for its confirm step. */
type Pending = { title: string; body: string; apply: () => Promise<string> };

export function Controls({ api, mode, onModeChanged }: { api: AdminApi; mode: ModeState | null; onModeChanged: (m: ModeState) => void }) {
  const changes = useLiveKey();
  const controls = useResource(api.controls, [api, changes]);
  const [choice, setChoice] = useState<ServiceMode | null>(null);
  const [reason, setReason] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);

  const selected = choice ?? mode?.mode ?? "normal";
  const picked = MODES.find((m) => m.value === selected)!;

  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    setMessage(null);
    try {
      setMessage({ text: await pending.apply(), error: false });
      controls.reload();
    } catch (e) {
      setMessage({ text: errorMessage(e), error: true });
    } finally {
      setBusy(false);
      setPending(null);
    }
  };

  const askMode = () =>
    setPending({
      title: `Change the mode to “${picked.title}”?`,
      body: picked.body,
      apply: async () => {
        onModeChanged(await api.setMode(selected, reason.trim()));
        setChoice(null);
        setReason("");
        return "Mode changed. Every server picks it up within about 10 seconds.";
      },
    });

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Controls</h1>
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
            askMode();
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

      <Panel title="Features" description="Each takes effect within about 10 seconds.">
        {controls.error != null && <ErrorNote error={controls.error} onRetry={controls.reload} />}
        {controls.data == null ? (
          controls.error == null && <Loading />
        ) : (
          <ul className="switches">
            {controls.data.switches.map((s) => (
              <li key={s.name}>
                <div>
                  <h3 id={`switch-${s.name}`}>{s.label}</h3>
                  <p>{s.help}</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={s.enabled}
                  aria-labelledby={`switch-${s.name}`}
                  className="switch"
                  disabled={busy}
                  onClick={() =>
                    setPending({
                      title: `Turn ${s.label.toLowerCase()} ${s.enabled ? "off" : "on"}?`,
                      body: s.enabled ? s.help : "It works as before within about 10 seconds.",
                      apply: async () => {
                        await api.setSwitch(s.name, !s.enabled);
                        return `${s.label} is ${s.enabled ? "off" : "on"}.`;
                      },
                    })
                  }
                >
                  <span aria-hidden="true">{s.enabled ? "On" : "Off"}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      <details className="panel recent">
        <summary>
          <h2>Mode history</h2>
          <span className="panel-description">The newest 20 changes to the mode or a feature</span>
        </summary>
        {controls.data && controls.data.history.length === 0 && <p className="empty-note">No changes recorded yet.</p>}
        <ol className="activity">
          {controls.data?.history.map((entry) => (
            <li key={entry.id}>
              <span className="activity-what">{describeChange(entry, controls.data!.switches)}</span>
              <span className="activity-meta">
                {entry.actor_email}, <time dateTime={entry.created_at}>{fmtDateTime(entry.created_at)}</time>
              </span>
            </li>
          ))}
        </ol>
      </details>

      <ConfirmDialog
        open={pending !== null}
        title={pending?.title ?? ""}
        confirmLabel="Confirm"
        busy={busy}
        onCancel={() => setPending(null)}
        onConfirm={() => void confirm()}
      >
        <p>{pending?.body}</p>
      </ConfirmDialog>
    </div>
  );
}

function describeChange(entry: AuditEntry, switches: { name: string; label: string }[]): string {
  if (entry.action === "switch_set") {
    const label = switches.find((s) => s.name === entry.target)?.label ?? entry.target;
    return `${label} turned ${entry.details.enabled ? "on" : "off"}`;
  }
  const mode = MODES.find((m) => m.value === entry.target)?.title ?? entry.target;
  return `Mode: ${mode}${entry.details.reason ? ` (${String(entry.details.reason)})` : ""}`;
}
