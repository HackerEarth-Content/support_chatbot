import { useState } from "react";
import type { AdminApi, CostRow } from "../api";
import { Donut } from "../components/Donut";
import { LineChart } from "../components/LineChart";
import { ErrorNote, Loading, Panel, Segmented } from "../components/ui";
import { fmtCount, fmtDay, fmtUsd, REPLY_STEPS, SPEND_USES } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

const PERIODS = [
  { value: 7, label: "7 days" },
  { value: 30, label: "30 days" },
  { value: 90, label: "90 days" },
];

const total = (rows: CostRow[]) => rows.reduce((sum, r) => sum + r.cost_usd, 0);

// "claude-opus-5-5" reads as "Opus 5.5".
const modelName = (id: string) => id.replace(/^claude-(\w)(\w+)-(\d+)-(\d+).*$/, (_, a: string, b: string, major, minor) => `${a.toUpperCase()}${b} ${major}.${minor}`);

/** The largest shares of the spend, the rest as one. */
function shares(rows: CostRow[], name: (row: CostRow) => string, most = 5) {
  const sums = new Map<string, { cost: number; calls: number }>();
  for (const r of rows) {
    const sum = sums.get(name(r)) ?? { cost: 0, calls: 0 };
    sums.set(name(r), { cost: sum.cost + r.cost_usd, calls: sum.calls + r.calls });
  }
  const sorted = [...sums].sort(([, a], [, b]) => b.cost - a.cost);
  const rest = sorted.splice(most).reduce((sum, [, v]) => ({ cost: sum.cost + v.cost, calls: sum.calls + v.calls }), { cost: 0, calls: 0 });
  if (rest.calls) sorted.push(["Other", rest]);
  return sorted.map(([label, v], i) => ({ key: `rank-${i}`, label, how: `${fmtCount(v.calls)} calls`, value: v.cost }));
}

export function Costs({ api }: { api: AdminApi }) {
  const [days, setDays] = useState(7); // the overview's default, so the two totals match
  const refresh = useLiveKey(12);
  const { data, error, reload } = useResource(() => api.costs(days), [api, days, refresh]);
  const rows = data?.rows ?? [];
  // Every day of the period, so a day without spend shows as zero.
  const dates = Array.from({ length: days }, (_, i) => new Date(Date.now() - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10));
  return (
    <div className="page">
      <header className="page-head">
        <h1>Platform AI cost</h1>
        <Segmented label="Period" options={PERIODS} value={days} onChange={setDays} />
      </header>
      {error != null && <ErrorNote error={error} onRetry={reload} />}
      {data == null ? (
        error == null && <Loading />
      ) : rows.length === 0 ? (
        <p>No model calls in this period.</p>
      ) : (
        <>
          <section className="kpis cost-kpis" aria-label={`Last ${days} days`}>
            {[
              ["Total spend", fmtUsd(data.total_usd), `Last ${days} days`],
              ["Replies written", fmtCount(data.replies), "Each counted once"],
              ["Cost per reply", data.replies ? fmtUsd(data.reply_usd / data.replies, 3) : "–", `${fmtUsd(data.reply_usd)} over those replies`],
            ].map(([label, value, note]) => (
              <div className="kpi" key={label}>
                <p className="kpi-label">{label}</p>
                <p className="kpi-value">{value}</p>
                <p className="kpi-note">{note}</p>
              </div>
            ))}
          </section>
          <Panel title="Spend by day">
            <LineChart
              title="Model spend by day"
              labels={dates.map(fmtDay)}
              series={[{ name: "Spend", tone: "strong", values: dates.map((d) => total(rows.filter((r) => r.day === d))) }]}
              format={(v) => fmtUsd(v)}
            />
          </Panel>
          <Panel
            title="Inside candidate replies"
            description={`${fmtUsd(total(rows.filter((r) => r.use === "replies")))} in all, split by the step that used a model. Steps with no calls are left out.`}
          >
            <Donut unit="on replies" format={(v) => (v > 0 && v < 0.01 ? "<$0.01" : fmtUsd(v))} slices={shares(rows.filter((r) => r.use === "replies"), (r) => REPLY_STEPS[r.step], 6)} />
          </Panel>
          <div className="cost-split">
            <Panel title="By model">
              <Donut unit="spent" format={(v) => fmtUsd(v)} slices={shares(rows, (r) => modelName(r.model))} />
            </Panel>
            <Panel title="By use">
              <Donut unit="spent" format={(v) => fmtUsd(v)} slices={shares(rows, (r) => SPEND_USES[r.use])} />
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
