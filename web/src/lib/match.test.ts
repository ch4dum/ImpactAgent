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
