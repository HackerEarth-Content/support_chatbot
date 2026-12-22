import { useState } from "react";
import type { AdminApi, HandoffGroup, HandoffReport } from "../api";
import { LineChart } from "../components/LineChart";
import { ErrorNote, Loading, Panel, Segmented, Tag } from "../components/ui";
import { fmtCount, fmtDateTime, fmtDay, fmtPct, topicLabel } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

const TRIGGER_LABEL: Record<string, string> = {
  action_request: "Asked support to do something (rule)",
  asked_for_human: "Asked for a person (rule)",
  no_answer: "Bot couldn't answer",
  user_button: "Pressed “Talk to a person”",
};
const STATUS_LABEL: Record<string, string> = {
  offered: "Offered, not opened",
  drafted: "Form opened, not sent",
  ticket_created: "Ticket created",
  failed: "Ticket failed",
};
const PERSONA_LABEL: Record<string, string> = { community: "Candidate", recruiter: "Recruiter", admin: "Admin" };

function Breakdown<T extends HandoffGroup>({ rows, label, name }: { rows: T[]; label: string; name: (row: T) => string }) {
  if (rows.length === 0) return <p className="empty-note">None in this period.</p>;
  return (
    <div className="table-scroll">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">{label}</th>
            <th scope="col" className="num">Offered</th>
            <th scope="col" className="num">Form opened</th>
            <th scope="col" className="num">Tickets</th>
            <th scope="col" className="num">Failed</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={name(row)}>
              <th scope="row">{name(row)}</th>
              <td className="num">{fmtCount(row.offered)}</td>
              <td className="num">{fmtCount(row.drafted)}</td>
              <td className="num">{fmtCount(row.tickets)}</td>
              <td className="num">{fmtCount(row.failed)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Kpi({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="kpi">
      <p className="kpi-label">{label}</p>
      <p className="kpi-value">{value}</p>
      {note && <p className="kpi-note">{note}</p>}
    </div>
  );
}

function Summary({ report }: { report: HandoffReport }) {
  const opened = report.offered ? Math.round((100 * report.drafted) / report.offered) : null;
  return (
    <section className="kpis" aria-label={`Last ${report.days} days`}>
      <Kpi
        label="Tickets to support"
        value={fmtCount(report.tickets)}
        note={`${fmtPct(report.ticket_rate_pct)}% of ${fmtCount(report.conversations)} conversations`}
      />
      <Kpi label="Handoffs offered" value={fmtCount(report.offered)} note="By a rule, a missing answer or the button" />
      <Kpi label="Form opened" value={fmtCount(report.drafted)} note={opened === null ? undefined : `${opened}% of offers`} />
      <Kpi label="Tickets failed" value={fmtCount(report.failed)} note="HubSpot did not create them" />
    </section>
  );
}

export function Handoffs({ api }: { api: AdminApi }) {
  const changes = useLiveKey();
  const [days, setDays] = useState(30);
  const report = useResource(() => api.handoffs(days), [api, days, changes]);
  const data = report.data;

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Support</p>
          <h1>Handoffs to the support team</h1>
          <p className="page-lead">
            Every time the assistant sent someone towards a person: why, about what, and whether it became a ticket.
            Requests for a person and actions only staff can take go to support by rule, without an answer from the
            bot. No message text is kept here.
          </p>
        </div>
        <Segmented label="Period" value={days} onChange={setDays} options={[7, 30, 90].map((value) => ({ value, label: `${value} days` }))} />
      </header>
      {report.error != null && <ErrorNote error={report.error} onRetry={report.reload} />}
      {report.loading && !data && <Loading />}
      {data && (
        <>
          <Summary report={data} />
          <Panel title="Per day" tableToggle>
            {(showTable) => (
              <LineChart
                title="Handoffs per day"
                labels={data.daily.map((row) => fmtDay(row.day))}
                series={[
                  { name: "Tickets", values: data.daily.map((row) => row.tickets), tone: "strong" },
                  { name: "Offered", values: data.daily.map((row) => row.offered), tone: "soft" },
                ]}
                format={fmtCount}
                showTable={showTable}
                integer
              />
            )}
          </Panel>
          <Panel title="Why" description="What sent the conversation to support.">
            <Breakdown rows={data.by_trigger} label="Reason" name={(row) => TRIGGER_LABEL[row.trigger] ?? row.trigger} />
          </Panel>
          <Panel title="About what" description="The topic of the message that led to the handoff.">
            <Breakdown rows={data.by_topic} label="Topic" name={(row) => (row.topic ? topicLabel(row.topic) : "Not known")} />
          </Panel>
          <Panel title="Which event" description="Handoffs from a challenge page or about a tracked event.">
            <Breakdown rows={data.by_event} label="Event" name={(row) => row.event} />
          </Panel>
          <Panel title="Who">
            <Breakdown rows={data.by_persona} label="User" name={(row) => PERSONA_LABEL[row.persona] ?? row.persona} />
          </Panel>
          <Panel title="Latest" description="The 50 newest in this period.">
            {data.recent.length === 0 ? (
              <p className="empty-note">None in this period.</p>
            ) : (
              <div className="table-scroll">
                <table className="table">
                  <thead>
                    <tr>
                      <th scope="col">When</th>
                      <th scope="col">Reason</th>
                      <th scope="col">Topic</th>
                      <th scope="col">Status</th>
                      <th scope="col">HubSpot ticket</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.recent.map((row) => (
                      <tr key={row.id}>
                        <th scope="row">
                          {fmtDateTime(row.offered_at)}
                          <span className="cell-sub">
                            {PERSONA_LABEL[row.persona] ?? row.persona}
                            {row.event && ` · ${row.event}`}
                          </span>
                        </th>
                        <td>{TRIGGER_LABEL[row.trigger] ?? row.trigger}</td>
                        <td>{row.topic ? topicLabel(row.topic) : "Not known"}</td>
                        <td>
                          <Tag tone={row.status === "ticket_created" ? "success" : row.status === "failed" ? "error" : "neutral"}>
                            {STATUS_LABEL[row.status] ?? row.status}
                          </Tag>
                        </td>
                        <td className="mono">{row.ticket_id ?? "–"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </>
      )}
    </div>
  );
}
