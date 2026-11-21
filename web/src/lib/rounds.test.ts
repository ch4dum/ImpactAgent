import { describe, expect, it } from "vitest";

import { citedRounds, roundFromToken, splitRoundRefs } from "./rounds";

describe("citedRounds", () => {
  it("finds English and Thai round references", () => {
    expect(citedRounds("You died in round 6 at second 34, then round 9.")).toEqual([6, 9]);
    expect(citedRounds("รอบ 9 กับรอบ 14 แย่สุด")).toEqual([9, 14]);
  });

  it("does not turn 'around 30 seconds' into a round link", () => {
    expect(citedRounds("You held around 30 seconds and then lost.")).toEqual([]);
  });

  it("drops numbers outside the match (1..rounds_played)", () => {
    expect(citedRounds("round 30 and round 99", 24)).toEqual([]);
    expect(citedRounds("round 30 and round 9", 24)).toEqual([9]);
  });

  it("de-duplicates and sorts", () => {
    expect(citedRounds("round 9, round 5, round 9")).toEqual([5, 9]);
  });
});

describe("roundFromToken / splitRoundRefs", () => {
  it("only turns a round token into a link inside the match", () => {
    expect(roundFromToken("round 9", 24)).toBe(9);
    expect(roundFromToken("รอบ 14", 24)).toBe(14);
    expect(roundFromToken("around 9", 24)).toBeNull();
    expect(roundFromToken("round 30", 24)).toBeNull();
    expect(roundFromToken("round nine", 24)).toBeNull();
  });

  it("keeps the text around the reference", () => {
    expect(splitRoundRefs("died in round 6, at Jungle")).toEqual([
      "died in ",
      "round 6",
      ", at Jungle",
    ]);
  });
});
