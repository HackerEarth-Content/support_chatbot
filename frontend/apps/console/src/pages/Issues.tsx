import { useState } from "react";
import type { AdminApi, Issue } from "../api";
import { ErrorNote, Loading, Tag } from "../components/ui";
import { ISSUE_COPY, fmtAgo, fmtCount, topicLabel } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

export function Issues({ api }: { api: AdminApi }) {
  const refresh = useLiveKey(12); // about a minute, and when anyone closes one
  const issues = useResource(api.issues, [api, refresh]);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Issues</h1>
          <p className="page-lead">
            Every reply is checked automatically. An issue opens, and alerts once, when one conversation is risky or when
            many users hit the same problem.
          </p>
        </div>
        <a className="btn-link" href="#/review/replies">
          All flagged replies
        </a>
      </header>
      {issues.error != null && <ErrorNote error={issues.error} onRetry={issues.reload} />}
      {issues.data == null ? (
        issues.error == null && <Loading />
      ) : issues.data.length === 0 ? (
        <div className="empty-state">
          <h2>Nothing needs you</h2>
          <p>Single weak replies stay in the flagged list. You don't need to work through it.</p>
        </div>
      ) : (
        <ul className="queue">
          {issues.data.map((issue) => (
            <IssueRow key={issue.id} issue={issue} api={api} onClosed={issues.reload} />
          ))}
        </ul>
      )}
    </div>
  );
}

function IssueRow({ issue, api, onClosed }: { issue: Issue; api: AdminApi; onClosed: () => void }) {
  const [busy, setBusy] = useState(false);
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

  return (
    <li className="issue">
      <div className="queue-main">
        <div className="queue-tags">
          <Tag tone={risky ? "error" : "warning"}>{risky ? "Risky conversation" : "Many users"}</Tag>
          {issue.topic && <Tag>{topicLabel(issue.topic)}</Tag>}
        </div>
        <h2 className="issue-title">{copy.title}</h2>
        <p className="issue-advice">{copy.advice}</p>
        <p className="queue-hint">
          {!risky && `${fmtCount(issue.users)} users, ${fmtCount(issue.replies)} replies within 24 hours. `}
          Opened {fmtAgo(issue.opened_at)}, last seen {fmtAgo(issue.last_seen_at)}.
        </p>
        <div className="issue-links">
          {issue.examples.map((id, i) => (
            <a key={id} href={`#/conversations/${id}`}>
              {risky ? "Open the conversation" : `Example ${i + 1}`}
            </a>
          ))}
          {!risky && issue.reason !== "surge" && (
            <a href={`#/review/replies?${new URLSearchParams({ reason: issue.reason, ...(issue.topic && { topic: issue.topic }) })}`}>
              All these replies
            </a>
          )}
          {!risky && <a href="#/notices">Pin a notice</a>}
        </div>
        {error != null && <ErrorNote error={error} />}
      </div>
      <button type="button" className="btn-link" disabled={busy} onClick={() => void close()}>
        Mark handled<span className="visually-hidden">: {copy.title}</span>
      </button>
    </li>
  );
}
