"use client";

import { useMemo, useState } from "react";

import { kdRatio, numLabel, pctLabel, type PlayerRow } from "@/lib/match";
import { teamName } from "@/lib/format";
import type { Round } from "@/lib/types";

type Props = {
  rows: PlayerRow[];
  rounds: Round[];
  winner: "a" | "b" | "draw";
  activeKey: string | null;
  youSteam: string | null;
  onSelect: (key: string) => void;
};

type Column = {
  id: string;
  label: string;
  title: string;
  higher: boolean;
  value: (row: PlayerRow) => number | null;
  format: (value: number | null) => string;
};

const WARN = "#ffd166";

function ratingOf(row: PlayerRow): number | null {
  const value = row.player.metrics.all?.hltv_rating?.[0];
  return typeof value === "number" ? value : null;
}

function startingSide(rounds: Round[], team: "a" | "b"): "CT" | "T" | null {
  const first = rounds[0];
  if (!first?.ct_team) return null;
  return first.ct_team === team ? "CT" : "T";
}

const COLUMNS: Column[] = [
  { id: "kills", label: "K", title: "Kills", higher: true, value: (row) => row.player.kills,
    format: (value) => (value === null ? "–" : String(value)) },
  { id: "deaths", label: "D", title: "Deaths", higher: false, value: (row) => row.player.deaths,
    format: (value) => (value === null ? "–" : String(value)) },
  { id: "assists", label: "A", title: "Assists", higher: true, value: (row) => row.player.assists,
    format: (value) => (value === null ? "–" : String(value)) },
  { id: "kd", label: "K/D", title: "Kill / death", higher: true,
    value: (row) => kdRatio(row.player.kills, row.player.deaths),
    format: (value) => numLabel(value, 2) },
  { id: "adr", label: "ADR", title: "Damage per round", higher: true,
    value: (row) => row.player.adr, format: (value) => numLabel(value, 0) },
  { id: "kast", label: "KAST", title: "Rounds with a kill, assist, survival or trade", higher: true,
    value: (row) => row.player.kast_pct, format: (value) => pctLabel(value, 0) },
  { id: "hs", label: "HS", title: "Headshot kill share", higher: true,
    value: (row) => row.player.hs_pct, format: (value) => pctLabel(value, 0) },
  { id: "rating", label: "Rating", title: "Rating 1.0", higher: true, value: ratingOf,
    format: (value) => numLabel(value, 2) },
  { id: "impact", label: "Impact", title: "Win-probability points added per round", higher: true,
    value: (row) => row.player.impact, format: (value) => (value === null ? "–" : value.toFixed(1)) },
  { id: "aim", label: "Aim", title: "Aim score 0–100 for this match (our formula)", higher: true,
    value: (row) => row.player.aim_score,
    format: (value) => (value === null ? "–" : value.toFixed(0)) },
];

/** green / yellow / red against the column's own range (never an absolute scale). */
function tone(value: number | null, min: number, max: number, higher: boolean): string {
  if (value === null || max <= min) return "text-muted";
  const ratio = (value - min) / (max - min);
  const good = higher ? ratio : 1 - ratio;
  if (good >= 0.67) return "text-good";
  if (good >= 0.33) return "text-[#ffd166]";
  return "text-bad";
}

/**
 * The scoreboard, Leetify-style: two team blocks, a star on the best value of every column, a
 * colour scale per column and sortable headers. Separate teams, not a line between every player.
 */
