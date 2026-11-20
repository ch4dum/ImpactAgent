import { describe, expect, it } from "vitest";

import { formatMetric, metricGroups } from "./metrics";
import type { RegistryMetric } from "./types";

const pct: RegistryMetric = { id: "kast", label: "KAST", unit: "pct", format: "0%", category: "general" };
const impact: RegistryMetric = { id: "impact", label: "Impact", unit: "pp", format: "+0.0", category: "rating" };
const adr: RegistryMetric = { id: "adr", label: "ADR", unit: "hp", format: "0", category: "general" };
const usd: RegistryMetric = { id: "utility_lost", label: "Utility Value Lost on Death", unit: "$", format: "$0", category: "utility" };
const ttd: RegistryMetric = { id: "ttd_ms", label: "Seen-to-Damage", unit: "ms", format: "0", category: "aim" };

describe("formatMetric", () => {
  it("formats percentages from a fraction", () => {
    expect(formatMetric(pct, 0.917)).toBe("92%");
    expect(formatMetric(pct, 0.75)).toBe("75%");
  });

  it("keeps the sign of impact points", () => {
    expect(formatMetric(impact, 6.3)).toBe("+6.3");
    expect(formatMetric(impact, -3.2)).toBe("-3.2");
  });

  it("formats dollars, milliseconds and plain numbers", () => {
    expect(formatMetric(usd, 3287)).toBe("$3,287");
    expect(formatMetric(ttd, 464)).toBe("464 ms");
    expect(formatMetric(adr, 105.6)).toBe("106");
  });

  it("shows a dash instead of a fake zero", () => {
    expect(formatMetric(pct, null)).toBe("–");
    expect(formatMetric(undefined, 1.5)).toBe("1.50");
  });
});

describe("metricGroups", () => {
  it("groups by registry category and keeps unknown ids", () => {
    const groups = metricGroups([pct, impact, adr], {
      kast: [0.75, 1, 1],
      impact: [6.3, 1, 1],
      adr: [105.6, 1, 1],
      unknown_metric: [1, 1, 1],
    });
    expect(groups.map((group) => group.category)).toEqual(["rating", "general", "other"]);
    expect(groups[0].rows.map((row) => row.meta.label)).toEqual(["Impact"]);
    expect(groups[1].rows.map((row) => row.meta.label)).toEqual(["ADR", "KAST"]);
    expect(groups[2].rows[0].meta.id).toBe("unknown_metric");
  });

  it("is empty without metrics", () => {
    expect(metricGroups([pct], undefined)).toEqual([]);
  });
});
