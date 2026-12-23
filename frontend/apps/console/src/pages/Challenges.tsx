import { useEffect, useState } from "react";
import { clearFinishedAdds, queueAdd, useAdds } from "../addQueue";
import type { AdminApi, ChallengeDetail, ChallengeRow, ChallengeState, ChallengeVersion, RefreshOutcome } from "../api";
import { ConfirmDialog, ErrorNote, Loading, Panel, Segmented, Tag, errorMessage } from "../components/ui";
import { fmtAgo, fmtDateTime } from "../format";
import { navigate, useResource } from "../hooks";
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
  created: "Added. Review it before the bot uses it.",
  already_tracked: "Already tracked.",
  alias_added: "Same event as one already tracked; link added to it.",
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

const PAGE_SIZE = 20;

export function Challenges({ api }: { api: AdminApi }) {
  const changes = useLiveKey();
  const rows = useResource(() => api.challenges(), [api, changes], "challenges");
  const feed = useResource(() => api.challengeFeed(), [api, changes], "challenge-feed");
  const adds = useAdds();
  const adding = new Set(adds.filter((a) => a.status === "adding").map((a) => a.url));
  const finished = adds.length - adding.size;
  useEffect(() => {
    if (!finished) return;
    rows.reload();
    feed.reload();
  }, [finished, rows.reload, feed.reload]);
  const [tab, setTab] = useState<Tab>("live");
  const [url, setUrl] = useState("");
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const { busy, message, run, dismiss } = useAction(() => (rows.reload(), feed.reload()));

  const all = rows.data ?? [];
  const tabs: { value: Tab; label: string }[] = [
    { value: "live", label: "In the bot now" },
    { value: "review", label: "Needs review" },
    { value: "draft", label: "Draft" },
    { value: "paused", label: "Paused" },
    { value: "archived", label: "Archived" },
  ];
  const needle = search.trim().toLowerCase();
  const matching = all.filter((row) => inTab(row, tab) && `${row.title} ${row.organiser ?? ""}`.toLowerCase().includes(needle));
  const shown = matching.slice(0, limit);
  const untracked = (feed.data ?? []).filter((event) => event.challenge_id === null);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Challenges</h1>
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
            queueAdd(api, url.trim());
            setUrl("");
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
          <button type="submit" className="btn-primary" disabled={!url.trim()}>
            Add
          </button>
        </form>
      </Panel>

      {adds.length > 0 && (
        <Panel
          title={adding.size ? `Adding ${adding.size}` : "Added just now"}
          description="Pages are read a few at a time, about a minute each. You can leave this page."
          actions={
            finished > 0 && (
              <button type="button" className="btn-link" onClick={clearFinishedAdds}>
                Clear finished
              </button>
            )
          }
        >
          <ul className="add-queue" aria-live="polite">
            {adds.map((add) => (
              <li key={add.url} data-status={add.status}>
                <span className="add-name">{add.name}</span>
                {add.status === "adding" && <span>Waiting for the page to be read</span>}
                {add.status === "done" && (
                  <>
                    <span>{OUTCOME_TEXT[add.outcome.outcome]}</span>
                    <a className="chip" href={`#/challenges/${add.outcome.challenge_id}`}>
                      Open
                    </a>
                  </>
                )}
                {add.status === "failed" && (
                  <>
                    <span className="form-error">{add.error}</span>
                    <button type="button" className="chip" onClick={() => queueAdd(api, add.url, add.name)}>
                      Try again
                    </button>
                  </>
                )}
              </li>
            ))}
          </ul>
        </Panel>
      )}

      <Panel
        title="Tracked challenges"
        actions={
          <Segmented
            label="Show"
            value={tab}
            onChange={(value) => (setTab(value), setLimit(PAGE_SIZE))}
            options={tabs.map((t) => {
              const count = all.filter((row) => inTab(row, t.value)).length;
              return { ...t, count, glow: t.value === "review" && count > 0 };
            })}
          />
        }
      >
        {rows.error != null && <ErrorNote error={rows.error} onRetry={rows.reload} />}
        {rows.loading && !rows.data && <Loading />}
        <div className="field">
          <label htmlFor="challenge-search">Find by event or organiser</label>
          <input id="challenge-search" type="search" value={search} onChange={(e) => (setSearch(e.target.value), setLimit(PAGE_SIZE))} />
        </div>
        {rows.data && shown.length === 0 && <p className="empty-note">{needle ? "No event matches." : "Nothing here."}</p>}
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
        {matching.length > shown.length && (
          <button type="button" className="chip load-more" onClick={() => setLimit(limit + PAGE_SIZE)}>
            Show more ({shown.length} of {matching.length})
          </button>
        )}
      </Panel>

      <Panel
        title="On hackerearth.com/compete but not in the bot"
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
                  <button type="button" className="chip" disabled={adding.has(event.url)} onClick={() => queueAdd(api, event.url, event.title)}>
                    {adding.has(event.url) ? "Adding" : "Add"}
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

const UPDATE_POINTS: [string, string][] = [
  ["Deadlines", "Registration, each round's opening and closing time, submission cut-off, with time zone"],
  ["Changes", "Any extension or new schedule, and the new link"],
  ["Results", "Which results are out, when the next are due, whether no email means not shortlisted"],
  ["Test access", "Invite email, link, Smart Browser, and who is invited"],
  ["Eligibility", "Graduation years, experience, who is excluded, individual or team"],
  ["Exceptions", "What support may grant (extension, reset, late form) and what is never granted"],
  ["Where to ask", "Discord, Slack, office hours or the organiser's address"],
  ["Prizes and certificates", "How and when prizes are paid, whether certificates are given"],
  ["Limits", "AI assistant token limit, file format and size, team changes"],
  ["Finale", "Format, location, travel costs, how slots are shared"],
];

export function ChallengeView({ api, id }: { api: AdminApi; id: number }) {
  const changes = useLiveKey();
  const detail = useResource(() => api.challenge(id), [api, id, changes]);
  const { busy, message, run, dismiss } = useAction(detail.reload);
  const [note, setNote] = useState("");
  const [updates, setUpdates] = useState<string | null>(null); // null: not edited
  const [confirm, setConfirm] = useState<"approve" | "reject" | "archive" | null>(null);

  if (!detail.data || detail.error != null)
    return (
      <div className="page">
        <header className="page-head">
          <div>
            <a className="back" href="#/challenges">
              Back to challenges
            </a>
            <h1>Challenge</h1>
          </div>
        </header>
        {detail.error != null ? <ErrorNote error={detail.error} onRetry={detail.reload} /> : <Loading />}
      </div>
    );
  const challenge: ChallengeDetail = detail.data;
  const { pending, published } = challenge;

  const decide = (decision: "approve" | "reject") =>
    run(async () => {
      await api.reviewChallenge(challenge.id, pending!.id, decision, note);
      setNote("");
      return decision === "approve" ? "Approved: the bot answers from this version now." : "Rejected: the bot keeps the version it had.";
    }).then((ok) => {
      setConfirm(null);
      if (ok && decision === "approve") navigate("/challenges");
    });
  const setState = (state: Exclude<ChallengeState, "draft">) =>
    run(async () => {
      await api.setChallengeState(challenge.id, state);
      return `Now ${STATE_LABEL[state].toLowerCase()}.`;
    }).then((ok) => {
      setConfirm(null);
      if (ok && state === "archived") navigate("/challenges");
    });

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <a className="back" href="#/challenges">
            Back to challenges
          </a>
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

      <Panel
        title="Organiser updates"
        description="Facts the page is missing or gets wrong (round dates, stipend, corrected times). The bot reads them with the page and prefers them; write full dates with the time zone."
      >
        <form
          className="stack-form"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              // A heading with nothing after it would read to the bot as a fact.
              await api.setChallengeUpdates(challenge.id, (updates ?? "").replace(/^[^:\n]+: *$\n?/gm, "").trim());
              setUpdates(null);
              return "Updates saved: the bot uses them from the next message.";
            });
          }}
        >
          <fieldset className="checklist">
            <legend>Worth adding for every event. Choose one to start its line.</legend>
            {UPDATE_POINTS.map(([label, hint]) => {
              const added = new RegExp(`^${label}: *\\S`, "m").test(updates ?? challenge.organiser_updates ?? "");
              return (
                <button
                  key={label}
                  type="button"
                  className="chip"
                  title={hint}
                  data-added={added}
                  onClick={() => {
                    const text = updates ?? challenge.organiser_updates ?? "";
                    if (!text.includes(`${label}:`)) setUpdates(`${text.trimEnd()}${text.trim() ? "\n" : ""}${label}: `);
                    document.getElementById("organiser-updates")?.focus();
                  }}
                >
                  {added ? "✓ " : "+ "}
                  {label}
                </button>
              );
            })}
          </fieldset>
          <div className="field">
            <label htmlFor="organiser-updates">Updates</label>
            <textarea
              id="organiser-updates"
              rows={10}
              maxLength={2000}
              value={updates ?? challenge.organiser_updates ?? ""}
              onChange={(e) => setUpdates(e.target.value)}
            />
          </div>
          <div>
            <button type="submit" className="btn-primary" disabled={busy || updates === null}>
              Save updates
            </button>
          </div>
        </form>
      </Panel>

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
