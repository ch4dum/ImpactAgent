import { describe, expect, it } from "vitest";

import { metricIds } from "./details-view";
import type { RegistryMetric } from "@/lib/types";

const metrics: RegistryMetric[] = [
  { id: "kills", label: "Kills", category: "general" },
  { id: "trade_kills_succeed", label: "Trades won", category: "positioning" },
  { id: "traded_deaths_succeed", label: "Deaths traded", category: "positioning" },
  { id: "opening_success_pct", label: "Opening duels won", category: "positioning" },
  { id: "opening_traded_pct", label: "Opening deaths traded", category: "positioning" },
  { id: "clutches_won", label: "Clutches won", category: "general" },
  { id: "accuracy_all", label: "Hit rate", category: "aim" },
  { id: "he_damage_enemies", label: "HE damage", category: "utility" },
];

describe("details sub-tab metrics", () => {
  it("reads the trade and opening metrics from where the registry puts them", () => {
    // the registry keeps these under `positioning`, not `general` (review R166)
    expect(metricIds("trades", metrics)).toEqual(["trade_kills_succeed", "traded_deaths_succeed"]);
    expect(metricIds("opening", metrics)).toEqual(["opening_success_pct", "opening_traded_pct"]);
    expect(metricIds("clutch", metrics)).toEqual(["clutches_won"]);
  });

  it("keeps the plain categories and returns no duplicates", () => {
    for (const tab of ["general", "aim", "utility"] as const) {
      const ids = metricIds(tab, metrics);
      expect(ids.length).toBe(new Set(ids).size);
      expect(ids.every((id) => metrics.find((metric) => metric.id === id)?.category === tab)).toBe(true);
    }
  });

  it("is empty when the match has no such metrics", () => {
    expect(metricIds("trades", [])).toEqual([]);
    expect(metricIds("opening", [])).toEqual([]);
  });
});
