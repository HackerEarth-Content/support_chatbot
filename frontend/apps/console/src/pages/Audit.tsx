import { useState } from "react";
import type { ActionCount, AdminApi, AuditEntry } from "../api";
import { ErrorNote, Loading, Panel } from "../components/ui";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";
import { ACTION_LABELS, VERDICT_LABELS, fmtCount, fmtDateTime, fmtDay } from "../format";

function describe(entry: AuditEntry): string {
  const d = entry.details as Record<string, unknown>;
  if (entry.action === "mode_set") return `${entry.target}${d.reason ? `: ${d.reason}` : ""}`;
  if (entry.action === "article_blocked") return `${entry.target}: ${d.reason ?? ""}`;
  if (entry.action === "turn_reviewed") return VERDICT_LABELS[d.verdict as keyof typeof VERDICT_LABELS] ?? String(d.verdict ?? "");
  if (entry.action === "turn_reopened") return "Back in the queue";
  if (entry.action === "setting_changed") return `${entry.target}: ${String(d.from)} to ${String(d.to)}`;
  if (entry.action === "switch_set") return `${entry.target}: ${d.enabled ? "on" : "off"}`;
  if (entry.action === "user_erased") {
    const total = Object.values(d).reduce<number>((a, b) => a + (typeof b === "number" ? b : 0), 0);
    return `${total} records`;
  }
  return entry.target ?? "";
}

export type Level = "month" | "week" | "day";
export type Bucket = { key: string; total: number; actions: [string, number][]; people: [string, number][] };

/** The Monday of an ISO date's week. */
function monday(day: string): string {
  const date = new Date(`${day}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7));
  return date.toISOString().slice(0, 10);
}

/** Which bucket a day falls in. A week that spans two months is counted in each month's part. */
export const bucketOf = (day: string, level: Level) =>
  level === "month" ? day.slice(0, 7) : level === "week" ? monday(day) : day;

/** Counts per bucket, newest first, with the split by action and by person. */
export function rollup(rows: ActionCount[], level: Level): Bucket[] {
  const groups = new Map<string, { total: number; actions: Map<string, number>; people: Map<string, number> }>();
  for (const row of rows) {
    const key = bucketOf(row.day, level);
    const group = groups.get(key) ?? { total: 0, actions: new Map(), people: new Map() };
    groups.set(key, group);
    group.total += row.count;
    group.actions.set(row.action, (group.actions.get(row.action) ?? 0) + row.count);
    group.people.set(row.actor_email, (group.people.get(row.actor_email) ?? 0) + row.count);
  }
  const ranked = (counts: Map<string, number>) => [...counts].sort((a, b) => b[1] - a[1]);
  return [...groups]
    .sort(([a], [b]) => b.localeCompare(a))
    .map(([key, g]) => ({ key, total: g.total, actions: ranked(g.actions), people: ranked(g.people) }));
}

const monthName = (key: string) =>
  new Intl.DateTimeFormat("en", { month: "long", year: "numeric" }).format(new Date(`${key}-01T00:00:00`));
const nameOf: Record<Level, (key: string) => string> = {
  month: monthName,
  week: (key) => `Week of ${fmtDay(key)}`,
  day: fmtDay,
};

export function Audit({ api }: { api: AdminApi }) {
  const changes = useLiveKey(); // a new entry: recount
  const summary = useResource(api.auditSummary, [api, changes]);
  // The keys opened so far: [] shows months, [month] its weeks, [month, week] its days,
  // [month, week, day] that day's entries.
  const [path, setPath] = useState<string[]>([]);
  const levels: Level[] = ["month", "week", "day"];
  const level = levels[path.length];
  const inPath = (row: ActionCount) => path.every((key, i) => bucketOf(row.day, levels[i]!) === key);
  const buckets = level ? rollup((summary.data ?? []).filter(inPath), level) : [];

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Audit log</h1>
          <p className="page-lead">Open a month, then a week, then a day. Days are UTC.</p>
        </div>
      </header>
      <nav className="crumbs" aria-label="Audit log level">
        <button type="button" className="btn-link" disabled={path.length === 0} onClick={() => setPath([])}>
          All months
        </button>
        {path.map((key, i) => (
          <button
            key={key}
            type="button"
            className="btn-link"
            disabled={i === path.length - 1}
            onClick={() => setPath(path.slice(0, i + 1))}
          >
            {nameOf[levels[i]!](key)}
          </button>
        ))}
      </nav>
      {summary.error != null && <ErrorNote error={summary.error} onRetry={summary.reload} />}
      {summary.data == null ? (
        summary.error == null && <Loading />
      ) : level ? (
        buckets.length === 0 ? (
          <p className="empty-note">No changes recorded yet.</p>
        ) : (
          <ul className="buckets">
            {buckets.map((bucket) => (
              <li key={bucket.key}>
                <button type="button" onClick={() => setPath([...path, bucket.key])}>
                  <span className="bucket-head">
                    <span className="bucket-name">{nameOf[level](bucket.key)}</span>
                    <span className="bucket-total">
                      {fmtCount(bucket.total)} {bucket.total === 1 ? "change" : "changes"}
                    </span>
                  </span>
                  <span className="bucket-counts">
                    {bucket.actions.map(([action, n]) => (
                      <span key={action} className="tag tag-neutral">
                        {ACTION_LABELS[action] ?? action}: {n}
                      </span>
                    ))}
                  </span>
                  <span className="bucket-people">{bucket.people.map(([email, n]) => `${email} (${n})`).join(", ")}</span>
                </button>
              </li>
            ))}
          </ul>
        )
      ) : (
        <Day key={path[2]} api={api} day={path[2]!} />
      )}
    </div>
  );
}

function Day({ api, day }: { api: AdminApi; day: string }) {
  const [before, setBefore] = useState<number | null>(null);
  const [older, setOlder] = useState<AuditEntry[]>([]);
  const page = useResource(() => api.audit(before, day), [api, day, before]);
  // While the next page loads, `page.data` is still the previous one, already in `older`.
  const items = [...older, ...(page.loading && older.length ? [] : (page.data?.items ?? []))];
  return (
    <Panel title="Changes" description="Newest first. Erasures record counts, never whose data it was.">
      {page.error != null && <ErrorNote error={page.error} onRetry={page.reload} />}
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
      {page.loading && <Loading />}
      {!page.loading && page.data?.next_before_id && (
        <button
          type="button"
          className="btn-link load-more"
          onClick={() => (setOlder(items), setBefore(page.data!.next_before_id))}
        >
          Show older changes
        </button>
      )}
    </Panel>
  );
}
