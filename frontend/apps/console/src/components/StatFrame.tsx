// `up` is the direction (the arrow); `good` is whether that direction helps (the colour).
export type Change = { text: string; up: boolean | null; good: boolean | null };

/** "+4.2 pts vs previous 7 days": `higherIsBetter` decides good or bad; tiny changes are neutral. */
export function changeOf(
  current: number | null,
  previous: number | null,
  options: { unit: "pts" | "pct" | "s"; higherIsBetter: boolean; days: number },
): Change | null {
  if (current == null || previous == null) return null;
  const since = `vs previous ${options.days} days`;
  let delta: number;
  let text: string;
  if (options.unit === "pts") {
    delta = current - previous;
    text = `${delta >= 0 ? "+" : "−"}${Math.abs(delta).toFixed(1)} pts ${since}`;
  } else if (options.unit === "s") {
    delta = current - previous;
    text = `${delta >= 0 ? "+" : "−"}${Math.abs(delta / 1000).toFixed(1)} s ${since}`;
  } else {
    if (previous === 0)
      return { text: current === 0 ? `no change ${since}` : `none in the previous ${options.days} days`, up: null, good: null };
    delta = ((current - previous) / previous) * 100;
    text = `${delta >= 0 ? "+" : "−"}${Math.abs(delta).toFixed(0)}% ${since}`;
  }
  const negligible = options.unit === "s" ? Math.abs(delta) < 100 : Math.abs(delta) < 0.5;
  if (negligible) return { text, up: null, good: null };
  return { text, up: delta > 0, good: delta > 0 === options.higherIsBetter };
}
