import { useState } from "react";
import type {
  AdminApi,
  Ending,
  Insights,
  ModeState,
  Overview as OverviewData,
} from "../api";
import { Asking } from "../components/Asking";
import { LineChart } from "../components/LineChart";
import { Sparkline } from "../components/Sparkline";
import { changeOf, type Change } from "../components/StatFrame";
import { ErrorNote, Loading, Panel, Segmented } from "../components/ui";
import {
  ACTION_LABELS,
  ISSUE_COPY,
  fmtAgo,
  fmtCount,
  fmtDay,
  fmtPct,
  fmtSeconds,
  fmtUsd,
  topicLabel,
} from "../format";
import { useResource } from "../hooks";
import { useLive, useLiveKey } from "../live";
import type { OpsStatus } from "../status";

const PERIODS = [
  { value: 7, label: "7 days" },
  { value: 30, label: "30 days" },
  { value: 90, label: "90 days" },
];

type Row = Record<string, string | number | null>;

export function Overview({
  api,
  days,
  onDays,
  status,
}: {
  api: AdminApi;
  days: number;
  onDays: (d: number) => void;
  status: OpsStatus | null;
}) {
  const refresh = useLiveKey(12); // about a minute, and after any change
  const data = useResource(
    () => Promise.all([api.overview(days), api.insights(days)]),
    [api, days, refresh],
  );

  return (
    <div className="page">
      <header className="page-head">
        <h1>Overview</h1>
        <Segmented
          label="Period"
          options={PERIODS}
          value={days}
          onChange={onDays}
        />
      </header>
      {data.error != null && (
        <ErrorNote error={data.error} onRetry={data.reload} />
      )}
      {data.data == null ? (
        data.error == null && <Loading />
      ) : (
        // While a new period loads, the previous one stays on screen, dimmed, so nothing jumps.
        <div className="overview-body" aria-busy={data.data[0].days !== days}>
          <OverviewBody
            api={api}
            overview={data.data[0]}
            insights={data.data[1]}
            days={data.data[0].days}
            status={status}
          />
        </div>
      )}
    </div>
  );
}

function OverviewBody({
  api,
  overview,
  insights,
  days,
  status,
}: {
  api: AdminApi;
  overview: OverviewData;
  insights: Insights;
  days: number;
  status: OpsStatus | null;
}) {
  // The status strip follows the live stream; the period numbers refresh about once a minute.
  const { pulse } = useLive();
  const now = pulse?.now ?? overview.now;
  const mode = pulse?.mode ?? overview.mode;
  const { current, previous } = overview;
  const daily = fillDays(insights.daily_health, days);
  const series = (key: string) =>
    daily.rows.map((r) => (r == null ? null : num(r, key)));
  const counts = (key: string) =>
    daily.rows.map((r) => (r == null ? 0 : (num(r, key) ?? 0)));

  return (
    <>
      <div className="overview-top">
        <div className="overview-column">
          <StatusHero mode={mode} now={now} status={status} />
          <section className="kpis" aria-label={`Last ${days} days`}>
            <Kpi
              label="Conversations"
              value={fmtCount(current.conversations)}
              change={changeOf(current.conversations, previous.conversations, {
                unit: "pct",
                higherIsBetter: true,
                days,
              })}
              note={`${plural(current.turns, "reply", "replies")}, ${fmtCount(current.candidate_turns)} to candidates`}
              trend={counts("turns")}
            />
            <Kpi
              label="Answered with a source"
              value={fmtPct(current.answered_pct)}
              unit="%"
              change={changeOf(current.answered_pct, previous.answered_pct, {
                unit: "pts",
                higherIsBetter: true,
                days,
              })}
              note={
                current.not_covered_pct
                  ? `${fmtPct(current.not_covered_pct)}% weren't covered`
                  : "Every question had an article or a notice"
              }
            />
            <Kpi
              label="Said it solved their issue"
              value={fmtPct(current.resolved_pct)}
              unit="%"
              change={changeOf(current.resolved_pct, previous.resolved_pct, {
                unit: "pts",
                higherIsBetter: true,
                days,
              })}
              note={
                current.resolved + current.not_resolved === 0
                  ? "No one has said yes or no yet"
                  : `${fmtCount(current.resolved)} yes, ${fmtCount(current.not_resolved)} no; ${fmtPct(current.response_pct)}% of conversations answered`
              }
            />
            <Kpi
              label="Time to first words"
              value={fmtSeconds(current.first_text_p50_ms)}
              unit="s"
              change={changeOf(
                current.first_text_p50_ms,
                previous.first_text_p50_ms,
                { unit: "s", higherIsBetter: false, days },
              )}
              note={
                current.first_text_p90_ms == null
                  ? "Median"
                  : `Median; 9 in 10 within ${fmtSeconds(current.first_text_p90_ms)} s`
              }
              trend={series("first_text_p50_ms")}
            />
            <Kpi
              label="Model spend"
              value={fmtUsd(current.cost_usd)}
              change={changeOf(current.cost_usd, previous.cost_usd, {
                unit: "pct",
                higherIsBetter: false,
                days,
              })}
              note={
                current.cost_per_resolved_usd == null
                  ? "No solved conversations to price yet"
                  : `${fmtUsd(current.cost_per_resolved_usd)} per solved conversation`
              }
              trend={counts("cost_usd")}
            />
            <Kpi
              label="Handed to support"
              value={fmtCount(current.handoffs)}
              change={changeOf(current.handoffs, previous.handoffs, {
                unit: "pct",
                higherIsBetter: false,
                days,
              })}
              note={`Out of ${plural(current.conversations, "conversation", "conversations")}`}
            />
          </section>
        </div>
        <div className="overview-column">
          <Attention
            mode={mode}
            now={now}
            status={status}
          />
          <RecentChanges status={status} />
        </div>
      </div>

      <Asking api={api} />

      <Endings endings={overview.endings} />

      <Trends labels={daily.labels} series={series} counts={counts} />

      <div className="overview-split">
        <Topics insights={insights} />
        <CitedArticles rows={insights.most_cited_articles} />
      </div>
    </>
  );
}

