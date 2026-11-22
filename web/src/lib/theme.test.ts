import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { alpha, contrastRatio, PALETTE, withOpacity } from "./theme";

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

describe("tokens (ก้อน 0)", () => {
  const css = readFileSync(join(__dirname, "..", "app", "globals.css"), "utf8");

  function token(name: string): string {
    const hit = new RegExp(`${name}:\\s*(#[0-9a-fA-F]{6})`).exec(css);
    if (!hit) throw new Error(`token ${name} missing from globals.css`);
    return hit[1].toLowerCase();
  }

  it("the primary hue is purple #8B5CF6, not orange", () => {
    expect(token("--color-signal")).toBe("#8b5cf6");
    expect(css).not.toMatch(/#ff5a1f/i);
    // orange is reserved for the T side
    expect(token("--color-terror")).toMatch(/^#(ff|f[0-9a-f])/);
  });

  it("hover / active / focus are their own tokens", () => {
    for (const name of ["--color-signal-hover", "--color-signal-active", "--color-focus"]) {
      expect(token(name)).toMatch(/^#[0-9a-f]{6}$/);
    }
    expect(token("--color-signal-hover")).not.toBe(token("--color-signal"));
    expect(token("--color-focus")).not.toBe(token("--color-signal"));
  });

  it("every text colour clears WCAG AA (4.5:1) on the paper", () => {
    const paper = token("--color-paper");
    for (const name of ["--color-ink", "--color-muted", "--color-dim", "--color-signal",
                        "--color-ct", "--color-terror", "--color-good", "--color-bad",
                        "--color-warn"]) {
      expect(contrastRatio(token(name), paper), name).toBeGreaterThanOrEqual(4.5);
    }
    // a filled primary button carries a white label
    expect(contrastRatio("#ffffff", token("--color-signal-strong"))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio("#ffffff", token("--color-signal-hover"))).toBeGreaterThanOrEqual(4.5);
    // the focus ring is a graphic: 3:1 is the WCAG 2.4.11 minimum
    expect(contrastRatio(token("--color-focus"), paper)).toBeGreaterThanOrEqual(3);
  });

  it("keeps the fallbacks in theme.ts in step with globals.css", () => {
    expect(PALETTE["--color-signal"]).toBe(token("--color-signal"));
    expect(PALETTE["--color-terror"]).toBe(token("--color-terror"));
    expect(PALETTE["--color-focus"]).toBe(token("--color-focus"));
  });
});
