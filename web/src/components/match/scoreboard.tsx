"use client";

import { ArrowUpDown } from "lucide-react";
import { useMemo, useState } from "react";

import { kdRatio, pctLabel } from "@/lib/match";
import type { Player } from "@/lib/types";

type SortKey = "kills" | "adr" | "impact" | "kd";

const COLUMNS: { key: SortKey | null; label: string; title?: string }[] = [
  { key: null, label: "Player" },
  { key: "kills", label: "K" },
  { key: null, label: "D" },
  { key: null, label: "A" },
  { key: "adr", label: "ADR" },
  { key: null, label: "KAST" },
  { key: null, label: "HS" },
  { key: "impact", label: "IMP", title: "Impact in win-probability points" },
  { key: "kd", label: "K/D" },
];

type Props = {
  players: Player[];
  activeSteam: string | null;
  youSteam: string | null;
  onSelect: (steam: string | null) => void;
};

export function Scoreboard({ players, activeSteam, youSteam, onSelect }: Props) {
  const [sort, setSort] = useState<SortKey>("kills");
  const teams = useMemo(() => {
    const value = (player: Player): number => {
      if (sort === "adr") return player.adr ?? 0;
      if (sort === "impact") return player.impact ?? 0;
      if (sort === "kd") return kdRatio(player.kills, player.deaths);
      return player.kills;
    };
    const sorted = [...players].sort((a, b) => value(b) - value(a));
    return {
      a: sorted.filter((player) => player.team === "a"),
      b: sorted.filter((player) => player.team === "b"),
    };
  }, [players, sort]);

  const row = (player: Player) => {
    const isActive = player.steam_id !== null && player.steam_id === activeSteam;
    const isYou = player.steam_id !== null && player.steam_id === youSteam;
    return (
      <tr
        key={player.steam_id ?? player.name}
        onClick={() => onSelect(player.steam_id)}
        className={`cursor-pointer border-t border-line/60 transition-colors ${
          isActive ? "bg-accent/[0.07]" : "hover:bg-white/[0.03]"
        }`}
      >
        <td className="py-2.5 pl-4 pr-2">
          <span className="flex items-center gap-2">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                player.team === "a" ? "bg-[#5e9bff]" : "bg-[#ff9a3c]"
              }`}
            />
            <span className="truncate text-[13px] text-ink">{player.name}</span>
            {isYou && (
              <span className="rounded-full border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-[9px] uppercase tracking-[0.12em] text-accent-2">
                you
              </span>
            )}
          </span>
        </td>
        <td className="px-2 py-2.5 text-right text-[13px] tabular text-ink">{player.kills}</td>
        <td className="px-2 py-2.5 text-right text-[13px] tabular text-muted">{player.deaths}</td>
        <td className="px-2 py-2.5 text-right text-[13px] tabular text-muted">{player.assists}</td>
        <td className="px-2 py-2.5 text-right text-[13px] tabular text-ink">
          {(player.adr ?? 0).toFixed(0)}
        </td>
        <td className="px-2 py-2.5 text-right text-[13px] tabular text-muted">
          {pctLabel(player.kast_pct)}
        </td>
        <td className="px-2 py-2.5 text-right text-[13px] tabular text-muted">
          {pctLabel(player.hs_pct)}
        </td>
        <td className="px-2 py-2.5 text-right text-[13px] tabular text-accent-2">
          {(player.impact ?? 0).toFixed(1)}
        </td>
        <td className="px-2 py-2.5 pr-4 text-right text-[13px] tabular text-muted">
          {kdRatio(player.kills, player.deaths).toFixed(2)}
        </td>
      </tr>
    );
  };

  return (
    <section className="card-surface min-w-0 overflow-hidden rounded-3xl">
      <div className="flex items-center justify-between px-5 pb-2 pt-4 sm:px-6">
        <div>
          <span className="eyebrow">scoreboard</span>
          <h2 className="mt-1 text-lg font-semibold text-ink">Players</h2>
        </div>
        <span className="flex items-center gap-1 text-[11px] text-dim">
          <ArrowUpDown size={12} /> sort by
        </span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] border-collapse text-left">
          <thead>
            <tr className="text-[10px] uppercase tracking-[0.14em] text-dim">
              {COLUMNS.map((column) =>
                column.key === null ? (
                  <th key={column.label} className="px-2 pb-2 pt-2 font-medium first:pl-4 last:pr-4">
                    {column.label}
                  </th>
                ) : (
                  <th key={column.label} className="px-2 pb-2 pt-2 text-right font-medium">
                    <button
                      type="button"
                      title={column.title ?? `sort by ${column.label}`}
                      onClick={() => setSort(column.key as SortKey)}
                      className={`transition-colors hover:text-ink ${sort === column.key ? "text-accent-2" : ""}`}
                    >
                      {column.label}
                    </button>
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td colSpan={COLUMNS.length} className="border-t border-line bg-white/[0.02] px-4 py-1.5">
                <span className="text-[10px] uppercase tracking-[0.18em] text-[#8fb6ff]">Team A</span>
              </td>
            </tr>
            {teams.a.map(row)}
            <tr>
              <td colSpan={COLUMNS.length} className="border-t border-line bg-white/[0.02] px-4 py-1.5">
                <span className="text-[10px] uppercase tracking-[0.18em] text-[#ffb877]">Team B</span>
              </td>
            </tr>
            {teams.b.map(row)}
          </tbody>
        </table>
      </div>
    </section>
  );
}
