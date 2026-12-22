// A decorative trend line under a KPI: the tile's text carries the number, so this stays
// aria-hidden. Null days break the line. Stretches to its box (non-scaling stroke keeps it 2px).
export function Sparkline({ values }: { values: (number | null)[] }) {
  const known = values.filter((v): v is number => v != null);
  if (known.length < 2) return <div className="sparkline" aria-hidden="true" />; // one reading is not a trend
  const max = Math.max(...known, 0);
  const min = Math.min(...known, 0);
  const span = max - min || 1;
  const [w, h] = [100, 32];
  const x = (i: number) => (i / (values.length - 1)) * w;
  const y = (v: number) => h - 2 - ((v - min) / span) * (h - 4);
  let line = "";
  values.forEach((v, i) => {
    if (v == null) return;
    line += `${i === 0 || values[i - 1] == null ? "M" : "L"}${x(i).toFixed(2)},${y(v).toFixed(2)} `;
  });
  return (
    <svg className="sparkline" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <line x1="0" x2={w} y1={y(0)} y2={y(0)} className="sparkline-base" vectorEffect="non-scaling-stroke" />
      <path d={line} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}
