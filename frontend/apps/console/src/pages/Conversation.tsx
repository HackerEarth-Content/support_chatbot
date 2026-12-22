import { useEffect, useRef, useState } from "react";
import type { AdminApi, ConversationDetail, Verdict } from "../api";
import { ErrorNote, Loading, Panel, Tag, errorMessage } from "../components/ui";
import { OUTCOME_LABELS, VERDICT_LABELS, fmtDateTime, fmtSeconds, personaLabel, topicLabel } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

type Turn = ConversationDetail["turns"][number];

export function Conversation({ api, id, focusTurn }: { api: AdminApi; id: string; focusTurn: string | null }) {
  const changes = useLiveKey(12); // new messages and feedback (about a minute), and verdicts
  const detail = useResource(() => api.conversation(id), [api, id, changes]);

  // Scroll to the linked reply once, not again on every background refresh.
  const scrolledTo = useRef<string | null>(null);
  useEffect(() => {
    const target = `${id}:${focusTurn}`;
    if (!detail.data || !focusTurn || scrolledTo.current === target) return;
    scrolledTo.current = target;
    document.getElementById(`turn-${focusTurn}`)?.scrollIntoView({ block: "center" });
  }, [detail.data, id, focusTurn]);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <a className="back" href="#/review">
            Back to issues
          </a>
          <h1>Conversation</h1>
          {detail.data && (
            <p className="page-lead">
              {personaLabel(detail.data.persona)}
              {detail.data.tenant_id ? ` at ${detail.data.tenant_id}` : ""}, started {fmtDateTime(detail.data.started_at)}
              {detail.data.handoff_ticket_id ? `. Handed to support as ticket ${detail.data.handoff_ticket_id}.` : "."}
            </p>
          )}
        </div>
      </header>
      {detail.error != null && <ErrorNote error={detail.error} onRetry={detail.reload} />}
      {detail.loading && !detail.data && <Loading />}
      {detail.data && (
        <div className="conversation">
          <Panel title="Transcript" description="Names and contact details are removed before storage">
            {detail.data.messages.length === 0 ? (
              <p className="empty-note">
                {detail.data.persona === "community"
                  ? "Candidates' messages are never stored. The replies' details are on the right."
                  : "No messages stored for this conversation."}
              </p>
            ) : (
              <ol className="transcript">
                {detail.data.messages.map((m) => (
                  <li key={m.id} className={`transcript-${m.role}`}>
                    <span className="label">{m.role === "user" ? "User" : "Assistant"}</span>
                    <p>{m.text}</p>
                    {m.cited_article_ids.length > 0 && (
                      <p className="transcript-cites">
                        Cited:{" "}
                        {m.cited_article_ids.map((a) => (
                          <a key={a} className="mono" href={`#/knowledge?block=${a}`} title="Open in the blocklist">
                            {a}
                          </a>
                        ))}
                      </p>
                    )}
                  </li>
                ))}
              </ol>
            )}
            {detail.data.handoff_summary && (
              <div className="handoff-note">
                <span className="label">Note sent to support</span>
                <p>{detail.data.handoff_summary}</p>
              </div>
            )}
          </Panel>
          <div className="turns">
            <h2 className="turns-title">Replies</h2>
            {detail.data.turns.map((turn, index) => (
              <TurnCard
                key={turn.id}
                api={api}
                turn={turn}
                index={index + 1}
                focused={turn.id === focusTurn}
                feedback={detail.data!.feedback.find((f) => f.turn_id === turn.id && f.kind === "answer")}
                onSaved={detail.reload}
              />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function TurnCard({
  api,
  turn,
  index,
  focused,
  feedback,
  onSaved,
}: {
  api: AdminApi;
  turn: Turn;
  index: number;
  focused: boolean;
  feedback: ConversationDetail["feedback"][number] | undefined;
  onSaved: () => void;
}) {
  const [verdict, setVerdict] = useState<Verdict | "">(turn.review?.verdict ?? "");
  const [note, setNote] = useState(turn.review?.note ?? "");
  const [status, setStatus] = useState<{ busy: boolean; message: string | null; error: boolean }>({
    busy: false,
    message: null,
    error: false,
  });

  const save = async () => {
    if (!verdict) return;
    setStatus({ busy: true, message: null, error: false });
    try {
      await api.review(turn.id, verdict, note.trim());
      setStatus({ busy: false, message: "Verdict saved.", error: false });
      onSaved();
    } catch (e) {
      setStatus({ busy: false, message: errorMessage(e), error: true });
    }
  };
  const reopen = async () => {
    setStatus({ busy: true, message: null, error: false });
    try {
      await api.reopen(turn.id);
      setVerdict("");
      setNote("");
      setStatus({ busy: false, message: "Back in the queue.", error: false });
      onSaved();
    } catch (e) {
      setStatus({ busy: false, message: errorMessage(e), error: true });
    }
  };

  return (
    <article id={`turn-${turn.id}`} className="turn-card" data-focused={focused} aria-labelledby={`turn-title-${turn.id}`}>
      <header>
        <h3 id={`turn-title-${turn.id}`}>
          Reply {index}: {topicLabel(turn.topic)}
        </h3>
        <time className="turn-time" dateTime={turn.created_at}>
          {fmtDateTime(turn.created_at)}
        </time>
      </header>
      <div className="turn-tags">
        {turn.outcome && (
          <Tag tone={turn.outcome === "answered_cited" ? "success" : turn.outcome === "error" ? "error" : "warning"}>
            {OUTCOME_LABELS[turn.outcome] ?? turn.outcome}
          </Tag>
        )}
        {turn.flags.map((f) => (
          <Tag key={f}>{f.replaceAll("_", " ")}</Tag>
        ))}
        {feedback && <Tag tone={feedback.rating > 0 ? "success" : "error"}>{feedback.rating > 0 ? "Solved" : "Not solved"}</Tag>}
      </div>
      <dl className="turn-facts">
        <div>
          <dt>First words</dt>
          <dd>{fmtSeconds(turn.first_text_ms)} s</dd>
        </div>
        <div>
          <dt>Total</dt>
          <dd>{fmtSeconds(turn.total_ms)} s</dd>
        </div>
        <div>
          <dt>Cost</dt>
          <dd>{turn.cost_usd == null ? "–" : `$${turn.cost_usd.toFixed(4)}`}</dd>
        </div>
      </dl>
      {feedback?.comment && <p className="turn-comment">"{feedback.comment}"</p>}
      <form
        className="verdict"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <fieldset>
          <legend className="label">Verdict</legend>
          <div className="verdict-options">
            {(Object.keys(VERDICT_LABELS) as Verdict[]).map((v) => (
              <label key={v} className="radio-chip">
                <input type="radio" name={`verdict-${turn.id}`} value={v} checked={verdict === v} onChange={() => setVerdict(v)} />
                <span>{VERDICT_LABELS[v]}</span>
              </label>
            ))}
          </div>
        </fieldset>
        <label className="visually-hidden" htmlFor={`note-${turn.id}`}>
          Note
        </label>
        <textarea
          id={`note-${turn.id}`}
          rows={2}
          maxLength={1000}
          placeholder="Note for the team (optional): what was wrong, which article to fix"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <div className="verdict-actions">
          <button type="submit" className="btn-primary" disabled={!verdict || status.busy}>
            Save verdict
          </button>
          {turn.review && (
            <button type="button" className="btn-link" onClick={() => void reopen()} disabled={status.busy}>
              Reopen
            </button>
          )}
          {turn.review && (
            <span className="verdict-by">
              By {turn.review.reviewer_email}, {fmtDateTime(turn.review.reviewed_at)}
            </span>
          )}
        </div>
        {status.message && (
          <p className={status.error ? "form-error" : "form-ok"} role={status.error ? "alert" : "status"}>
            {status.message}
          </p>
        )}
      </form>
    </article>
  );
}
