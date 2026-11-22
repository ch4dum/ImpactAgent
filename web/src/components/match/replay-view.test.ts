import { describe, expect, it } from "vitest";

import { feedName, shortName } from "./replay-view";

describe("shortName", () => {
  it("uses the first word of a normal name", () => {
    expect(shortName({ name: "PeterGooners", label: "P8" })).toBe("PeterGoon…");
    expect(shortName({ name: "Boon ryw", label: "P5" })).toBe("Boon");
    expect(shortName({ name: "yyh", label: "P1" })).toBe("yyh");
  });

  it("keeps the label for a redacted player (all are named Player N)", () => {
    expect(shortName({ name: "Player 3", label: "P3" })).toBe("P3");
    expect(shortName({ name: "Player", label: "P7" })).toBe("P7");
    expect(shortName({ name: "", label: "P9" })).toBe("P9");
  });

  it("cuts long Thai names on characters, not bytes", () => {
    const short = shortName({ name: "ผู้เล่นชื่อยาวมาก", label: "P2" });
    expect([...short]).toHaveLength(10);
    expect(short.endsWith("…")).toBe(true);
  });
});

describe("feedName", () => {
  it("shows the name of a normal player and the label of a redacted one", () => {
    expect(feedName({ name: "yyh", label: "P1", redacted: false })).toBe("yyh");
    // "Player 7" would collide with another match's P7; the in-match label is unambiguous
    expect(feedName({ name: "Player 7", label: "P7", redacted: true })).toBe("P7");
  });
});
