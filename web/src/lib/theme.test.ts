import { describe, expect, it } from "vitest";

import { alpha, withOpacity } from "./theme";

describe("withOpacity", () => {
  it("accepts #rgb and #rgba", () => {
    expect(withOpacity("#fff", 0.5)).toBe("rgba(255, 255, 255, 0.5)");
    expect(withOpacity("#f3e", 1)).toBe("rgba(255, 51, 238, 1)");
    expect(withOpacity("#f3e8", 0.5)).toBe("rgba(255, 51, 238, 0.5)");
  });

  it("accepts #rrggbb and #rrggbbaa", () => {
    expect(withOpacity("#f3efe6", 0.25)).toBe("rgba(243, 239, 230, 0.25)");
    // the minifier turns rgba(...) into an 8-digit hex: the requested opacity must still win
    expect(withOpacity("#f3efe63d", 0.5)).toBe("rgba(243, 239, 230, 0.5)");
  });

  it("accepts rgb() and rgba()", () => {
    expect(withOpacity("rgb(10, 20, 30)", 0.4)).toBe("rgba(10, 20, 30, 0.4)");
    expect(withOpacity("rgba(243, 239, 230, 0.24)", 0.8)).toBe("rgba(243, 239, 230, 0.8)");
  });

  it("clamps the opacity and passes unknown values through", () => {
    expect(withOpacity("#f3efe6", 2)).toBe("rgba(243, 239, 230, 1)");
    expect(withOpacity("#f3efe6", -1)).toBe("rgba(243, 239, 230, 0)");
    expect(withOpacity("var(--color-ink)", 0.5)).toBe("var(--color-ink)");
  });
});

describe("alpha", () => {
  it("uses the fallback token values when there is no stylesheet", () => {
    // alpha() is called from canvas code; the fallback keeps tests (no document) working
    expect(alpha("--color-ink", 0.5)).toBe("rgba(243, 239, 230, 0.5)");
    expect(alpha("--color-line-strong", 0.5)).toBe("rgba(243, 239, 230, 0.5)");
  });
});
