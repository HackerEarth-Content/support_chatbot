import { useEffect, useRef, useState } from "react";
import type { AdminApi, ArticleSuggestion, Issue, SupportRepeat } from "../api";
import { ErrorNote, Loading, Tag } from "../components/ui";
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

  const urgent = issues.data?.filter((i) => i.conversation_id !== null) ?? [];
  const repeated = issues.data?.filter((i) => i.conversation_id === null) ?? [];
  const rows = (list: Issue[]) =>
    list.map((issue) => <IssueRow key={issue.id} issue={issue} api={api} focused={issue.id === focus} onClosed={issues.reload} />);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Issues</h1>
          <p className="page-lead">
            Every reply is checked automatically. An issue opens, and alerts once, when one conversation is risky or when
            many candidates get no answer to the same thing.
          </p>
        </div>
      </header>
      {error != null && <ErrorNote error={error} onRetry={() => (issues.reload(), support.reload())} />}
      {issues.data == null || support.data == null ? (
        error == null && <Loading />
      ) : issues.data.length === 0 && support.data.length === 0 ? (
        <div className="empty-state">
          <h2>Nothing needs you</h2>
          <p>A single weak reply doesn't open an issue.</p>
        </div>
      ) : (
        <>
          <Group title="Urgent" tone="error" count={urgent.length} empty="No risky conversations.">
            {rows(urgent)}
          </Group>
          <Group title="Unanswered and repeated" tone="warning" count={repeated.length} empty="No repeated gaps.">
            {rows(repeated)}
          </Group>
          <Group
            title="Raised to support repeatedly"
            tone="info"
            count={support.data.length}
            empty="No topic has been raised many times this week."
          >
            {support.data.map((group) => (
              <SupportRow key={group.topic ?? "unknown"} group={group} />
            ))}
          </Group>
        </>
      )}
    </div>
  );
}

function Group({
  title,
  tone,
  count,
  empty,
  children,
}: {
  title: string;
  tone: "error" | "warning" | "info";
  count: number;
  empty: string;
  children: React.ReactNode;
}) {
  return (
    <section className="issue-group" data-tone={tone}>
      <h2>
        {title} <span className="segmented-count">{count}</span>
      </h2>
      {count === 0 ? <p className="empty-note">{empty}</p> : <ul className="queue">{children}</ul>}
    </section>
  );
}

function SupportRow({ group }: { group: SupportRepeat }) {
  return (
    <li className="issue">
      <div className="queue-main">
        <h3 className="issue-title">{group.topic ? topicLabel(group.topic) : "Topic not known"}</h3>
        <p className="queue-hint">
          {fmtCount(group.tickets)} conversations sent to support in 7 days, the last {fmtAgo(group.last_at)}.
        </p>
        <div className="issue-links">
          {group.examples.map((id, i) => (
            <a key={id} className="chip" href={`#/conversations/${id}`}>
              Example {i + 1}
            </a>
          ))}
          <a className="chip" href="#/handoffs">Handoffs</a>
        </div>
      </div>
    </li>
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

  return (
    <li className="issue" ref={row} tabIndex={-1} data-focused={focused}>
      <div className="queue-main">
        {issue.topic && (
          <div className="queue-tags">
            <Tag>{topicLabel(issue.topic)}</Tag>
          </div>
        )}
        <h3 className="issue-title">{copy.title}</h3>
        <p className="issue-advice">{copy.advice}</p>
        <p className="queue-hint">
          {!risky && `${fmtCount(issue.users)} users, ${fmtCount(issue.replies)} replies within 24 hours. `}
          Opened {fmtAgo(issue.opened_at)}, last seen {fmtAgo(issue.last_seen_at)}.
        </p>
        <div className="issue-links">
          {issue.examples.map((id, i) => (
            <a key={id} className="chip" href={`#/conversations/${id}`}>
              {risky ? "Open the conversation" : `Example ${i + 1}`}
            </a>
          ))}
          {!risky && issue.reason !== "surge" && (
            <a className="chip" href={`#/review/replies?${new URLSearchParams({ reason: issue.reason, ...(issue.topic && { topic: issue.topic }) })}`}>
              All these replies
            </a>
          )}
          {!risky && <a className="chip" href="#/notices">Pin a notice</a>}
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
    </li>
  );
}
