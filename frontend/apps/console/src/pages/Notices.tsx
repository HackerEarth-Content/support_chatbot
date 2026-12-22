import { useState } from "react";
import type { AdminApi } from "../api";
import { ErrorNote, Loading, Panel, Tag, errorMessage } from "../components/ui";
import { fmtDateTime, personaLabel } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

const DURATIONS = [
  { hours: 4, label: "4 hours" },
  { hours: 24, label: "1 day" },
  { hours: 72, label: "3 days" },
  { hours: 168, label: "7 days" },
  { hours: 720, label: "30 days" },
];

const MAX_BANNER = 200; // the API's limit

export function Notices({ api }: { api: AdminApi }) {
  const changes = useLiveKey();
  const notices = useResource(() => api.notices(), [api, changes]);
  const [body, setBody] = useState("");
  const [audience, setAudience] = useState("");
  const [category, setCategory] = useState("");
  const [hours, setHours] = useState(24);
  const [banner, setBanner] = useState(false);
  const limit = banner ? MAX_BANNER : 1000;
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null);

  const run = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setMessage(null);
    try {
      await work();
      setMessage({ text: done, error: false });
      notices.reload();
      return true;
    } catch (e) {
      setMessage({ text: errorMessage(e), error: true });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const pin = () =>
    run(
      () =>
        api.addNotice({
          body: body.trim(),
          scope_persona: audience || null,
          scope_category_path: category.trim() || null,
          show_banner: banner,
          expires_at: new Date(Date.now() + hours * 3_600_000).toISOString(),
        }),
      banner ? "Notice pinned. It shows when someone opens the chat." : "Notice pinned. It applies from the next message.",
    ).then((ok) => ok && (setBody(""), setCategory(""), setBanner(false)));

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Pinned notices</p>
          <h1>Tell the assistant what's happening</h1>
          <p className="page-lead">
            The assistant uses a notice when a question is related to it, until it expires: an outage, a known bug, a
            policy change not yet in the help centre. Add a banner when everyone should see it without asking.
          </p>
        </div>
      </header>
      {message && (
        <p className={message.error ? "form-error banner-note" : "form-ok banner-note"} role={message.error ? "alert" : "status"}>
          {message.text}
        </p>
      )}
      <Panel title="Pin a notice">
        <form
          className="stack-form"
          onSubmit={(e) => {
            e.preventDefault();
            void pin();
          }}
        >
          <div className="field">
            <label htmlFor="notice-body">Notice</label>
            <textarea
              id="notice-body"
              rows={3}
              required
              maxLength={1000}
              placeholder="Proctored tests on Chrome 131 may not start. Ask candidates to use another browser until we fix it."
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
            <span className={body.length > limit ? "form-error" : "field-hint"}>
              {body.length} / {limit}
              {body.length > limit && ". Shorten it to show it as a banner."}
            </span>
          </div>
          <div className="field-row">
            <div className="field">
              <label htmlFor="notice-audience">Audience</label>
              <select id="notice-audience" value={audience} onChange={(e) => setAudience(e.target.value)}>
                <option value="">Everyone</option>
                <option value="recruiter">Recruiters</option>
                <option value="admin">Customer admins</option>
                <option value="community">Candidates</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="notice-hours">Expires after</label>
              <select id="notice-hours" value={hours} onChange={(e) => setHours(Number(e.target.value))}>
                {DURATIONS.map((d) => (
                  <option key={d.hours} value={d.hours}>
                    {d.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field field-grow">
              <label htmlFor="notice-category">Help-centre category (optional)</label>
              <input
                id="notice-category"
                maxLength={300}
                placeholder="Assessments > Proctoring"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
              />
            </div>
          </div>
          <label className="check">
            <input type="checkbox" checked={banner} onChange={(e) => setBanner(e.target.checked)} />
            <span>
              Show as a banner in the chat
              <span className="cell-sub">Users see this text word for word at the top of the chat, so write it for them.</span>
            </span>
          </label>
          <div>
            <button type="submit" className="btn-primary" disabled={busy || !body.trim() || body.trim().length > limit}>
              Pin notice
            </button>
          </div>
        </form>
      </Panel>
      <Panel title="Active notices">
        {notices.error != null && <ErrorNote error={notices.error} onRetry={notices.reload} />}
        {notices.loading && !notices.data && <Loading />}
        {notices.data?.length === 0 && <p className="empty-note">No notices are active. The assistant answers from the help centre alone.</p>}
        <ul className="notice-list">
          {notices.data?.map((n) => (
            <li key={n.id} className="notice">
              <p className="notice-body">{n.body}</p>
              <div className="notice-meta">
                <Tag>{n.scope_persona ? personaLabel(n.scope_persona) : "Everyone"}</Tag>
                {n.show_banner && <Tag tone="warning">Banner in chat</Tag>}
                {n.scope_category_path && <Tag>{n.scope_category_path}</Tag>}
                <span>
                  Expires {fmtDateTime(n.expires_at)}, pinned by {n.owner_email}
                </span>
                <button
                  type="button"
                  className="btn-link"
                  disabled={busy}
                  onClick={() => void run(() => api.removeNotice(n.id), "Notice removed.")}
                >
                  Remove
                </button>
              </div>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}
