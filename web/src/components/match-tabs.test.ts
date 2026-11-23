import { describe, expect, it } from "vitest";

import { MATCH_TABS, resolveTab } from "@/components/match-view";

describe("match tab deep links (R211)", () => {
  const ids = MATCH_TABS.map((tab) => tab.id);
  it("old links keep working", () => {
    expect(resolveTab("impact", ids, "overview")).toBe("rating-breakdown");
    expect(resolveTab("2d-replay", ids, "overview")).toBe("replay");
    expect(resolveTab("replay", ids, "overview")).toBe("replay");
  });
  it("an unknown or unavailable tab falls back", () => {
    expect(resolveTab("nope", ids, "overview")).toBe("overview");
    expect(resolveTab(null, ids, "your-match")).toBe("your-match");
    expect(resolveTab("your-match", ids.filter((id) => id !== "your-match"), "overview")).toBe("overview");
  });
});
