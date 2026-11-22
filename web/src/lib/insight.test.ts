import { describe, expect, it } from "vitest";

import { pickInsightPlayer } from "./insight";
import type { FindingsResponse, PlayerFindings } from "./types";

function player(overrides: Partial<PlayerFindings> & Pick<PlayerFindings, "label" | "name" | "team">): PlayerFindings {
  return {
    redacted: false,
    findings: [],
    suggestions: [],
    partial: false,
    ...overrides,
  };
}

const players: Record<string, PlayerFindings> = {
  P1: player({ label: "P1", name: "yyh", team: "a" }),
  P2: player({ label: "P2", name: "ch4dum", team: "a" }),
  P6: player({ label: "P6", name: "W", team: "b" }),
  P7: player({ label: "P7", name: "Player 7", team: "b", redacted: true }),
};
const body: FindingsResponse = { players, mvp: "P1", you: "P2" };

describe("pickInsightPlayer", () => {
  it("uses the session player for the signed-in user", () => {
    expect(pickInsightPlayer(body, { me: true, playerName: null, team: null })?.label).toBe("P2");
  });

  it("follows the viewed player and side, not the viewer", () => {
    expect(pickInsightPlayer(body, { me: false, playerName: "W", team: "b" })?.label).toBe("P6");
    expect(pickInsightPlayer(body, { me: false, playerName: "yyh", team: "a" })?.label).toBe("P1");
  });

  it("normalizes NFKC names (the API cleans findings names)", () => {
    const full = { ...body, players: { P3: player({ label: "P3", name: "ｃｈ４ｄｕｍ", team: "a" }) } };
    expect(pickInsightPlayer(full, { me: false, playerName: "ch4dum", team: "a" })?.label).toBe("P3");
  });

  it("never guesses when two players share a name", () => {
    const twins = {
      ...body,
      players: {
        P4: player({ label: "P4", name: "Alex", team: "a" }),
        P8: player({ label: "P8", name: "Alex", team: "b" }),
      },
    };
    expect(pickInsightPlayer(twins, { me: false, playerName: "Alex", team: null })).toBeNull();
    expect(pickInsightPlayer(twins, { me: false, playerName: "Alex", team: "a" })?.label).toBe("P4");
  });

  it("returns null without a target name", () => {
    expect(pickInsightPlayer(body, { me: false, playerName: null, team: "a" })).toBeNull();
  });
});
