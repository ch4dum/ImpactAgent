"use client";

import { useMemo, useState } from "react";

import { formatMetric } from "@/lib/metrics";
import type { PlayerRow } from "@/lib/match";
import { teamName } from "@/lib/format";
import type { RegistryMetric } from "@/lib/types";

type Props = {
  rows: PlayerRow[];
  registry: RegistryMetric[];
  winner: "a" | "b" | "draw";
  onSelect?: (key: string) => void;
};

const TABS = [
  { id: "general", label: "General" },
  { id: "aim", label: "Aim" },
  { id: "utility", label: "Utility" },
  { id: "trades", label: "Trades" },
  { id: "opening", label: "Opening Duels" },
  { id: "clutch", label: "Clutches" },
] as const;
type TabId = (typeof TABS)[number]["id"];

/** Which registry metrics belong to each sub-tab (the registry has no trades/opening category). */
export function metricIds(tab: TabId, registry: RegistryMetric[]): string[] {
  const byCategory = (category: string) =>
    registry.filter((metric) => metric.category === category).map((metric) => metric.id);
  const all = registry.map((metric) => metric.id);
  if (tab === "trades") {
    // trade metrics live under `positioning` in registry.yaml; `opening_traded_pct` is opening
    return all.filter((id) => (id.startsWith("trade") || id.startsWith("traded"))
      && !id.startsWith("opening"));
  }
  if (tab === "opening") return all.filter((id) => id.startsWith("opening"));
  if (tab === "clutch") return all.filter((id) => id.startsWith("clutch"));
  return byCategory(tab);
}

function tone(value: number | null, min: number, max: number, higher: boolean): string {
  if (value === null || max <= min) return "text-muted";
  const ratio = (value - min) / (max - min);
  const good = higher ? ratio : 1 - ratio;
  if (good >= 0.67) return "text-good";
  if (good >= 0.33) return "text-[#ffd166]";
  return "text-bad";
}

/** Details (§B4): the full metric tables per group, two teams, best value starred, colour-scaled. */
export function DetailsView({ rows, registry, winner, onSelect }: Props) {
  const [tab, setTab] = useState<TabId>("general");
  const byId = useMemo(() => new Map(registry.map((metric) => [metric.id, metric])), [registry]);
  const ids = useMemo(() => metricIds(tab, registry), [tab, registry]);

  const columns = ids.map((id) => {
    const meta = byId.get(id);
    const values = rows
      .map((row) => ({ key: row.key, value: row.player.metrics.all?.[id]?.[0] ?? null }))
      .filter((entry): entry is { key: string; value: number } => typeof entry.value === "number");
    const min = values.length ? Math.min(...values.map((entry) => entry.value)) : 0;
    const max = values.length ? Math.max(...values.map((entry) => entry.value)) : 0;
    const higher = meta?.direction !== "lower_better";
    const best = values.length
      ? (higher ? values.reduce((a, b) => (b.value > a.value ? b : a))
        : values.reduce((a, b) => (b.value < a.value ? b : a))).key
      : null;
    return { id, meta, min, max, higher, best };
  });

  return (
    <div>
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-3">
        <h2 className="display text-[26px] text-ink sm:text-[30px]">Match details</h2>
        <p className="text-[11px] text-dim">every metric of the registry, per team · ★ best in the column</p>
      </div>
      <div className="mt-3 flex flex-wrap gap-4">
        {TABS.map((item) => (
          <button key={item.id} type="button" onClick={() => setTab(item.id)}
            aria-current={tab === item.id ? "page" : undefined}
            className={`-mb-px border-b-2 pb-1.5 text-[12px] transition-colors ${
              tab === item.id ? "border-signal text-ink" : "border-transparent text-muted hover:text-ink"}`}>
            {item.label}
          </button>
        ))}
      </div>

      {columns.length === 0 ? (
        <p className="mt-5 text-[13px] text-muted">No metrics in this group for this match.</p>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[720px] border-collapse text-left">
            <thead>
              <tr className="text-[10px] text-dim">
                <th className="pb-2 pr-3 font-normal">Player</th>
                {columns.map((column) => (
                  <th key={column.id} className="px-1.5 pb-2 text-right font-normal"
                    title={column.meta?.label ?? column.id}>
                    {column.meta?.label ?? column.id}
                  </th>
                ))}
              </tr>
            </thead>
            {(["a", "b"] as const).map((team) => (
              <tbody key={team}>
                <tr>
                  <th colSpan={columns.length + 1} className="border-t border-line-strong py-2 text-left">
                    <span className="flex items-baseline gap-2">
                      <span className="text-[12px] font-semibold text-ink">{teamName(team)}</span>
                      {winner === "a" || winner === "b" ? (
                        <span className={`text-[10px] ${winner === team ? "text-good" : "text-bad"}`}>
                          {winner === team ? "WIN" : "LOSS"}
                        </span>
                      ) : (
                        <span className="text-[10px] text-dim">DRAW</span>
                      )}
                    </span>
                  </th>
                </tr>
                {rows.filter((row) => row.player.team === team).map((row) => (
                  <tr key={row.key} className="border-t border-line/60 text-[12px] hover:bg-white/[0.03]"
                    onClick={() => onSelect?.(row.key)}>
                    <td className="py-1.5 pr-3 truncate text-muted">{row.player.name}</td>
                    {columns.map((column) => {
                      const value = row.player.metrics.all?.[column.id]?.[0] ?? null;
                      return (
                        <td key={column.id}
                          className={`num px-1.5 py-1.5 text-right ${tone(value, column.min, column.max, column.higher)}`}
                          title={`${column.meta?.label ?? column.id}${column.meta?.status === "calibrating" ? " (estimate)" : ""}`}>
                          {formatMetric(column.meta, value)}
                          {value !== null && column.best === row.key ? (
                            <span className="ml-0.5 text-[9px]" style={{ color: "#ffd166" }}>★</span>
                          ) : null}
                          {value !== null && column.meta?.status === "calibrating" ? (
                            <span className="ml-0.5 text-[8px] text-dim">~</span>
                          ) : null}
                        </td>
                      );
                    })}
                  </tr>
                ))}
                <tr aria-hidden><td colSpan={columns.length + 1} className="h-2" /></tr>
              </tbody>
            ))}
          </table>
        </div>
      )}
      <p className="mt-3 text-[10px] text-dim">
        ~ = our own estimate (registry status calibrating). Values are per match; the registry unit
        and direction decide the colour, never a cross-match average.
      </p>
    </div>
  );
}
