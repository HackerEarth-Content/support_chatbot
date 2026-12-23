import { useEffect, useRef, useState } from "react";
import type { AdminApi, ArticleSuggestion, Issue } from "../api";
import { ErrorNote, Loading } from "../components/ui";
import { ISSUE_COPY, fmtAgo, fmtCount, topicLabel } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

// Where an article would help: the bot had nothing good to say.
const ARTICLE_HELPS = new Set(["not_covered", "uncited", "withheld", "surge"]);

export function Issues({ api, focus }: { api: AdminApi; focus?: number }) {
  const refresh = useLiveKey(12); // about a minute, and when anyone closes one
  const issues = useResource(api.issues, [api, refresh]);
  const support = useResource(api.raisedToSupport, [api, refresh]);
  const error = issues.error ?? support.error;

  // Risky single conversations first; the API's order is kept within each half.
  const ordered = [...(issues.data ?? [])].sort((a, b) => Number(a.conversation_id === null) - Number(b.conversation_id === null));

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Issues</h1>
          <p className="page-lead">Risky conversations, and questions many candidates get no answer to. Each alerts once.</p>
        </div>
        <a className="chip" href="#/review/replies">
          All flagged replies
        </a>
      </header>
      {error != null && <ErrorNote error={error} onRetry={() => (issues.reload(), support.reload())} />}
      {issues.data == null || support.data == null ? (
        error == null && <Loading />
      ) : (
        <>
          {ordered.length === 0 ? (
            <div className="empty-state">
              <h2>Nothing needs you</h2>
              <p>A single weak reply doesn't open an issue.</p>
            </div>
          ) : (
            <ul className="queue">
              {ordered.map((issue) => (
                <IssueRow key={issue.id} issue={issue} api={api} focused={issue.id === focus} onClosed={issues.reload} />
              ))}
            </ul>
          )}
          {support.data.length > 0 && (
            <p className="support-line">
              Sent to support repeatedly this week:{" "}
              {support.data.map((g) => `${g.topic ? topicLabel(g.topic) : "Topic not known"} (${fmtCount(g.tickets)})`).join(", ")}.{" "}
              <a href="#/handoffs">See handoffs</a>
            </p>
          )}
        </>
      )}
    </div>
  );
}

function IssueRow({ issue, api, focused, onClosed }: { issue: Issue; api: AdminApi; focused: boolean; onClosed: () => void }) {
  const row = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (!focused) return;
    row.current?.focus({ preventScroll: true });
    row.current?.scrollIntoView({ block: "center" });
  }, [focused]);
  const [busy, setBusy] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [suggestion, setSuggestion] = useState<ArticleSuggestion | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [expanded, setExpanded] = useState(focused);
  useEffect(() => {
    if (focused) setExpanded(true);
  }, [focused]);
  const copy = ISSUE_COPY[issue.reason];
  const risky = issue.conversation_id !== null;

  const close = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.closeIssue(issue.id);
      onClosed();
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };

  const suggest = async () => {
    setDrafting(true);
    setError(null);
    try {
      setSuggestion(await api.suggestArticle(issue.id));
      setCopied(false);
    } catch (e) {
      setError(e);
    } finally {
      setDrafting(false);
    }
  };

  const copyOutline = async (draft: ArticleSuggestion) => {
    await navigator.clipboard.writeText([draft.title, "", ...draft.outline.map((line) => `- ${line}`)].join("\n"));
    setCopied(true);
  };

  // The one thing most likely wanted next.
  const main = risky
    ? { label: "Open chat", href: `#/conversations/${issue.conversation_id}` }
    : issue.reason === "surge"
      ? { label: "Pin a notice", href: "#/notices" }
      : { label: "See replies", href: `#/review/replies?${new URLSearchParams({ reason: issue.reason, ...(issue.topic && { topic: issue.topic }) })}` };

  return (
    <li className="issue" ref={row} tabIndex={-1} data-focused={focused} data-risky={risky}>
      <div className="issue-row">
        <button type="button" className="issue-toggle" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          <span className="issue-title">{copy.title}</span>
          <span className="queue-hint">
            {issue.topic && `${topicLabel(issue.topic)} · `}
            {risky ? fmtAgo(issue.last_seen_at) : `${fmtCount(issue.users)} users`}
          </span>
        </button>
        <a className="chip" href={main.href}>
          {main.label}
          <span className="visually-hidden">: {copy.title}</span>
        </a>
      </div>
      {expanded && (
        <div className="issue-more">
          <p className="issue-advice">{copy.advice}</p>
          <p className="queue-hint">
            {!risky && `${fmtCount(issue.users)} users, ${fmtCount(issue.replies)} replies within 24 hours. `}
            Opened {fmtAgo(issue.opened_at)}, last seen {fmtAgo(issue.last_seen_at)}.
          </p>
          <div className="issue-links">
            {!risky &&
              issue.examples.map((id, i) => (
                <a key={id} className="chip" href={`#/conversations/${id}`}>
                  Example {i + 1}
                </a>
              ))}
            {!risky && issue.reason !== "surge" && (
              <a className="chip" href="#/notices">
                Pin a notice
              </a>
            )}
            {!risky && ARTICLE_HELPS.has(issue.reason) && (
              <button type="button" className="chip" disabled={drafting} onClick={() => void suggest()}>
                Suggest help-centre article
              </button>
            )}
            <button type="button" className="chip chip-done" disabled={busy} onClick={() => void close()}>
              Mark handled<span className="visually-hidden">: {copy.title}</span>
            </button>
          </div>
        {drafting && <Loading label="Drafting an outline" />}
        {suggestion && (
          <div className="suggestion" role="status">
            <p className="label">Draft outline. Check it before using it; nothing is published.</p>
            <h4>{suggestion.title}</h4>
            <ul>
              {suggestion.outline.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
            <button type="button" className="btn-link" onClick={() => void copyOutline(suggestion)}>
              {copied ? "Copied" : "Copy outline"}
            </button>
          </div>
        )}
        {error != null && <ErrorNote error={error} />}
        </div>
      )}
    </li>
  );
}
