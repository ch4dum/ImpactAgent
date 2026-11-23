import { describe, expect, it } from "vitest";

import { numLabel, pctLabel, pickRow, playerRows } from "./match";
import type { Player } from "./types";

function player(steamId: string | null, name: string, team: "a" | "b" = "a"): Player {
  return {
    steam_id: steamId,
    label: null,
    name,
    team,
    rounds_played: 1,
    kills: 0,
    deaths: 0,
    assists: 0,
    adr: 0,
    kast_pct: 0,
    hs_pct: 0,
    impact: 0,
    aim_score: null,
    metrics: {},
  };
}

describe("playerRows / pickRow", () => {
  const players = [
    player(null, "Player 1"),
    player(null, "Player 2"),
    player("76561190000000001", "me"),
    player("76561190000000002", "other", "b"),
  ];

  it("gives redacted players unique keys instead of null", () => {
    const rows = playerRows(players);
    expect(rows.map((row) => row.key)).toEqual(["anon:0", "anon:1", "76561190000000001", "76561190000000002"]);
    expect(new Set(rows.map((row) => row.key)).size).toBe(rows.length);
  });

  it("defaults to the signed-in user's row, not the first redacted player", () => {
    const rows = playerRows(players);
    expect(pickRow(rows, null, "76561190000000001")?.player.name).toBe("me");
  });

  it("selects a redacted player by its key", () => {
    const rows = playerRows(players);
    expect(pickRow(rows, "anon:0", "76561190000000001")?.player.name).toBe("Player 1");
  });

  it("falls back to the first row when the key is unknown or the user is not a player", () => {
    const rows = playerRows(players);
    expect(pickRow(rows, "missing", null)?.player.name).toBe("Player 1");
    expect(pickRow(rows, null, "76561190000000999")?.player.name).toBe("Player 1");
    expect(pickRow([], null, null)).toBeNull();
  });
});

describe("numLabel / pctLabel", () => {
  it("shows a dash for null/undefined/NaN and formats numbers", () => {
    expect(numLabel(null)).toBe("–");
    expect(numLabel(undefined)).toBe("–");
    expect(numLabel(Number.NaN)).toBe("–");
    expect(numLabel(6.34)).toBe("6.3");
    expect(numLabel(6.34, 2)).toBe("6.34");
    expect(pctLabel(null)).toBe("–");
    expect(pctLabel(0.917, 1)).toBe("91.7%");
  });
});

describe("timeline kills (R212)", () => {
  it("drops post-match kills, sorts by tick and keeps the real is_team_kill flag", async () => {
    const { roundKills } = await import("@/lib/types");
    const payload = [
      { round_no: 24, tick: 900, attacker_id: "a", victim_id: "b", assister_id: null, weapon: "ak47",
        is_team_kill: false, post_match: false },
      { round_no: 24, tick: 500, attacker_id: "a", victim_id: "c", assister_id: null, weapon: "ak47",
        is_team_kill: true, post_match: false },
      { round_no: 24, tick: 1200, attacker_id: "b", victim_id: "a", assister_id: null, weapon: "awp",
        is_team_kill: false, post_match: true },
      { round_no: 23, tick: 100, attacker_id: "b", victim_id: "a", assister_id: null, weapon: "awp",
        is_team_kill: false, post_match: false },
    ];
    const shown = roundKills(payload, 24);
    expect(shown.map((kill) => kill.tick)).toEqual([500, 900]);
    expect(shown[0].is_team_kill).toBe(true);
  });
});

describe("scoreboard sort by team (R207)", () => {
  it("ratios are sum(num)/sum(den), nulls are skipped and the header direction wins", async () => {
    const { teamAggregate, teamOrder } = await import("./match");
    const row = (team: "a" | "b", adr: [number | null, number, number] | null, impact: number | null) => ({
      key: `${team}${Math.random()}`,
      player: { team, impact, metrics: { all: adr ? { adr } : {} } } as unknown as Player,
    });
    const rows = [row("a", [100, 2000, 20], 1), row("a", [50, 500, 10], null),
      row("b", [80, 1600, 20], -1), row("b", [80, 1600, 20], 3)];
    const value = (r: { player: Player }) => (r.player as unknown as { impact: number | null }).impact;
    expect(teamAggregate(rows, "a", "adr", value)).toBeCloseTo(2500 / 30);
    expect(teamAggregate(rows, "b", "adr", value)).toBeCloseTo(80);
    // impact has no num/den here: mean of the players that have one (a: 1, b: 1)
    expect(teamAggregate(rows, "a", "impact", value)).toBe(1);
    expect(teamOrder(83.3, 80, -1)).toEqual(["a", "b"]);   // ↓ largest first
    expect(teamOrder(83.3, 80, 1)).toEqual(["b", "a"]);    // ↑ smallest first
    expect(teamOrder(null, 80, -1)).toEqual(["b", "a"]);   // no value sorts last
  });
});
