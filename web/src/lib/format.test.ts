import { describe, expect, it } from "vitest";

import { countLabel } from "./format";

describe("countLabel", () => {
  it("handles zero, one and many with the right plural", () => {
    expect(countLabel(0, "match", "matches")).toBe("0 matches");
    expect(countLabel(1, "match", "matches")).toBe("1 match");
    expect(countLabel(3, "match", "matches")).toBe("3 matches");
  });

  it("defaults to adding an s for regular nouns", () => {
    expect(countLabel(1, "round")).toBe("1 round");
    expect(countLabel(2, "round")).toBe("2 rounds");
  });
});
