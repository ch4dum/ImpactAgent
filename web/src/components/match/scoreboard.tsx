"use client";

import { Settings } from "lucide-react";
import { useMemo, useState } from "react";

import { useTeamLabel } from "@/components/team-names";
import { formatMetric } from "@/lib/metrics";
import type { PlayerRow } from "@/lib/match";
import type { RegistryMetric, Round } from "@/lib/types";

type Props = {
  rows: PlayerRow[];
  rounds: Round[];
  winner: "a" | "b" | "draw";
  activeKey: string | null;
  youSteam: string | null;
  onSelect: (key: string) => void;
  registry: RegistryMetric[];
};

/** The Leetify-style scoreboard's default columns (sitemap §2 "Overview"), in this order. */
export const DEFAULT_COLUMNS = ["impact", "rws", "hltv_rating", "kd", "adr", "aim_score",
  "utility_score"];

/** The names the brief asks for; the registry label is only a fallback. */
const COLUMN_LABEL: Record<string, string> = {
  impact: "Rating",
  rws: "Personal Performance",
  hltv_rating: "HLTV Rating",
  kd: "K/D",
  adr: "ADR",
  aim_score: "Aim",
  utility_score: "Utility",
};
const COLUMN_TITLE: Record<string, string> = {
  impact: "Our rating: win-probability points added per round (our own model, not Leetify's formula)",
  rws: "Round win shares: our per-round personal-performance measure. Leetify's Personal Performance has no public formula and is not copied",
  hltv_rating: "HLTV Rating 1.0 (public formula)",
  kd: "Kills / deaths",
  adr: "Damage per round",
  aim_score: "Aim score 0–100 for this match (registry aim_score)",
  utility_score: "Utility score 0–100 for this match (registry utility_score)",
};

type Column = {
  id: string;
  label: string;
  title: string;
  higher: boolean;
  value: (row: PlayerRow) => number | null;
};

function columnOf(id: string, registry: RegistryMetric[]): Column {
  const meta = registry.find((metric) => metric.id === id);
  return {
    id,
    label: COLUMN_LABEL[id] ?? meta?.label ?? id,
    title: COLUMN_TITLE[id] ?? meta?.label ?? id,
    higher: meta?.direction !== "lower_better",
    value: (row) => {
      // the API computes the aim score for every player; the metric jsonb only has it on
      // matches ingested after it became a pipeline metric
      if (id === "aim_score") {
        const score = row.player.aim_score;
        if (typeof score === "number") return score;
      }
      const value = row.player.metrics.all?.[id]?.[0];
      return typeof value === "number" ? value : null;
    },
  };
}

function startingSide(rounds: Round[], team: "a" | "b"): "CT" | "T" | null {
  const first = rounds[0];
  if (!first?.ct_team) return null;
  return first.ct_team === team ? "CT" : "T";
}

/** green / yellow / red against the column's own range (never an absolute scale). */
function tone(value: number | null, min: number, max: number, higher: boolean): string {
  if (value === null || max <= min) return "text-muted";
  const ratio = (value - min) / (max - min);
  const good = higher ? ratio : 1 - ratio;
  if (good >= 0.67) return "text-good";
  if (good >= 0.33) return "text-warn";
  return "text-bad";
}

/**
 * The scoreboard, Leetify-style: two team blocks, ⚙ a column chooser per team (every registry
 * metric), a sort that compares players individually or orders the two team blocks by their total,
 * a star on the best value of every column and a colour scale per column.
 */
