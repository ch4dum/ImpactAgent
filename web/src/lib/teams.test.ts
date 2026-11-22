import { describe, expect, it } from "vitest";

import { bestPlayerOf, isRealTeamName, otherTeam, teamLabel, teamLabels } from "./teams";

const players = [
  { team: "a" as const, name: "Chainnizy", rating: 1.42 },
  { team: "a" as const, name: "Suzy", rating: 0.91 },
  { team: "b" as const, name: "Wagga", rating: 1.18 },
  { team: "b" as const, name: "yyh", rating: 1.02 },
];

describe("team labels", () => {
  it("uses the real team name from the demo first", () => {
    expect(teamLabel("a", { teamNames: { a: "Falcons", b: "NAVI" }, players })).toBe("Falcons");
    expect(teamLabel("b", { teamNames: { a: "Falcons", b: "NAVI" }, players })).toBe("NAVI");
  });

  it("ignores a side label pretending to be a team name", () => {
    expect(isRealTeamName("CT")).toBe(false);
    expect(isRealTeamName("TERRORIST")).toBe(false);
    expect(isRealTeamName("Team A")).toBe(false);
    expect(isRealTeamName("Falcons")).toBe(true);
    expect(teamLabel("a", { teamNames: { a: "TERRORIST" }, players })).toBe("Team Chainnizy");
  });

  it("calls them Your Team / Enemy Team for a player in the match", () => {
    const info = { players, yourTeam: "b" as const, teamNames: { a: "Falcons" } };
    expect(teamLabels(info)).toEqual({ a: "Falcons", b: "Your Team" });
    expect(teamLabels({ players, yourTeam: "a" as const })).toEqual({
      a: "Your Team", b: "Enemy Team",
    });
  });

  it("names an outsider's teams after their best player", () => {
    expect(teamLabels({ players })).toEqual({ a: "Team Chainnizy", b: "Team Wagga" });
    // rating, then impact, then kills
    expect(bestPlayerOf({ players: [{ team: "a", name: "x", impact: 4 },
      { team: "a", name: "y", impact: 9 }] }, "a")).toBe("y");
    expect(bestPlayerOf({ players: [{ team: "a", name: "x", kills: 30 },
      { team: "a", name: "y", kills: 9 }] }, "a")).toBe("x");
  });

  it("never falls back to Team A / Team B", () => {
    expect(teamLabel("a", {})).toBe("Team");
    expect(teamLabel("b", { players: [] })).toBe("Team");
    expect(otherTeam("a")).toBe("b");
  });
});
