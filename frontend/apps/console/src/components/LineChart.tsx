// A daily line chart in SVG: one axis, 2px lines, recessive grid, crosshair + tooltip on hover and
// on arrow keys, and a table for screen readers. Two series (p50/p90) are one hue, dark and light, the light one
// dashed and both named at their line ends, so identity never rests on colour alone.
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

export type Series = { name: string; values: (number | null)[]; tone: "strong" | "soft" };

type Props = {
  title: string;
  labels: string[];
  series: Series[];
  format: (value: number) => string;
  height?: number;
  integer?: boolean; // counts: whole-number gridlines only
};

const PAD = { top: 12, right: 56, bottom: 28, left: 44 };

function niceMax(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  const step = [1, 2, 2.5, 5, 10].find((s) => s * power >= value) ?? 10;
  return step * power;
}

export function LineChart({ title, labels, series, format, height = 200, integer = false }: Props) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(600);
  const [active, setActive] = useState<number | null>(null);
  const tooltipId = useId();

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => entry && setWidth(Math.max(280, entry.contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const max = useMemo(() => {
    const top = niceMax(Math.max(0, ...series.flatMap((s) => s.values.filter((v): v is number => v != null))));
    return integer ? Math.max(4, top) : top;
  }, [series, integer]);
  const plotW = width - PAD.left - PAD.right;
  const plotH = height - PAD.top - PAD.bottom;
  const x = (i: number) => PAD.left + (labels.length <= 1 ? plotW / 2 : (i / (labels.length - 1)) * plotW);
  const y = (v: number) => PAD.top + plotH - (v / max) * plotH;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max).filter((t) => !integer || Number.isInteger(t));
  const labelEvery = Math.max(1, Math.ceil(labels.length / Math.floor(plotW / 64)));

  const path = (values: (number | null)[]) =>
    values
      .map((v, i) => (v == null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`))
      .reduce<string>((d, point, i, all) => {
        if (point == null) return d;
        return d + (i === 0 || all[i - 1] == null ? ` M${point}` : ` L${point}`);
      }, "");

  const pick = (event: PointerEvent<SVGRectElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    const fraction = (event.clientX - bounds.left) / bounds.width;
    setActive(Math.round(fraction * (labels.length - 1)));
  };
  const onKey = (event: KeyboardEvent<SVGSVGElement>) => {
    if (event.key === "ArrowRight") setActive((a) => Math.min(labels.length - 1, (a ?? -1) + 1));
    else if (event.key === "ArrowLeft") setActive((a) => Math.max(0, (a ?? labels.length) - 1));
    else if (event.key === "Escape") setActive(null);
    else return;
    event.preventDefault();
  };

  if (labels.length === 0) return <p className="empty-note">No replies in this period yet.</p>;

  const lastIndex = (values: (number | null)[]) => values.reduce<number>((last, v, i) => (v == null ? last : i), -1);

  return (
    <div className="chart" ref={frame}>
      <svg
          width={width}
          height={height}
          role="img"
          aria-label={`${title}. Use the arrow keys to read each day.`}
          aria-describedby={active != null ? tooltipId : undefined}
          tabIndex={0}
          // A click must not focus the chart and ring it; Tab still does, for the arrow keys.
          onMouseDown={(event) => event.preventDefault()}
          onKeyDown={onKey}
          onBlur={() => setActive(null)}
        >
          {ticks.map((t) => (
            <g key={t}>
              <line className="chart-grid" x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} />
              <text className="chart-axis" x={PAD.left - 8} y={y(t)} dy="0.32em" textAnchor="end">
                {format(t)}
              </text>
            </g>
          ))}
          {labels.map((label, i) =>
            i % labelEvery === 0 ? (
              <text key={label} className="chart-axis" x={x(i)} y={height - 8} textAnchor="middle">
                {label}
              </text>
            ) : null,
          )}
          {active != null && <line className="chart-crosshair" x1={x(active)} x2={x(active)} y1={PAD.top} y2={PAD.top + plotH} />}
          {series.map((s) => {
            const last = lastIndex(s.values);
            return (
              <g key={s.name} className={`chart-series chart-${s.tone}`}>
                <path d={path(s.values)} />
                {s.values.map((v, i) =>
                  // A day with no neighbour on either side has no line to sit on: mark it.
                  v != null && s.values[i - 1] == null && s.values[i + 1] == null ? (
                    <circle key={i} cx={x(i)} cy={y(v)} r={4} />
                  ) : null,
                )}
                {series.length > 1 && last >= 0 && (
                  <text className="chart-end-label" x={x(last) + 8} y={y(s.values[last]!)} dy="0.32em">
                    {s.name}
                  </text>
                )}
                {active != null && s.values[active] != null && (
                  <circle className="chart-dot" cx={x(active)} cy={y(s.values[active]!)} r={5} />
                )}
              </g>
            );
          })}
          <rect
            className="chart-hit"
            x={PAD.left}
            y={PAD.top}
            width={plotW}
            height={plotH}
            onPointerMove={pick}
            onPointerLeave={() => setActive(null)}
          />
        </svg>
      {active != null && (
        <div
          id={tooltipId}
          className="chart-tooltip"
          role="status"
          style={{ left: Math.min(Math.max(x(active), 80), width - 80), top: 0 }}
        >
          <strong>{labels[active]}</strong>
          {series.map((s) => (
            <span key={s.name} className="chart-tooltip-row">
              <i className={`swatch chart-${s.tone}`} aria-hidden="true" />
              {series.length > 1 && `${s.name} `}
              {s.values[active] == null ? "–" : format(s.values[active]!)}
            </span>
          ))}
        </div>
      )}
      {/* The same numbers for screen readers. */}
        <div className="visually-hidden">
          <table>
            <caption>{title}</caption>
            <thead>
              <tr>
                <th scope="col">Day</th>
                {series.map((s) => (
                  <th key={s.name} scope="col" >
                    {s.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {labels.map((label, i) => (
                <tr key={label}>
                  <th scope="row">{label}</th>
                  {series.map((s) => (
                    <td key={s.name}>
                      {s.values[i] == null ? "–" : format(s.values[i]!)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
    </div>
  );
}