export function Scoreboard({ rows, rounds, winner, activeKey, youSteam, onSelect }: Props) {
  const [sort, setSort] = useState<{ id: string; dir: 1 | -1 }>({ id: "rating", dir: -1 });
  const teams: ("a" | "b")[] = ["a", "b"];

  const { stats, best } = useMemo(() => {
    const stats: Record<string, { min: number; max: number }> = {};
    const best: Record<string, string | null> = {};
    for (const column of COLUMNS) {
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
      const winner = column.higher
        ? values.reduce((a, b) => (b.value > a.value ? b : a))
        : values.reduce((a, b) => (b.value < a.value ? b : a));
      best[column.id] = winner.key;
    }
    return { stats, best };
  }, [rows]);

  const sortColumn = COLUMNS.find((column) => column.id === sort.id) ?? COLUMNS[7];

  const sorted = useMemo(() => {
    const copy = [...rows];
    copy.sort((a, b) => {
      const left = sortColumn.value(a);
      const right = sortColumn.value(b);
      if (left === null && right === null) return 0;
      if (left === null) return 1;
      if (right === null) return -1;
      return (left - right) * sort.dir;
    });
    return copy;
  }, [rows, sortColumn, sort.dir]);

  const toggle = (column: Column) => {
    setSort((current) => current.id === column.id
      ? { id: current.id, dir: current.dir === 1 ? -1 : 1 }
      : { id: column.id, dir: column.higher ? -1 : 1 });
  };

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[760px] border-collapse text-left">
        <thead>
          <tr className="text-[11px] text-dim">
            <th scope="col" className="pb-2 pr-3 text-left font-normal">Player</th>
            {COLUMNS.map((column) => {
              const active = sort.id === column.id;
              return (
                <th key={column.id} scope="col" className="px-1.5 pb-2 text-right font-normal"
                  aria-sort={active ? (sort.dir === 1 ? "ascending" : "descending") : "none"}>
                  <button type="button" onClick={() => toggle(column)} title={`Sort by ${column.title}`}
                    className={`inline-flex items-center gap-1 transition-colors hover:text-ink ${active ? "text-ink" : ""}`}>
                    {column.label}
                    <span aria-hidden className="text-[9px]">{active ? (sort.dir === 1 ? "↑" : "↓") : ""}</span>
                  </button>
                </th>
              );
            })}
          </tr>
        </thead>
        {teams.map((team) => {
          const side = startingSide(rounds, team);
          const teamRows = sorted.filter((row) => row.player.team === team);
          const won = winner === team;
          return (
            <tbody key={team}>
              <tr>
                <th colSpan={COLUMNS.length + 1} className="border-t border-line-strong py-2 text-left">
                  <span className="flex items-baseline gap-2">
                    <span className="text-[13px] font-semibold text-ink">{teamName(team)}</span>
                    {won !== null ? (
                      <span className={`text-[10px] ${won ? "text-good" : "text-bad"}`}>
                        {won ? "WIN" : "LOSS"}
                      </span>
                    ) : null}                    {side ? <span className="text-[11px] text-dim">started {side}</span> : null}
                  </span>
                </th>
              </tr>
              {teamRows.map((row) => {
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
                    aria-label={`${row.player.name}, ${teamName(row.player.team)}`}
                    className={`cursor-pointer text-[13px] transition-colors ${
                      active ? "bg-white/[0.055]" : "hover:bg-white/[0.03]"}`}>
                    <td className="relative py-2 pr-3">
                      {isYou ? <span className="absolute inset-y-0 left-0 w-[2px] bg-signal" aria-hidden /> : null}
                      <span className={`block truncate pl-2 ${isYou ? "text-ink" : "text-muted"}`}>
                        {row.player.name}
                        {isYou ? <span className="ml-2 text-[11px] text-signal">you</span> : null}
                      </span>
                    </td>
                    {COLUMNS.map((column) => {
                      const value = column.value(row);
                      const range = stats[column.id];
                      const isBest = value !== null && best[column.id] === row.key;
                      return (
                        <td key={column.id}
                          className={`num px-1.5 py-2 text-right ${tone(value, range.min, range.max, column.higher)}`}>
                          {column.format(value)}
                          {isBest ? <span className="ml-0.5 text-[9px]" style={{ color: WARN }} aria-label="best in this column">★</span> : null}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
              <tr aria-hidden>
                <td colSpan={COLUMNS.length + 1} className="h-3" />
              </tr>
            </tbody>
          );
        })}
      </table>
    </div>
  );
}
