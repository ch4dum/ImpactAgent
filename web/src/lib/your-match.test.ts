import { describe, expect, it } from "vitest";

import { comparisons, matchIdentity, topStats } from "./your-match";
import type { Player } from "./types";

function make(name: string, kills: number, metrics: Record<string, number>): Player {
  return {
    steam_id: name,
    label: `P${name}`,
    name,
    team: "a",
    rounds_played: 20,
    kills,
    deaths: 10,
    assists: 3,
    adr: kills * 5,
    kast_pct: 0.7,
    hs_pct: 0.4,
    impact: metrics.impact ?? null,
    aim_score: metrics.aim_score ?? null,
    metrics: {
      all: Object.fromEntries(Object.entries(metrics).map(([key, value]) => [key, [value, null, null]])),
    },
  };
}

const you = make("you", 30, { impact: 4.2, aim_score: 80, utility_score: 60, positioning_score: 70,
  clutch_rating: 0.4, opening_rating: 0.3, hltv_rating: 1.4, adr: 150 });
const mate = make("mate", 12, { impact: 1.1, aim_score: 65, utility_score: 40, positioning_score: 55,
  clutch_rating: -0.1, opening_rating: 0.0, hltv_rating: 0.9, adr: 70 });

describe("topStats", () => {
  it("marks the lobby best and returns five rows", () => {
    const rows = topStats(you, [you, mate]);
    expect(rows).toHaveLength(5);
    expect(rows[0].id).toBe("impact");
    expect(rows[0].matchBest).toBe(true);
    expect(rows[0].formatted).toBe("+4.20");
    expect(rows.every((row) => row.category)).toBe(true);
  });

  it("does not call it a match best when nobody else has a value", () => {
    const rows = topStats(you, [you]);
    expect(rows.every((row) => row.matchBest === false)).toBe(true);
  });
});

describe("matchIdentity", () => {
  it("calls the top impact player the carry", () => {
    expect(matchIdentity(you, [you, mate]).title).toBe("The Carry");
  });

  it("uses the first matching rule, deterministically", () => {
    const closer = make("closer", 5, { impact: 0.5, clutch_rating: 0.6, opening_rating: 0.0 });
    const other = make("other", 20, { impact: 2.0, clutch_rating: 0.0 });
    expect(matchIdentity(closer, [closer, other]).title).toBe("The Closer");
    const anchor = make("anchor", 3, { impact: 0.2, positioning_score: 90 });
    const second = make("second", 4, { impact: 0.3, positioning_score: 40 });
    expect(matchIdentity(anchor, [anchor, second]).title).toBe("The Anchor");
    const support = make("support", 1, { impact: -0.2 });
    const board = [support, ...Array.from({ length: 5 }, (_, index) =>
      make(`p${index}`, 10, { impact: 1 + index }))];
    expect(matchIdentity(support, board).title).toBe("The Support");
  });

  it("always explains itself", () => {
    expect(matchIdentity(you, [you, mate]).reason.length).toBeGreaterThan(3);
  });
});

describe("comparisons", () => {
  it("puts this match next to the average, never a fake number", () => {
    const rows = comparisons(you, { impact: 2.1, aim_score: 75, kills: 20 }, 4);
    const impact = rows.find((row) => row.id === "impact")!;
    expect(impact.formatted).toBe("+4.20");
    expect(impact.averageText).toBe("+2.10");
    const utility = rows.find((row) => row.id === "utility_score")!;
    expect(utility.averageText).toBe("–");
    // kills is a cross-match SUM: 20 over 4 matches is 5 per match, never "600 vs 20" (R206)
    const kills = rows.find((row) => row.id === "kills")!;
    expect(kills.average).toBe(5);
  });
});
