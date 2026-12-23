import { useState } from "react";
import type { AdminApi, ChallengeDetail, ChallengeRow, ChallengeState, ChallengeVersion, RefreshOutcome } from "../api";
import { ConfirmDialog, ErrorNote, Loading, Panel, Segmented, Tag, errorMessage } from "../components/ui";
import { fmtAgo, fmtDateTime } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

type Tab = "live" | "review" | "draft" | "paused" | "archived";
type Message = { text: string; error: boolean; href?: string } | null;

const STATE_TONE: Record<ChallengeState, "success" | "warning" | "neutral"> = {
  live: "success",
  draft: "warning",
  paused: "neutral",
  archived: "neutral",
};
const STATE_LABEL: Record<ChallengeState, string> = {
  live: "In the bot",
  draft: "Draft",
  paused: "Paused",
  archived: "Archived",
};
const OUTCOME_TEXT = {
  created: "added. Review its first version before the bot uses it.",
  already_tracked: "already tracked; this link is known.",
  alias_added: "this link leads to an event already tracked, so it was added to that event.",
};

function inTab(row: ChallengeRow, tab: Tab) {
  return tab === "review" ? row.pending_review : row.state === tab;
}

function useAction(onDone: () => void) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<Message>(null);
  const run = async (work: () => Promise<string | { text: string; href: string }>, working = "Working…") => {
    setBusy(true);
    setMessage({ text: working, error: false });
    try {
      const done = await work();
      setMessage({ error: false, ...(typeof done === "string" ? { text: done } : done) });
      onDone();
      return true;
    } catch (e) {
      setMessage({ text: errorMessage(e), error: true });
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, message, run, dismiss: () => setMessage(null) };
}

function Note({ message, onDismiss }: { message: Message; onDismiss: () => void }) {
  if (!message) return null;
  return (
    <p className={`${message.error ? "form-error" : "form-ok"} banner-note toast`} role={message.error ? "alert" : "status"}>
      {message.text} {message.href && <a href={message.href}>Review it</a>}{" "}
      <button type="button" className="btn-link" onClick={onDismiss}>
        Dismiss
      </button>
    </p>
  );
}

function refreshText(outcome: RefreshOutcome) {
  if (outcome.result === "failed") return `Could not fetch the page: ${outcome.error}`;
  if (outcome.result === "unchanged")
    return outcome.reverted_to_published
      ? "The page is back to the approved text; the pending change was dropped."
      : "Re-scraped: the page has not changed.";
  const topics = outcome.changed_topics?.length ? ` (${outcome.changed_topics.join(", ")})` : "";
  return outcome.published
    ? `Re-scraped: a wording change${topics} went live on its own.`
    : `Re-scraped: the page changed${topics}. Review it before the bot uses it.`;
}