/* Status: the one sentence an on-call person needs, then the live numbers. */

const MODE_COPY: Record<string, { title: string; body: string; tone: string }> =
  {
    normal: {
      title: "Answering normally",
      body: "Replies come from the help centre, with every safety check on.",
      tone: "good",
    },
    search_only: {
      title: "Search-only mode",
      body: "No answers are written. Users get links to the closest help-centre articles.",
      tone: "warning",
    },
    off: {
      title: "The assistant is off",
      body: "Users are asked to contact HackerEarth support.",
      tone: "error",
    },
  };

function StatusHero({
  mode,
  now,
  status,
}: {
  mode: ModeState;
  now: OverviewData["now"];
  status: OpsStatus | null;
}) {
  const copy = MODE_COPY[mode.mode] ?? MODE_COPY.normal!;
  const cap = mode.daily_spend_cap_usd || null;
  const spentShare = cap
    ? Math.min(100, (mode.spent_today_usd / cap) * 100)
    : null;
  const active = status?.snapshots.snapshots.find((s) => s.is_active);
  return (
    <section
      className="hero"
      data-tone={copy.tone}
      aria-labelledby="status-title"
    >
      <div className="hero-head">
        <span className="hero-dot" aria-hidden="true" />
        <div>
          <h2 id="status-title">{copy.title}</h2>
          <p className="hero-body">
            {copy.body}
            {mode.cause === "spend_cap" &&
              " The daily spend cap was reached; it resets at midnight UTC."}
            {mode.reason &&
              mode.mode !== "normal" &&
              ` Reason given: “${mode.reason}”.`}
          </p>
        </div>
        <a className="btn-link hero-action" href="#/controls">
          Change mode
        </a>
      </div>
      <dl className="hero-facts">
        <div>
          <dt>Replies in progress</dt>
          <dd>{fmtCount(now.running_turns)}</dd>
        </div>
        <div>
          <dt>Replies, last hour</dt>
          <dd>{fmtCount(now.turns_last_hour)}</dd>
        </div>
        <div data-alert={now.failed_last_hour > 0}>
          <dt>Failed, last hour</dt>
          <dd>{fmtCount(now.failed_last_hour)}</dd>
        </div>
        <div className="hero-spend">
          <dt>Spend today</dt>
          <dd>
            {fmtUsd(mode.spent_today_usd)}
            <span className="hero-sub">
              {cap ? `of ${fmtUsd(cap, 0)} daily cap` : "No daily cap set"}
            </span>
          </dd>
          {spentShare != null && (
            <span
              className="meter"
              role="meter"
              aria-label="Share of the daily spend cap used"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(spentShare)}
              data-level={
                spentShare >= 90 ? "high" : spentShare >= 70 ? "mid" : "low"
              }
            >
              <span style={{ width: `${spentShare}%` }} />
            </span>
          )}
        </div>
        <div>
          <dt>Help centre</dt>
          <dd>
            {active ? `${fmtCount(active.article_count)} articles` : "–"}
            {active && (
              <span className="hero-sub">{`Updated ${fmtAgo(active.created_at)}`}</span>
            )}
          </dd>
        </div>
      </dl>
    </section>
  );
}

