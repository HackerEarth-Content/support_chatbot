// Parts of one whole: a ring with the total in the middle. The legend beside it names every slice
// with its count, so nothing is told by colour alone; slices are separated by a gap.
import { fmtCount } from "../format";

export type Slice = { key: string; label: string; how: string; value: number };

const R = 70;
const LENGTH = 2 * Math.PI * R;

export function Donut({ slices, unit, format = fmtCount }: { slices: Slice[]; unit: string; format?: (value: number) => string }) {
  const total = slices.reduce((sum, s) => sum + s.value, 0);
  let start = 0;
  return (
    <div className="donut">
      <svg viewBox="0 0 180 180" role="img" aria-label={`${format(total)} ${unit}, split as listed`}>
        {slices.map((s) => {
          const length = (s.value / total) * LENGTH || 0;
          const offset = start;
          start += length;
          return s.value === 0 ? null : (
            <circle
              key={s.key}
              className="donut-slice"
              data-slice={s.key}
              cx={90}
              cy={90}
              r={R}
              strokeDasharray={`${Math.max(1, length - 2)} ${LENGTH}`}
              strokeDashoffset={-offset}
            >
              <title>{`${s.label}: ${format(s.value)}`}</title>
            </circle>
          );
        })}
        <text className="donut-total" x={90} y={86} textAnchor="middle">
          {format(total)}
        </text>
        <text className="donut-unit" x={90} y={108} textAnchor="middle">
          {unit}
        </text>
      </svg>
      <ul className="donut-legend">
        {slices.map((s) => (
          <li key={s.key}>
            <span className="donut-key" data-slice={s.key} aria-hidden="true" />
            <span className="donut-label">
              {s.label}
              <span className="cell-sub">{s.how}</span>
            </span>
            <span className="donut-value">
              {format(s.value)}
              <span className="topic-share">{((s.value / total) * 100).toFixed(0)}%</span>
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