export function Challenges({ api }: { api: AdminApi }) {
  const changes = useLiveKey();
  const rows = useResource(() => api.challenges(), [api, changes]);
  const feed = useResource(() => api.challengeFeed(), [api, changes]);
  const [tab, setTab] = useState<Tab>("live");
  const [url, setUrl] = useState("");
  const { busy, message, run, dismiss } = useAction(() => (rows.reload(), feed.reload()));

  const add = (link: string, name = "the event") =>
    run(async () => {
      const outcome = await api.addChallenge(link);
      return { text: `${outcome.title}: ${OUTCOME_TEXT[outcome.outcome]}`, href: `#/challenges/${outcome.challenge_id}` };
    }, `Adding ${name}: reading its page, this can take a minute…`);

  const all = rows.data ?? [];
  const tabs: { value: Tab; label: string }[] = [
    { value: "live", label: "In the bot now" },
    { value: "review", label: "Needs review" },
    { value: "draft", label: "Draft" },
    { value: "paused", label: "Paused" },
    { value: "archived", label: "Archived" },
  ];
  const shown = all.filter((row) => inTab(row, tab));
  const untracked = (feed.data ?? []).filter((event) => event.challenge_id === null);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Events</p>
          <h1>Challenges the assistant knows</h1>
          <p className="page-lead">
            Live and upcoming events on hackerearth.com are added once a day and go into the bot unless a check needs your
            decision. A link you add here waits for your approval. Pages are re-checked every 6 hours, and hourly within 48
            hours of a date.
          </p>
        </div>
      </header>
      <Note message={message} onDismiss={dismiss} />

      <Panel title="Add a challenge" description="A link to one event, on hackerearth.com or any other public https website. A link to an event already tracked is merged into it.">
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            void add(url.trim()).then((ok) => ok && setUrl(""));
          }}
        >
          <div className="field field-grow">
            <label htmlFor="challenge-url">Challenge link</label>
            <input
              id="challenge-url"
              type="url"
              required
              placeholder="https://www.hackerearth.com/lp/challenges/contextcon"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
            />
          </div>
          <button type="submit" className="btn-primary" disabled={busy || !url.trim()}>
            {busy ? "Reading the page" : "Add"}
          </button>
        </form>
      </Panel>

      <Panel
        title="Tracked challenges"
        actions={
          <Segmented
            label="Show"
            value={tab}
            onChange={setTab}
            options={tabs.map((t) => ({ ...t, count: all.filter((row) => inTab(row, t.value)).length }))}
          />
        }
      >
        {rows.error != null && <ErrorNote error={rows.error} onRetry={rows.reload} />}
        {rows.loading && !rows.data && <Loading />}
        {rows.data && shown.length === 0 && <p className="empty-note">Nothing here.</p>}
        {shown.length > 0 && (
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">Event</th>
                  <th scope="col">Bot</th>
                  <th scope="col">Status now</th>
                  <th scope="col">Next date</th>
                  <th scope="col">Last checked</th>
                  <th scope="col">
                    <span className="visually-hidden">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((row) => (
                  <tr key={row.id}>
                    <th scope="row">
                      <a href={`#/challenges/${row.id}`}>{row.title}</a>
                      <span className="cell-sub">
                        {row.organiser ?? "Organiser not named"} · {row.link_count} link{row.link_count === 1 ? "" : "s"}
                      </span>
                    </th>
                    <td>
                      <Tag tone={STATE_TONE[row.state]}>{STATE_LABEL[row.state]}</Tag>{" "}
                      {row.pending_review && (
                        <Tag tone="warning">Review{row.pending_topics.length ? `: ${row.pending_topics.join(", ")}` : ""}</Tag>
                      )}
                    </td>
                    <td>
                      {row.status}
                      {row.current_phase && <span className="cell-sub">{row.current_phase}</span>}
                    </td>
                    <td>
                      {row.next_phase ? (
                        <>
                          {row.next_phase.name}
                          <span className="cell-sub">{row.next_phase.when}</span>
                        </>
                      ) : (
                        "None ahead"
                      )}
                    </td>
                    <td>
                      {row.last_checked_at ? fmtAgo(row.last_checked_at) : "Never"}
                      <span className="cell-sub">
                        {row.refreshing ? "refreshing now" : row.last_check_result}
                        {row.last_error && ` · ${row.last_error}`}
                      </span>
                    </td>
                    <td className="cell-action">
                      <button
                        type="button"
                        className="btn-link"
                        disabled={busy || row.refreshing}
                        onClick={() => void run(async () => refreshText(await api.refreshChallenge(row.id)))}
                      >
                        Re-scrape
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      <Panel
        title="On hackerearth.com but not in the bot"
        description="Live and upcoming events from hackerearth.com's own list that are not tracked yet."
      >
        {feed.error != null && <ErrorNote error={feed.error} onRetry={feed.reload} />}
        {feed.loading && !feed.data && <Loading />}
        {feed.data && untracked.length === 0 && <p className="empty-note">Every listed event is tracked.</p>}
        {untracked.length > 0 && (
          <ul className="notice-list">
            {untracked.map((event) => (
              <li key={event.url} className="notice">
                <p className="notice-body">
                  <a href={event.final_url} target="_blank" rel="noreferrer">
                    {event.title}
                  </a>{" "}
                  <Tag>{event.status.toLowerCase()}</Tag>
                </p>
                <div className="notice-meta">
                  {event.starts_at && <span>Starts {fmtDateTime(event.starts_at)}</span>}
                  {event.ends_at && <span>Ends {fmtDateTime(event.ends_at)}</span>}
                  <button type="button" className="btn-link" disabled={busy} onClick={() => void add(event.url, event.title)}>
                    Add
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}

function Timeline({ version }: { version: ChallengeVersion }) {
  if (version.phases.length === 0) return <p className="empty-note">No timeline found on the page.</p>;
  return (
    <div className="table-scroll">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Phase</th>
            <th scope="col">When (as the bot says it)</th>
            <th scope="col">Page text</th>
          </tr>
        </thead>
        <tbody>
          {version.phases.map((phase) => (
            <tr key={phase.name + phase.source_text}>
              <th scope="row">
                {phase.name}
                {phase.description && <span className="cell-sub">{phase.description}</span>}
              </th>
              <td>
                {phase.when} <Tag>{phase.precision}</Tag>
              </td>
              <td className="mono">{phase.source_text}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function VersionBody({ version }: { version: ChallengeVersion }) {
  const { issues, dropped } = version.validation;
  return (
    <>
      {issues.map((issue) => (
        <p key={issue.code + issue.message} className="callout">
          {issue.blocking ? "Needs a decision: " : "Note: "}
          {issue.message}
        </p>
      ))}
      <p>{version.details.summary}</p>
      <h3>Timeline</h3>
      <Timeline version={version} />
      <h3>Facts</h3>
      <ul>
        {version.details.facts.map((fact) => (
          <li key={fact.topic + fact.quote}>
            <strong>{fact.topic}</strong>: {fact.text} <span className="cell-sub mono">"{fact.quote}"</span>
          </li>
        ))}
      </ul>
      {version.details.faqs.length > 0 && (
        <>
          <h3>FAQ</h3>
          <ul>
            {version.details.faqs.map((faq) => (
              <li key={faq.question}>
                <strong>{faq.question}</strong> {faq.answer}
              </li>
            ))}
          </ul>
        </>
      )}
      {dropped.length > 0 && <p className="cell-sub">Left out because the page doesn't say it word for word: {dropped.join("; ")}</p>}
    </>
  );
}

export function ChallengeView({ api, id }: { api: AdminApi; id: number }) {
  const changes = useLiveKey();
  const detail = useResource(() => api.challenge(id), [api, id, changes]);
  const { busy, message, run, dismiss } = useAction(detail.reload);
  const [note, setNote] = useState("");
  const [confirm, setConfirm] = useState<"approve" | "reject" | "archive" | null>(null);

  if (detail.error != null) return <ErrorNote error={detail.error} onRetry={detail.reload} />;
  if (!detail.data) return <Loading />;
  const challenge: ChallengeDetail = detail.data;
  const { pending, published } = challenge;

  const decide = (decision: "approve" | "reject") =>
    run(async () => {
      await api.reviewChallenge(challenge.id, pending!.id, decision, note);
      setNote("");
      return decision === "approve" ? "Approved: the bot answers from this version now." : "Rejected: the bot keeps the version it had.";
    }).then(() => setConfirm(null));
  const setState = (state: Exclude<ChallengeState, "draft">) =>
    run(async () => {
      await api.setChallengeState(challenge.id, state);
      return `Now ${STATE_LABEL[state].toLowerCase()}.`;
    }).then(() => setConfirm(null));

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">
            <a href="#/challenges">Challenges</a>
          </p>
          <h1>{challenge.title}</h1>
          <p className="page-lead">
            <Tag tone={STATE_TONE[challenge.state]}>{STATE_LABEL[challenge.state]}</Tag>{" "}
            <a href={challenge.url} target="_blank" rel="noreferrer">
              {challenge.url}
            </a>
            <span className="cell-sub">
              Added by {challenge.created_by} {fmtAgo(challenge.created_at)} · last checked{" "}
              {challenge.last_checked_at ? fmtAgo(challenge.last_checked_at) : "never"} ({challenge.last_check_result})
              {challenge.last_error && ` · ${challenge.last_error}`}
            </span>
          </p>
        </div>
        <div className="panel-actions">
          <button
            type="button"
            className="btn-link"
            disabled={busy}
            onClick={() => void run(async () => refreshText(await api.refreshChallenge(challenge.id)))}
          >
            {busy ? "Working" : "Re-scrape now"}
          </button>
          {challenge.state === "live" && (
            <button type="button" className="btn-link" disabled={busy} onClick={() => void setState("paused")}>
              Pause
            </button>
          )}
          {(challenge.state === "paused" || challenge.state === "archived") && published && (
            <button type="button" className="btn-link" disabled={busy} onClick={() => void setState("live")}>
              Put back in the bot
            </button>
          )}
          {challenge.state !== "archived" && (
            <button type="button" className="btn-link" disabled={busy} onClick={() => setConfirm("archive")}>
              Archive
            </button>
          )}
        </div>
      </header>
      <Note message={message} onDismiss={dismiss} />

      {pending && (
        <Panel
          title={published ? "Change waiting for review" : "First version waiting for review"}
          description={`Fetched ${fmtDateTime(pending.fetched_at)}${
            pending.changed_topics.length ? ` · changed: ${pending.changed_topics.join(", ")}` : ""
          }. Until you decide, the bot ${published ? "keeps the approved version and withholds what changed" : "does not use this event"}.`}
          actions={
            <>
              <button type="button" className="btn-primary" disabled={busy} onClick={() => setConfirm("approve")}>
                Approve
              </button>
              <button type="button" className="btn-link" disabled={busy} onClick={() => setConfirm("reject")}>
                Reject
              </button>
            </>
          }
        >
          <VersionBody version={pending} />
        </Panel>
      )}

      {published && (
        <Panel
          title="What the bot answers from"
          description={`Approved by ${published.reviewed_by}${published.reviewed_at ? ` on ${fmtDateTime(published.reviewed_at)}` : ""}.`}
        >
          <VersionBody version={published} />
        </Panel>
      )}

      {challenge.bot_preview && (
        <Panel
          title="Bot preview"
          description={
            challenge.bot_preview_is_draft
              ? "What the bot would be given once approved, right now, for a user whose time zone is unknown."
              : "Exactly what the bot is given right now, for a user whose time zone is unknown."
          }
        >
          <pre className="notice-body mono">{challenge.bot_preview}</pre>
        </Panel>
      )}

      <Panel title="Links" description="Every link that leads to this event. Adding any of them again changes nothing.">
        <ul>
          {challenge.links.map((link) => (
            <li key={link} className="mono">
              {link}
            </li>
          ))}
        </ul>
      </Panel>

      <Panel title="Version history">
        <div className="table-scroll">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Fetched</th>
                <th scope="col">Content</th>
                <th scope="col">Review</th>
                <th scope="col">Changed</th>
              </tr>
            </thead>
            <tbody>
              {challenge.versions.map((version) => (
                <tr key={version.id}>
                  <th scope="row">
                    {fmtDateTime(version.fetched_at)} {version.is_published && <Tag tone="success">In use</Tag>}
                  </th>
                  <td className="mono">{version.content_hash}</td>
                  <td>
                    {version.review_state.replace("_", " ")}
                    {version.reviewed_by && <span className="cell-sub">{version.reviewed_by}</span>}
                  </td>
                  <td>{version.changed_topics.join(", ") || "None"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>

      <ConfirmDialog
        open={confirm === "approve" || confirm === "reject"}
        title={confirm === "approve" ? "Approve this version?" : "Reject this version?"}
        confirmLabel={confirm === "approve" ? "Approve" : "Reject"}
        danger={confirm === "reject"}
        busy={busy}
        onConfirm={() => void decide(confirm === "approve" ? "approve" : "reject")}
        onCancel={() => setConfirm(null)}
      >
        <p>
          {confirm === "approve"
            ? "The bot answers from it straight away. Check the timeline against the page first."
            : "The bot keeps answering from the version it has."}
        </p>
        <div className="field">
          <label htmlFor="review-note">Note (optional)</label>
          <input id="review-note" value={note} onChange={(e) => setNote(e.target.value)} />
        </div>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm === "archive"}
        title="Archive this challenge?"
        confirmLabel="Archive"
        danger
        busy={busy}
        onConfirm={() => void setState("archived")}
        onCancel={() => setConfirm(null)}
      >
        <p>The bot stops answering about it. You can put it back later.</p>
      </ConfirmDialog>
    </div>
  );
}
