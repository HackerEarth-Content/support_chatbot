import { useEffect, useRef, useState } from "react";
import type { AdminApi, AuditEntry } from "../api";
import { ErrorNote, Loading, Panel } from "../components/ui";
import { useLiveKey } from "../live";
import { ACTION_LABELS, VERDICT_LABELS, fmtDateTime } from "../format";

function describe(entry: AuditEntry): string {
  const d = entry.details as Record<string, unknown>;
  if (entry.action === "mode_set") return `${entry.target}${d.reason ? `: ${d.reason}` : ""}`;
  if (entry.action === "article_blocked") return `${entry.target}: ${d.reason ?? ""}`;
  if (entry.action === "turn_reviewed") return VERDICT_LABELS[d.verdict as keyof typeof VERDICT_LABELS] ?? String(d.verdict ?? "");
  if (entry.action === "turn_reopened") return "Back in the queue";
  if (entry.action === "setting_changed") return `${entry.target}: ${String(d.from)} to ${String(d.to)}`;
  if (entry.action === "user_erased") {
    const total = Object.values(d).reduce<number>((a, b) => a + (typeof b === "number" ? b : 0), 0);
    return `${total} records`;
  }
  return entry.target ?? "";
}

export function Audit({ api }: { api: AdminApi }) {
  const [items, setItems] = useState<AuditEntry[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  // `background`: a live refresh. New entries go on top; older pages already open stay put.
  const load = async (before: number | null, background = false) => {
    if (!background) {
      setLoading(true);
      setError(null);
    }
    try {
      const page = await api.audit(before);
      const oldest = page.items.at(-1)?.id ?? 0;
      setItems((all) =>
        before ? [...all, ...page.items] : background ? [...page.items, ...all.filter((e) => e.id < oldest)] : page.items,
      );
      if (!background || items.length <= page.items.length) setNext(page.next_before_id);
    } catch (e) {
      if (!background) setError(e);
    } finally {
      setLoading(false);
    }
  };

  const changes = useLiveKey(); // a new entry: show it at the top
  const first = useRef(true);
  useEffect(() => {
    void load(null, !first.current);
    first.current = false;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, changes]);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Audit log</p>
          <h1>Every change, and who made it</h1>
        </div>
      </header>
      <Panel title="Changes" description="Newest first. Erasures record counts, never whose data it was.">
        {error != null && <ErrorNote error={error} onRetry={() => void load(null)} />}
        {items.length === 0 && !loading && error == null && <p className="empty-note">No changes recorded yet.</p>}
        {items.length > 0 && (
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">Who</th>
                  <th scope="col">What</th>
                  <th scope="col">Details</th>
                </tr>
              </thead>
              <tbody>
                {items.map((e) => (
                  <tr key={e.id}>
                    <td className="nowrap">{fmtDateTime(e.created_at)}</td>
                    <td>{e.actor_email}</td>
                    <th scope="row">{ACTION_LABELS[e.action] ?? e.action}</th>
                    <td>{describe(e)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {loading && <Loading />}
        {!loading && next && (
          <button type="button" className="btn-link load-more" onClick={() => void load(next)}>
            Show older changes
          </button>
        )}
      </Panel>
    </div>
  );
}
