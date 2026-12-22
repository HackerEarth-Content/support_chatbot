import { describe, expect, it } from "vitest";
import { changeOf } from "./components/StatFrame";

describe("changeOf", () => {
  it("separates direction from goodness", () => {
    const cheaper = changeOf(0.5, 1, { unit: "pct", higherIsBetter: false, days: 7 });
    expect(cheaper).toMatchObject({ up: false, good: true, text: "−50% vs previous 7 days" });
    const slower = changeOf(5000, 4000, { unit: "s", higherIsBetter: false, days: 7 });
    expect(slower).toMatchObject({ up: true, good: false });
  });
  it("treats tiny changes and an empty previous period as neutral", () => {
    expect(changeOf(50.2, 50, { unit: "pts", higherIsBetter: true, days: 7 })).toMatchObject({ up: null, good: null });
    expect(changeOf(3, 0, { unit: "pct", higherIsBetter: true, days: 30 })).toEqual({
      text: "none in the previous 30 days",
      up: null,
      good: null,
    });
    expect(changeOf(null, 4, { unit: "pct", higherIsBetter: true, days: 7 })).toBeNull();
  });
});

import { fmtSetting } from "./format";

describe("fmtSetting", () => {
  it("shows each unit the way the settings page edits it", () => {
    expect(fmtSetting("usd", 0)).toBe("$0 (off)");
    expect(fmtSetting("usd", 50)).toBe("$50");
    expect(fmtSetting("share", 0.1)).toBe("10%");
    expect(fmtSetting("share", 0.075)).toBe("7.5%");
    expect(fmtSetting("times", 3)).toBe("3x");
    expect(fmtSetting("count", 30)).toBe("30");
  });
});

import { fillDays } from "./pages/Overview";

describe("fillDays", () => {
  it("returns every day of the period, oldest first, with quiet days as null", () => {
    const today = new Date("2026-12-16T09:00:00Z");
    const { labels, rows } = fillDays([{ day: "2026-12-15", turns: 4 }], 3, today);
    expect(labels).toEqual(["Dec 14", "Dec 15", "Dec 16"]);
    expect(rows).toEqual([null, { day: "2026-12-15", turns: 4 }, null]);
  });
});
