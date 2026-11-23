import { describe, expect, it } from "vitest";

import { playerRatings, ratingLabel, ratingText, signed } from "./ratings";
import type { Player } from "./types";

function player(metrics: Record<string, [number | null, number | null, number | null]>): Player {
  return {
    steam_id: "1",
    label: "P1",
    name: "tester",
    team: "a",
    rounds_played: 20,
    kills: 10,
    deaths: 10,
    assists: 2,
    adr: 80,
    kast_pct: 0.7,
    hs_pct: 0.4,
    impact: 1.2,
    aim_score: 72,
    metrics: { all: metrics },
  };
}

describe("playerRatings", () => {
  it("reads the five registry ids, in card order", () => {
    const ratings = playerRatings(player({
      utility_score: [61, null, null],
      positioning_score: [47, null, null],
      clutch_rating: [0.15, null, null],
      opening_rating: [-0.25, null, null],
    }));
    expect(ratings.map((r) => [r.id, r.value, r.kind])).toEqual([
      ["aim_score", 72, "score"],
      ["utility_score", 61, "score"],
      ["positioning_score", 47, "score"],
      ["clutch_rating", 0.15, "delta"],
      ["opening_rating", -0.25, "delta"],
    ]);
  });

  it("keeps a missing value with the reason instead of inventing one", () => {
    const ratings = playerRatings(player({}));
    const utility = ratings.find((r) => r.id === "utility_score");
    expect(utility?.value).toBeNull();
    expect(ratingText(utility!)).toBe("–");
    expect(ratingLabel(utility!)).toBe("not stored for this match");
  });

  it("falls back to the metric jsonb when the column is absent", () => {
    const p = { ...player({}), aim_score: undefined } as unknown as Player;
    expect(playerRatings({ ...p, metrics: { all: { aim_score: [81, null, null] } } })[0].value)
      .toBe(81);
    expect(playerRatings(null).every((r) => r.value === null)).toBe(true);
  });
});

describe("formatting", () => {
  it("signs a delta with a real minus", () => {
    expect(signed(0.25, 2)).toBe("+0.25");
    expect(signed(-0.25, 2)).toBe("−0.25");
    expect(signed(0, 2)).toBe("0.00");
  });

  it("labels a score and a delta", () => {
    const [aim] = playerRatings(player({}));
    expect(ratingLabel({ ...aim, value: 85 })).toBe("great");
    expect(ratingLabel({ ...aim, value: 65 })).toBe("good");
    expect(ratingLabel({ ...aim, value: 45 })).toBe("average");
    expect(ratingLabel({ ...aim, value: 25 })).toBe("subpar");
    expect(ratingLabel({ ...aim, value: 5 })).toBe("poor");
    const delta = { ...aim, kind: "delta" as const };
    expect(ratingLabel({ ...delta, value: 0.8 })).toBe("strong");
    expect(ratingLabel({ ...delta, value: -0.8 })).toBe("costly");
    expect(ratingLabel({ ...delta, value: 0 })).toBe("neutral");
  });
});

describe("consistency gauge (R208)", () => {
  it("uses an absolute band for positive, negative and zero references", async () => {
    const { consistencyVerdict } = await import("@/lib/ratings");
    expect(consistencyVerdict(-0.05, -0.05).label).toBe("ON PAR");
    expect(consistencyVerdict(0, 0).label).toBe("ON PAR");
    expect(consistencyVerdict(0.03, 0).label).toBe("OVERPERFORMING");
    expect(consistencyVerdict(-0.08, -0.05).label).toBe("UNDERPERFORMING");
    expect(consistencyVerdict(0.06, 0.05).label).toBe("ON PAR");
    expect(consistencyVerdict(null, 0.1).label).toBe("no rounds");
  });
});

describe("cross-match rating cards (R209)", () => {
  it("each card says how many matches fed ITS mean", async () => {
    const { matchesCount, ratingLabel, ratingValuesFrom } = await import("@/lib/ratings");
    const body: Record<string, number | null> = { clutch_rating: 0.12, clutch_rating_matches: 2, utility_score: 64,
      utility_score_matches: 30, opening_rating: null, opening_rating_matches: 0 };
    const cards = ratingValuesFrom((id) => body[id] ?? null, (id) => matchesCount(body, id));
    const label = (id: string) => ratingLabel(cards.find((card) => card.id === id)!);
    expect(label("clutch_rating")).toBe("mean of 2 matches");
    expect(label("utility_score")).toBe("mean of 30 matches");
    expect(label("opening_rating")).toBe("no match with a value yet");
  });
});
