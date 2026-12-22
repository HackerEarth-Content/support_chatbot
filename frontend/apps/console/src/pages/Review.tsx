import { useEffect, useRef, useState } from "react";
import type { AdminApi, Queue, QueueItem, Reason } from "../api";
import { ErrorNote, Loading, Segmented, Tag } from "../components/ui";
import { useLiveKey } from "../live";
import { REASON_LABELS, VERDICT_LABELS, fmtAgo, personaLabel, topicLabel } from "../format";

const STATES = [
  { value: "open", label: "No verdict" },
  { value: "reviewed", label: "Reviewed" },
  { value: "all", label: "All" },
] as const;
const REASONS = Object.keys(REASON_LABELS) as Reason[];

export function Review({ api, initialReason, topic }: { api: AdminApi; initialReason: string | null; topic: string | null }) {
  const [state, setState] = useState<"open" | "reviewed" | "all">("open");
  const [reason, setReason] = useState<Reason | "">(REASONS.find((r) => r === initialReason) ?? "");
  const [persona, setPersona] = useState("");
  const [pages, setPages] = useState<Queue[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [version, setVersion] = useState(0);
  const changes = useLiveKey(12); // new flagged replies (about a minute) and verdicts recorded anywhere

  // A filter change shows the loading state; a background refresh swaps the list in place, and
  // waits while older pages are open so the list never shrinks under the reader.
  const filters = `${state}|${reason}|${persona}|${version}`;
  const shown = useRef({ filters: "", pages: 0 });
  useEffect(() => {
    const background = shown.current.filters === filters;
    if (background && shown.current.pages > 1) return;
    let live = true;
    if (!background) {
      setLoading(true);
      setError(null);
    }
    api.queue({ state, reason: reason || undefined, topic: topic ?? undefined, persona: persona || undefined, days: 30 }).then(
      (page) => {
        if (!live) return;
        shown.current = { filters, pages: 1 };
        setPages([page]);
        setLoading(false);
      },
      (e) => live && !background && (setError(e), setLoading(false)),
    );
    return () => {
      live = false;
    };
  }, [api, state, reason, topic, persona, version, changes, filters]);

  const more = async () => {
    const cursor = pages.at(-1)?.next_cursor;
    if (!cursor) return;
    setLoading(true);
    try {
      const page = await api.queue({ state, reason: reason || undefined, topic: topic ?? undefined, persona: persona || undefined, days: 30, cursor });
      setPages((all) => [...all, page]);
      shown.current.pages += 1;
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  };

  const items = pages.flatMap((p) => p.items);
  const counts = pages[0]?.open_counts;

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <a className="back" href="#/review">
            Back to issues
          </a>
          <h1>{topic ? `Flagged replies: ${topicLabel(topic)}` : "Flagged replies"}</h1>
          <p className="page-lead">
            Every weak reply from the last 30 days, for looking things up. You don't need to clear this list: anything risky
            or widespread opens an issue. A verdict is optional, and tells the docs team what to fix.
          </p>
        </div>
      </header>

      <div className="filters">
        <Segmented label="Show" options={STATES.map((s) => ({ ...s }))} value={state} onChange={setState} />
        <label className="select">
          <span className="visually-hidden">Audience</span>
          <select value={persona} onChange={(e) => setPersona(e.target.value)}>
            <option value="">All audiences</option>
            <option value="recruiter">Recruiters</option>
            <option value="admin">Customer admins</option>
            <option value="community">Candidates</option>
          </select>
        </label>
        {topic && (
          <a className="btn-link" href="#/review/replies">
            Show every topic
          </a>
        )}
      </div>
      <div className="chips" role="group" aria-label="Reason">
        <button type="button" className="chip" aria-pressed={reason === ""} onClick={() => setReason("")}>
          Every reason
        </button>
        {REASONS.map((r) => (
          <button key={r} type="button" className="chip" aria-pressed={reason === r} onClick={() => setReason(r)}>
            {REASON_LABELS[r]}
            {counts && <span className="chip-count">{counts[r] ?? 0}</span>}
          </button>
        ))}
      </div>
      {counts && <p className="hint">Counts show replies without a verdict, across all topics.</p>}

      {error != null && <ErrorNote error={error} onRetry={() => setVersion((v) => v + 1)} />}
      {items.length === 0 && !loading && error == null ? (
        <div className="empty-state">
          <h2>{state === "open" ? "No flagged replies" : "No replies match"}</h2>
          <p>
            {state === "open"
              ? "Nothing without a verdict in the last 30 days."
              : "Try another reason or audience."}
          </p>
        </div>
      ) : (
        <ul className="queue">
          {items.map((item) => (
            <QueueRow key={item.turn_id} item={item} />
          ))}
        </ul>
      )}
      {loading && <Loading />}
      {!loading && pages.at(-1)?.next_cursor && (
        <button type="button" className="btn-link load-more" onClick={() => void more()}>
          Show older replies
        </button>
      )}
    </div>
  );
}

function QueueRow({ item }: { item: QueueItem }) {
  return (
    <li>
      <a className="queue-row" href={`#/conversations/${item.conversation_id}?turn=${item.turn_id}`}>
        <div className="queue-main">
          <div className="queue-tags">
            {item.reasons.map((r) => (
              <Tag key={r} tone={r === "thumbs_down" || r === "failed" || r === "ungrounded" ? "error" : "warning"}>
                {REASON_LABELS[r]}
              </Tag>
            ))}
            {item.review && <Tag tone="success">{VERDICT_LABELS[item.review.verdict]}</Tag>}
          </div>
          <p className="queue-title">
            {topicLabel(item.topic)}
            <span className="queue-meta">
              {personaLabel(item.persona)}
              {item.tenant_id ? `, ${item.tenant_id}` : ""}
            </span>
          </p>
          {item.comment && <p className="queue-comment">"{item.comment}"</p>}
          {!item.has_transcript && <p className="queue-hint">Candidate: details only, no transcript stored</p>}
        </div>
        <time className="queue-time" dateTime={item.created_at}>
          {fmtAgo(item.created_at)}
        </time>
      </a>
    </li>
  );
}
