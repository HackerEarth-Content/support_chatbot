import { useRef, useState, type ReactNode, type SyntheticEvent } from "react";
import type { AdminApi, HandoffGroup, HandoffReport } from "../api";
import { LineChart } from "../components/LineChart";
import { ErrorNote, Loading, Panel, Segmented } from "../components/ui";
import { fmtCount, fmtDay, fmtPct, topicLabel } from "../format";
import { useResource } from "../hooks";
import { useLiveKey } from "../live";

const topic = (row: { topic: string | null }) => (row.topic ? topicLabel(row.topic) : "Not known");

const MEANING = {
  pointed: "The assistant pointed the candidate to support. It may also have answered the question.",
  opened: "The candidate saw the ticket form.",
  tickets: "The candidate sent the form and a HubSpot ticket was created.",
  failed: "The candidate sent the form, but HubSpot did not create the ticket.",
  unanswered: "The help centre had no answer, so the assistant offered a person.",
  staff: "The candidate asked for a person, or for something only your team can do, such as a retest.",
};

/** A label that explains itself on hover or keyboard focus. */
function Hint({ text, children }: { text: string; children: ReactNode }) {
  const tip = useRef<HTMLSpanElement>(null);
  // A popover sits above every scroller and panel; it is placed under the label as it opens.
  const show = (event: SyntheticEvent<HTMLElement>) => {
    const box = tip.current!;
    const label = event.currentTarget.getBoundingClientRect();
    box.togglePopover(true);
    const below = label.bottom + 6;
    box.style.top = `${below + box.offsetHeight > innerHeight ? label.top - box.offsetHeight - 6 : below}px`;
    box.style.left = `${Math.max(8, Math.min(label.left, document.documentElement.clientWidth - box.offsetWidth - 8))}px`;
  };
  const hide = () => tip.current!.togglePopover(false);
  return (
    <span className="tip" tabIndex={0} onPointerEnter={show} onPointerLeave={hide} onFocus={show} onBlur={hide}>
      {children}
      <span ref={tip} className="tip-text" role="tooltip" popover="manual">{text}</span>
    </span>
  );
}

function Breakdown<T extends HandoffGroup>({ rows, label, name }: { rows: T[]; label: string; name: (row: T) => string }) {
  if (rows.length === 0) return <p className="empty-note">None in this period.</p>;
  return (
    <div className="table-scroll">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">{label}</th>
            <th scope="col" className="num"><Hint text={MEANING.pointed}>Pointed to support</Hint></th>
            <th scope="col" className="num"><Hint text={MEANING.tickets}>Tickets raised</Hint></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={name(row)}>
              <th scope="row">{name(row)}</th>
              <td className="num">{fmtCount(row.offered)}</td>
              <td className="num">
                {fmtCount(row.tickets)}
                {row.failed > 0 && <span className="failed"> ({fmtCount(row.failed)} failed)</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Summary({ report }: { report: HandoffReport }) {
  const opened = report.offered ? Math.round((100 * report.drafted) / report.offered) : null;
  const facts: [string, string, string, string][] = [
    ["Tickets raised", MEANING.tickets, fmtCount(report.tickets), `${fmtPct(report.ticket_rate_pct)}% of ${fmtCount(report.conversations)} conversations`],
    ["Pointed to support", MEANING.pointed, fmtCount(report.offered), "By a rule, a missing answer or the button"],
    ["Form opened", MEANING.opened, fmtCount(report.drafted), opened === null ? "" : `${opened}% of those`],
    ...(report.failed > 0
      ? [["Tickets failed", MEANING.failed, fmtCount(report.failed), "HubSpot did not create them"] as [string, string, string, string]]
      : []),
  ];
  return (
    <dl className="facts" aria-label={`Last ${report.days} days`}>
      {facts.map(([label, meaning, value, note]) => (
        <div key={label} data-alert={label === "Tickets failed"}>
          <dt><Hint text={meaning}>{label}</Hint></dt>
          <dd>{value}</dd>
          <dd className="facts-note">{note}</dd>
        </div>
      ))}
    </dl>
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
          <h1>Handoffs</h1>
          <p className="page-lead">
            Every time the assistant pointed someone to support: about what, and whether it became a ticket.
            A request for a person, or for something only staff can do, gets a button that opens the ticket form. No
            message text is kept here.
          </p>
        </div>
        <Segmented label="Period" value={days} onChange={setDays} options={[7, 30, 90].map((value) => ({ value, label: `${value} days` }))} />
      </header>
      {report.error != null && <ErrorNote error={report.error} onRetry={report.reload} />}
      {report.loading && !data && <Loading />}
      {data && (
        <>
          <Summary report={data} />
          <div className="handoff-about">
            <Panel title="About what: the bot couldn't answer" description={MEANING.unanswered}>
              <Breakdown rows={data.about_unanswered} label="Topic" name={topic} />
            </Panel>
            <Panel title="About what: needs staff action" description={MEANING.staff}>
              <Breakdown rows={data.about_staff} label="Topic" name={topic} />
            </Panel>
          </div>
          <Panel title="Which event" description="Handoffs from a challenge page or about a tracked event.">
            <Breakdown rows={data.by_event} label="Event" name={(row) => row.event} />
          </Panel>
          <Panel title="Per day">
            <LineChart
              title="Handoffs per day"
              labels={data.daily.map((row) => fmtDay(row.day))}
              series={[
                { name: "Tickets", values: data.daily.map((row) => row.tickets), tone: "strong" },
                { name: "Pointed to support", values: data.daily.map((row) => row.offered), tone: "soft" },
              ]}
              format={fmtCount}
              integer
            />
          </Panel>
        </>
      )}
    </div>
  );
}
