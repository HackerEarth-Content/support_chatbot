import { describe, expect, it } from "vitest";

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

import { rollup } from "./pages/Audit";

describe("rollup", () => {
  const rows = [
    { day: "2026-12-01", action: "mode_set", actor_email: "a@x.co", count: 2 },
    { day: "2026-11-30", action: "mode_set", actor_email: "b@x.co", count: 1 },
    { day: "2026-12-07", action: "issue_closed", actor_email: "a@x.co", count: 3 },
  ];
  it("counts by month, newest first, split by action and person", () => {
    const [december, november] = rollup(rows, "month");
    expect(december).toMatchObject({ key: "2026-12", total: 5, people: [["a@x.co", 5]] });
    expect(november).toMatchObject({ key: "2026-11", total: 1 });
  });
  it("starts weeks on Monday", () => {
    expect(rollup(rows, "week").map((b) => b.key)).toEqual(["2026-12-07", "2026-11-30"]);
  });
});
