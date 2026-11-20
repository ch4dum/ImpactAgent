import { describe, expect, it } from "vitest";

import { pickRow, playerRows } from "./match";
import type { Player } from "./types";

function player(steamId: string | null, name: string, team: "a" | "b" = "a"): Player {
  return {
    steam_id: steamId,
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
