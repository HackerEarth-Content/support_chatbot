import { useEffect, useState } from "react";
import type { AdminApi, RuntimeSetting } from "../api";
import { ErrorNote, Loading, Panel, Tag, errorMessage } from "../components/ui";
import { fmtDateTime, fmtSetting } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

export function Settings({ api }: { api: AdminApi }) {
  const changes = useLiveKey();
  const settings = useResource(() => api.settings(), [api, changes]);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Settings</p>
          <h1>Limits the assistant runs with</h1>
          <p className="page-lead">
            Changes reach every server within 10 seconds, no deploy needed, and go into the audit log. Model choice and
            data retention stay in the deployment settings.
          </p>
        </div>
      </header>
      {settings.error != null && <ErrorNote error={settings.error} onRetry={settings.reload} />}
      {settings.loading && !settings.data && <Loading />}
      {settings.data && (
        <>
          <Panel title="Spend" description="What the assistant may spend on model calls, and when you hear about it.">
            <SettingList api={api} items={settings.data.filter((s) => s.unit === "usd" || s.unit === "times")} />
          </Panel>
          <Panel title="Quality and limits" description="Checks on answers, and how much one user can ask.">
            <SettingList api={api} items={settings.data.filter((s) => s.unit === "share" || s.unit === "count")} />
          </Panel>
        </>
      )}
    </div>
  );
}

function SettingList({ api, items }: { api: AdminApi; items: RuntimeSetting[] }) {
  return (
    <ul className="setting-list">
      {items.map((s) => (
        <SettingRow key={s.name} api={api} setting={s} />
      ))}
    </ul>
  );
}

// Shares are edited as percentages; everything else as stored.
const toInput = (s: RuntimeSetting, value: number) => String(s.unit === "share" ? +(value * 100).toFixed(4) : value);
const fromInput = (s: RuntimeSetting, text: string) => (s.unit === "share" ? Number(text) / 100 : Number(text));

function SettingRow({ api, setting }: { api: AdminApi; setting: RuntimeSetting }) {
  const [draft, setDraft] = useState<string | null>(null); // null: not being edited
  const [editedFrom, setEditedFrom] = useState(setting.value);
  const [status, setStatus] = useState<{ busy: boolean; message: string | null; error: boolean }>({
    busy: false,
    message: null,
    error: false,
  });
  const [saved, setSaved] = useState(setting);
  useEffect(() => setSaved(setting), [setting]);

  const id = `setting-${setting.name}`;
  const value = draft ?? toInput(saved, saved.value);
  const parsed = fromInput(saved, value);
  const dirty = draft !== null && parsed !== saved.value;
  const changedUnderYou = draft !== null && saved.value !== editedFrom;
  const min = saved.unit === "share" ? saved.minimum * 100 : saved.minimum;
  const max = saved.unit === "share" ? saved.maximum * 100 : saved.maximum;

  const apply = async (work: () => Promise<RuntimeSetting[]>, done: string) => {
    setStatus({ busy: true, message: null, error: false });
    try {
      const all = await work();
      const fresh = all.find((s) => s.name === saved.name);
      if (fresh) setSaved(fresh);
      setDraft(null);
      setStatus({ busy: false, message: done, error: false });
    } catch (e) {
      setStatus({ busy: false, message: errorMessage(e), error: true });
    }
  };

  return (
    <li className="setting">
      <form
        className="setting-form"
        onSubmit={(e) => {
          e.preventDefault();
          if (dirty) void apply(() => api.setSetting(saved.name, parsed), "Saved. Every server uses it within 10 seconds.");
        }}
      >
        <div className="setting-text">
          <label htmlFor={id} className="setting-label">
            {saved.label}
          </label>
          <p className="setting-help" id={`${id}-help`}>
            {saved.help}
          </p>
          <p className="setting-meta">
            {saved.overridden ? (
              <>
                <Tag tone="warning">Changed</Tag> by {saved.updated_by}
                {saved.updated_at ? `, ${fmtDateTime(saved.updated_at)}` : ""}. Default {fmtSetting(saved.unit, saved.default)}.
              </>
            ) : (
              <>Default from the deployment.</>
            )}
          </p>
        </div>
        <div className="setting-control">
          <div className="input-affix" data-unit={saved.unit}>
            {saved.unit === "usd" && <span aria-hidden="true">$</span>}
            <input
              id={id}
              type="number"
              inputMode="decimal"
              step={saved.integer ? 1 : "any"}
              min={min}
              max={max}
              required
              aria-describedby={`${id}-help`}
              value={value}
              onChange={(e) => {
                if (draft === null) setEditedFrom(saved.value);
                setDraft(e.target.value);
                setStatus((s) => ({ ...s, message: null }));
              }}
            />
            {saved.unit === "share" && <span aria-hidden="true">%</span>}
            {saved.unit === "times" && <span aria-hidden="true">x</span>}
          </div>
          <div className="setting-actions">
            {dirty && (
              <>
                <button type="submit" className="btn-primary" disabled={status.busy}>
                  Save
                </button>
                <button type="button" className="btn-link" onClick={() => setDraft(null)}>
                  Cancel
                </button>
              </>
            )}
            {!dirty && saved.overridden && (
              <button
                type="button"
                className="btn-link"
                disabled={status.busy}
                onClick={() => void apply(() => api.resetSetting(saved.name), "Back to the default.")}
              >
                Reset to default
              </button>
            )}
          </div>
        </div>
      </form>
      {changedUnderYou && (
        <p className="callout" data-tone="warning" role="status">
          {saved.updated_by ?? "Someone"} changed this to {fmtSetting(saved.unit, saved.value)} while you were editing. Saving
          replaces their value.
        </p>
      )}
      {status.message && (
        <p className={status.error ? "form-error" : "form-ok"} role={status.error ? "alert" : "status"}>
          {status.message}
        </p>
      )}
    </li>
  );
}