/* Needs attention: everything here links to the page that fixes it. */

type AttentionItem = {
  key?: string;
  tone: "error" | "warning" | "info";
  title: string;
  detail?: string;
  href: string;
  action: string;
};

function Attention({
  mode,
  now,
  status,
}: {
  mode: ModeState;
  now: OverviewData["now"];
  status: OpsStatus | null;
}) {
  const items: AttentionItem[] = [];
  if (now.failed_last_hour > 0)
    items.push({
      tone: "error",
      title: `${fmtCount(now.failed_last_hour)} ${now.failed_last_hour === 1 ? "reply" : "replies"} failed in the last hour`,
      detail: "Users got links instead of an answer, or an error.",
      href: "#/review/replies?reason=failed",
      action: "See the replies",
    });
  const cap = mode.daily_spend_cap_usd;
  if (cap && mode.spent_today_usd >= cap * 0.7 && mode.mode === "normal")
    items.push({
      tone: mode.spent_today_usd >= cap * 0.9 ? "error" : "warning",
      title: `${Math.round((mode.spent_today_usd / cap) * 100)}% of today's spend cap used`,
      detail:
        "At the cap the assistant switches to search-only until midnight UTC.",
      href: "#/settings",
      action: "Review the cap",
    });
  if (status?.snapshots.activation_paused)
    items.push({
      tone: "warning",
      title: "New help-centre content is paused",
      detail: "Synced changes are held back until you resume them.",
      href: "#/knowledge",
      action: "Open help centre",
    });
  for (const issue of status?.issues.slice(0, 4) ?? [])
    items.push({
      key: `issue-${issue.id}`,
      tone: issue.conversation_id ? "error" : "warning",
      title: ISSUE_COPY[issue.reason].title,
      detail: [
        issue.topic && topicLabel(issue.topic),
        !issue.conversation_id && `${fmtCount(issue.users)} users in 24 hours`,
      ]
        .filter(Boolean)
        .join(", "),
      href: "#/review",
      action: "Open issues",
    });
  if (status && status.issues.length > 4)
    items.push({
      tone: "info",
      title: `${status.issues.length - 4} more open ${status.issues.length === 5 ? "issue" : "issues"}`,
      detail: "",
      href: "#/review",
      action: "Open issues",
    });
  const soon =
    status?.notices.filter(
      (n) => new Date(n.expires_at).getTime() - Date.now() < 24 * 3_600_000,
    ) ?? [];
  if (soon.length > 0)
    items.push({
      tone: "info",
      title: `${soon.length} pinned ${soon.length === 1 ? "notice expires" : "notices expire"} within a day`,
      detail: soon.map((n) => `“${truncate(n.body, 48)}”`).join(", "),
      href: "#/notices",
      action: "Open notices",
    });
  return (
    <section className="panel attention" aria-labelledby="attention-title">
      <h2 id="attention-title">Needs attention</h2>
      {status == null ? (
        <Loading label="Checking" />
      ) : items.length === 0 ? (
        <p className="attention-clear">
          <span className="attention-check" aria-hidden="true" />
          Nothing needs you right now.
        </p>
      ) : (
        <ul className="attention-list">
          {items.map((item) => (
            <li key={item.key ?? item.title} data-tone={item.tone}>
              <a href={item.href}>
                <span className="attention-title">{item.title}</span>
                {item.detail && (
                  <span className="attention-detail">{item.detail}</span>
                )}
                <span className="attention-action">{item.action}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/* KPI tile */

function Kpi({
  label,
  value,
  unit,
  change,
  note,
  trend,
}: {
  label: string;
  value: string;
  unit?: string;
  change: Change | null;
  note?: string;
  trend?: (number | null)[];
}) {
  return (
    <div className="kpi">
      <p className="kpi-label">{label}</p>
      <p className="kpi-value">
        {value}
        {unit && value !== "–" && <span className="kpi-unit">{unit}</span>}
      </p>
      <p
        className="kpi-change"
        data-good={
          change == null || change.good === null
            ? "neutral"
            : String(change.good)
        }
      >
        {change?.up != null && (
          <span aria-hidden="true">{change.up ? "▲" : "▼"} </span>
        )}
        {change ? sentence(change.text) : "Nothing to compare with yet"}
      </p>
      {note && <p className="kpi-note">{note}</p>}
      {trend && <Sparkline values={trend} />}
    </div>
  );
}

/* Trends: one chart, a metric switch, every day of the period (quiet days are zero, not missing). */

const METRICS = [
  { value: "turns", label: "Replies" },
  { value: "latency", label: "First words" },
  { value: "failed", label: "Failed" },
  { value: "cost", label: "Spend" },
] as const;
type Metric = (typeof METRICS)[number]["value"];

function Trends({
  labels,
  series,
  counts,
}: {
  labels: string[];
  series: (key: string) => (number | null)[];
  counts: (key: string) => number[];
}) {
  const [metric, setMetric] = useState<Metric>("turns");
  const config = {
    turns: {
      title: "Replies per day",
      integer: true,
      format: (v: number) => fmtCount(v),
      series: [
        { name: "Replies", tone: "strong" as const, values: counts("turns") },
      ],
    },
    latency: {
      title: "Seconds to the first words of a reply, median and 9 in 10",
      format: (v: number) => `${(v / 1000).toFixed(1)} s`,
      series: [
        {
          name: "p50",
          tone: "strong" as const,
          values: series("first_text_p50_ms"),
        },
        {
          name: "p90",
          tone: "soft" as const,
          values: series("first_text_p90_ms"),
        },
      ],
    },
    failed: {
      title: "Errors and links-only fallbacks, share of the day's replies",
      format: (v: number) => `${v.toFixed(v >= 10 ? 0 : 1)}%`,
      series: [
        {
          name: "Failed",
          tone: "strong" as const,
          values: series("failed_pct"),
        },
      ],
    },
    cost: {
      title: "Model spend per day, US dollars",
      format: (v: number) => `$${v.toFixed(v >= 10 ? 0 : 2)}`,
      series: [
        { name: "Spend", tone: "strong" as const, values: counts("cost_usd") },
      ],
    },
  }[metric];
  return (
    <Panel
      title="Trends"
      description={config.title}
      tableToggle
      actions={
        <Segmented
          label="Metric"
          options={[...METRICS]}
          value={metric}
          onChange={setMetric}
        />
      }
    >
      {(table) => (
        <LineChart
          title={config.title}
          labels={labels}
          showTable={table}
          format={config.format}
          series={config.series}
          integer={"integer" in config}
          height={240}
        />
      )}
    </Panel>
  );
}

/* Recent changes from the audit log */

function RecentChanges({ status }: { status: OpsStatus | null }) {
  return (
    <Panel
      title="Recent changes"
      description="Who changed what in this console"
      actions={
        <a className="btn-link" href="#/audit">
          Audit log
        </a>
      }
    >
      {status == null ? (
        <Loading />
      ) : status.recent.length === 0 ? (
        <p className="empty-note">No changes recorded yet.</p>
      ) : (
        <ol className="activity">
          {status.recent.map((entry) => (
            <li key={entry.id}>
              <span className="activity-what">
                {ACTION_LABELS[entry.action] ?? entry.action}
              </span>
              <span className="activity-meta">
                {entry.actor_email},{" "}
                <time dateTime={entry.created_at}>
                  {fmtAgo(entry.created_at)}
                </time>
              </span>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}

/* Endings: what happened to every conversation, including the ones where nobody answered. */

const ENDINGS: { key: Ending; label: string; how: string }[] = [
  { key: "solved", label: "Solved", how: "The user said yes" },
  { key: "not_solved", label: "Not solved", how: "The user said no" },
  {
    key: "handed_to_support",
    label: "Handed to support",
    how: "A ticket was created, with no yes or no",
  },
  {
    key: "silent_problem",
    label: "Silent, likely a problem",
    how: "The last answer fell short, or they asked about the same topic again within 7 days",
  },
  {
    key: "silent_no_problem",
    label: "Silent, no sign of a problem",
    how: "The last answer had a source and they haven't come back about it",
  },
];

function Endings({ endings }: { endings: OverviewData["endings"] }) {
  const total = ENDINGS.reduce((sum, e) => sum + endings[e.key], 0);
  return (
    <Panel
      title="How conversations ended"
      description="Silent means no yes or no. It isn't counted as solved, and recent chats can still move group."
    >
      {total === 0 ? (
        <p className="empty-note">No questions in this period.</p>
      ) : (
        <div className="table-scroll">
          <table className="table endings">
            <thead>
              <tr>
                <th scope="col">Ending</th>
                <th scope="col">Conversations</th>
              </tr>
            </thead>
            <tbody>
              {ENDINGS.map(({ key, label, how }) => {
                const share = (endings[key] / total) * 100;
                return (
                  <tr key={key}>
                    <th scope="row">
                      {label}
                      <span className="cell-sub">{how}</span>
                    </th>
                    <td>
                      <span className="topic-bar">
                        <span className="topic-track" aria-hidden="true">
                          {share > 0 && <span style={{ width: `${share}%` }} />}
                        </span>
                        <span className="topic-count">
                          {fmtCount(endings[key])}{" "}
                          <span className="topic-share">
                            {share.toFixed(0)}%
                          </span>
                        </span>
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {endings.no_question > 0 && (
        <p className="empty-note">
          Left out: {plural(endings.no_question, "conversation", "conversations")}{" "}
          with only greetings or blocked messages.
        </p>
      )}
    </Panel>
  );
}

/* Topics: what people ask, and where the help centre falls short, in one table. */

function Topics({ insights }: { insights: Insights }) {
  const gaps = new Map(
    insights.documentation_gaps.map((r) => [
      String(r.topic),
      Number(r.not_covered),
    ]),
  );
  const weak = new Map(
    insights.weakest_topics.map((r) => [String(r.topic), Number(r.weak_pct)]),
  );
  const rows = insights.most_asked_topics.slice(0, 8);
  const max = Math.max(1, ...rows.map((r) => Number(r.turns)));
  return (
    <Panel
      title="Topics"
      description="What people ask about, and where answers fall short"
    >
      {rows.length === 0 ? (
        <p className="empty-note">No questions in this period.</p>
      ) : (
        <div className="table-scroll">
          <table className="table topics">
            <thead>
              <tr>
                <th scope="col">Topic</th>
                <th scope="col">Replies</th>
                <th scope="col" className="num">
                  Not covered
                </th>
                <th scope="col" className="num">
                  Went badly
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const topic = String(r.topic);
                const notCovered = gaps.get(topic) ?? 0;
                const weakPct = weak.get(topic) ?? 0;
                return (
                  <tr key={topic}>
                    <th scope="row">{topicLabel(topic)}</th>
                    <td>
                      <span className="topic-bar">
                        <span className="topic-track" aria-hidden="true">
                          <span
                            style={{
                              width: `${(Number(r.turns) / max) * 100}%`,
                            }}
                          />
                        </span>
                        <span className="topic-count">
                          {fmtCount(Number(r.turns))}{" "}
                          <span className="topic-share">
                            {Number(r.share_pct).toFixed(0)}%
                          </span>
                        </span>
                      </span>
                    </td>
                    <td className="num" data-alert={notCovered > 0}>
                      {fmtCount(notCovered)}
                    </td>
                    <td className="num" data-alert={weakPct >= 20}>
                      {weakPct > 0 ? `${weakPct.toFixed(0)}%` : "–"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

function CitedArticles({ rows }: { rows: Row[] }) {
  return (
    <Panel
      title="Most cited articles"
      description="What the assistant serves, and how those replies were rated"
    >
      {rows.length === 0 ? (
        <p className="empty-note">No articles cited in this period.</p>
      ) : (
        <ol className="cited">
          {rows.slice(0, 6).map((r) => (
            <li key={String(r.article_id)}>
              {r.url ? (
                <a
                  href={String(r.url)}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {String(r.title ?? r.article_id)}
                </a>
              ) : (
                <span>{String(r.title ?? r.article_id)}</span>
              )}
              <span className="cited-meta">
                Cited {plural(Number(r.times_cited), "time", "times")},{" "}
                {fmtCount(Number(r.thumbs_up))} solved,{" "}
                <span data-alert={Number(r.thumbs_down) > 0}>
                  {fmtCount(Number(r.thumbs_down))} not solved
                </span>
              </span>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}

/* Helpers */

const num = (row: Row, key: string) =>
  row[key] == null ? null : Number(row[key]);
const plural = (n: number, one: string, many: string) =>
  `${fmtCount(n)} ${n === 1 ? one : many}`;
const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const truncate = (text: string, max: number) =>
  text.length > max ? `${text.slice(0, max - 1)}…` : text;

/** Every day of the period, oldest first (UTC, as the API buckets); a day with no replies is null. */
export function fillDays(
  rows: Row[],
  days: number,
  today = new Date(),
): { labels: string[]; rows: (Row | null)[] } {
  const byDay = new Map(rows.map((r) => [String(r.day).slice(0, 10), r]));
  const labels: string[] = [];
  const filled: (Row | null)[] = [];
  for (let back = days - 1; back >= 0; back--) {
    const iso = new Date(
      Date.UTC(
        today.getUTCFullYear(),
        today.getUTCMonth(),
        today.getUTCDate() - back,
      ),
    )
      .toISOString()
      .slice(0, 10);
    labels.push(fmtDay(iso));
    filled.push(byDay.get(iso) ?? null);
  }
  return { labels, rows: filled };
}