export function Scoreboard({ rows, rounds, winner, activeKey, youSteam, onSelect, registry }: Props) {
  const label = useTeamLabel();
  const [sort, setSort] = useState<{ id: string; dir: 1 | -1 }>({ id: "impact", dir: -1 });
  const [sortMode, setSortMode] = useState<"individual" | "by-team">("individual");
  const [cols, setCols] = useState<Record<"a" | "b", string[]>>({
    a: DEFAULT_COLUMNS, b: DEFAULT_COLUMNS,
  });

  const columns = useMemo(() => Object.fromEntries((["a", "b"] as const).map((team) => [
    team, cols[team].map((id) => columnOf(id, registry))])),
    [cols, registry]) as Record<"a" | "b", Column[]>;

  const allColumns = useMemo(() => {
    const seen = new Map<string, Column>();
    for (const team of ["a", "b"] as const) {
      for (const column of columns[team]) seen.set(column.id, column);
    }
    return [...seen.values()];
  }, [columns]);
  const sortColumn = allColumns.find((column) => column.id === sort.id) ?? columns.a[0]
    ?? columnOf("impact", registry);

  const { stats, best } = useMemo(() => {
    const stats: Record<string, { min: number; max: number }> = {};
    const best: Record<string, string | null> = {};
    for (const column of allColumns) {
      const values = rows
        .map((row) => ({ key: row.key, value: column.value(row) }))
        .filter((entry): entry is { key: string; value: number } => entry.value !== null
          && entry.value !== undefined && Number.isFinite(entry.value));
      if (!values.length) {
        stats[column.id] = { min: 0, max: 0 };
        best[column.id] = null;
        continue;
      }
      stats[column.id] = {
        min: Math.min(...values.map((entry) => entry.value)),
        max: Math.max(...values.map((entry) => entry.value)),
      };
      best[column.id] = (column.higher
        ? values.reduce((a, b) => (b.value > a.value ? b : a))
        : values.reduce((a, b) => (b.value < a.value ? b : a))).key;
    }
    return { stats, best };
  }, [rows, allColumns]);

  const toggle = (column: Column) => {
    setSort((current) => current.id === column.id
      ? { id: current.id, dir: current.dir === 1 ? -1 : 1 }
      : { id: column.id, dir: column.higher ? -1 : 1 });
  };

  const toggleColumn = (team: "a" | "b", id: string) => {
    setCols((current) => {
      const list = current[team];
      const next = list.includes(id) ? list.filter((entry) => entry !== id) : [...list, id];
      return { ...current, [team]: next.length ? next : list };
    });
  };

  // "by team": the two blocks ordered by their *mean* of the sorted column, in the column's own
  // direction (a sum would favour the team that simply played more rounds; review R207)
  const teamMean = (team: "a" | "b") => {
    const values = rows.filter((row) => row.player.team === team)
      .map((row) => sortColumn.value(row))
      .filter((value): value is number => value !== null);
    return values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : 0;
  };
  const teams: ("a" | "b")[] = sortMode === "by-team"
    ? [...(["a", "b"] as const)].sort((left, right) =>
      (teamMean(right) - teamMean(left)) * (sortColumn.higher ? 1 : -1))
    : ["a", "b"];

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2">
        <p className="text-caption text-dim">★ best in the column · colour against this column&apos;s range</p>
        <div className="flex items-center border border-line" role="group" aria-label="Sort mode">
          {(["individual", "by-team"] as const).map((value) => (
            <button key={value} type="button" onClick={() => setSortMode(value)}
              aria-pressed={sortMode === value}
              className={`px-2.5 py-1 text-caption transition-colors ${sortMode === value
                ? "bg-white/[0.08] text-ink" : "text-dim hover:text-ink"}`}>
              {value === "individual" ? "Sort individually" : "Sort by team"}
            </button>
          ))}
        </div>
      </div>

      {teams.map((team) => {
        const teamRows = rows.filter((row) => row.player.team === team);
        const sorted = sortMode === "individual" ? [...teamRows].sort((a, b) => {
          const left = sortColumn.value(a);
          const right = sortColumn.value(b);
          if (left === null && right === null) return 0;
          if (left === null) return 1;
          if (right === null) return -1;
          return (left - right) * sort.dir;
        }) : teamRows;
        const side = startingSide(rounds, team);
        return (
          <section key={team} className="mt-3 first:mt-1">
            <div className="mb-1 flex flex-wrap items-baseline justify-between gap-2 border-t border-line-strong pt-2">
              <p className="flex flex-wrap items-baseline gap-2">
                <span className="text-body font-semibold text-ink">{label(team)}</span>
                {winner === "a" || winner === "b" ? (
                  <span className={`text-micro ${winner === team ? "text-good" : "text-bad"}`}>
                    {winner === team ? "WIN" : "LOSS"}
                  </span>
                ) : <span className="text-micro text-dim">DRAW</span>}
                {side ? <span className="text-caption text-dim">started {side}</span> : null}
                {sortMode === "by-team" ? (
                  <span className="text-micro text-dim">by {sortColumn.label}</span>
                ) : null}
              </p>
              <details className="relative">
                <summary className="flex cursor-pointer list-none items-center gap-1 text-caption text-dim hover:text-ink [&_summary::-webkit-details-marker]:hidden"
                  title={`Choose the columns of ${label(team)}`}>
                  <Settings size={12} /> columns
                </summary>
                <div className="absolute right-0 z-20 mt-2 max-h-80 w-60 overflow-y-auto border border-line bg-paper p-2">
                  {registry.map((metric) => (
                    <label key={`${team}-${metric.id}`}
                      className="flex items-center gap-2 px-1 py-0.5 text-caption text-muted hover:text-ink">
                      <input type="checkbox" checked={cols[team].includes(metric.id)}
                        onChange={() => toggleColumn(team, metric.id)} />
                      <span className="truncate">
                        {COLUMN_LABEL[metric.id] ?? metric.label}
                        {metric.status === "calibrating" ? <span className="text-dim"> ~</span> : null}
                      </span>
                    </label>
                  ))}
                </div>
              </details>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] border-collapse text-left">
                <thead>
                  <tr className="text-caption text-dim">
                    <th scope="col" className="pb-1 pr-3 text-left font-normal">Player</th>
                    {columns[team].map((column) => {
                      const active = sort.id === column.id;
                      return (
                        <th key={`${team}-${column.id}`} scope="col"
                          className="px-1.5 pb-1 text-right font-normal"
                          aria-sort={active ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
                          <button type="button" onClick={() => toggle(column)}
                            title={`Sort by ${column.title}`}
                            className={`inline-flex items-center gap-1 transition-colors hover:text-ink ${active ? "text-ink" : ""}`}>
                            {column.label}
                            <span aria-hidden className="text-micro">{active ? (sort.dir === 1 ? "↑" : "↓") : ""}</span>
                          </button>
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  {sorted.map((row) => {
                    const isYou = row.player.steam_id !== null && row.player.steam_id === youSteam;
                    const active = row.key === activeKey;
                    return (
                      <tr key={row.key} onClick={() => onSelect(row.key)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            onSelect(row.key);
                          }
                        }}
                        tabIndex={0}
                        aria-current={active ? "true" : undefined}
                        aria-label={`${row.player.name}, ${label(row.player.team)}`}
                        className={`cursor-pointer text-body transition-colors ${
                          active ? "bg-white/[0.055]" : "hover:bg-white/[0.03]"}`}>
                        <td className="relative py-1.5 pr-3">
                          {isYou ? <span className="absolute inset-y-0 left-0 w-[2px] bg-ink/50" aria-hidden /> : null}
                          <span className={`block truncate pl-2 ${isYou ? "text-ink" : "text-muted"}`}>
                            {row.player.name}
                            {isYou ? <span className="tag ml-2">you</span> : null}
                          </span>
                        </td>
                        {columns[team].map((column) => {
                          const value = column.value(row);
                          const range = stats[column.id];
                          const isBest = value !== null && best[column.id] === row.key;
                          const meta = registry.find((metric) => metric.id === column.id);
                          return (
                            <td key={`${row.key}-${column.id}`}
                              className={`num px-1.5 py-1.5 text-right ${tone(value, range.min, range.max, column.higher)}`}
                              title={`${column.title}${isBest ? " · best in this column" : ""}`}>
                              {formatMetric(meta, value)}
                              {isBest ? (
                                <span className="ml-0.5 text-micro" style={{ color: "var(--color-warn)" }}
                                  aria-label="best in this column">★</span>
                              ) : null}
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        );
      })}
      <p className="mt-2 text-caption text-dim sm:hidden">
        swipe a table · ⚙ chooses that team&apos;s columns · the star marks the best value
      </p>
    </div>
  );
}
