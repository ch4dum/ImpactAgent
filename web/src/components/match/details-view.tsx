"use client";

import { useMemo, useState } from "react";

import { Activity } from "@/components/match/activity";
import { Timeline } from "@/components/match/timeline";
import { formatMetric } from "@/lib/metrics";
import type { PlayerRow } from "@/lib/match";
import { useTeamLabel } from "@/components/team-names";
import type { Kill, Player, RegistryMetric, Round } from "@/lib/types";

type Props = {
  rows: PlayerRow[];
  registry: RegistryMetric[];
  winner: "a" | "b" | "draw";
  onSelect?: (key: string) => void;
  matchId: string;
  rounds: Round[];
  kills: Kill[];
  players: Player[];
  tickrate: number;
  onReplay: (roundNo: number, seconds?: number) => void;
};

const TABS = [
  { id: "general", label: "General" },
  { id: "aim", label: "Aim" },
  { id: "utility", label: "Utility" },
  { id: "trades", label: "Trades" },
  { id: "opening", label: "Opening Duels" },
  { id: "clutch", label: "Clutches" },
  { id: "timeline", label: "Timeline" },
  { id: "activity", label: "Activity" },
] as const;
type TabId = (typeof TABS)[number]["id"];

/**
 * Column headers say the metric in at most two short lines; the full name and the coach hint
 * live in the tooltip. Never a wrapped sentence over a number column.
 */
const SHORT_LABEL: Record<string, string> = {
  kills: "K", deaths: "D", assists: "A", kd: "K/D", damage: "Damage",
  adr: "ADR", kast: "KAST", hs_kill_pct: "HS kills", rounds_survived: "Survived",
  equip_value_avg: "Equip value", multi2k: "2K", multi3k: "3K", multi4k: "4K", multi5k: "Aces",
  hltv_rating: "Rating", rws: "RWS", impact: "Impact",
  opening_attempt_pct: "Open duels", opening_success_pct: "Open wins",
  opening_traded_pct: "Open traded",
  clutches: "Clutches", clutches_won: "Clutch won", clutches_lost: "Clutch lost",
  clutches_saved: "Clutch saved", clutch_kills: "Clutch kills",
  trade_kills_succeed: "Trade K", traded_deaths_succeed: "Traded D",
  trade_kill_opportunities: "Trade chances", trade_kill_attempts: "Trade tries",
  traded_death_opportunities: "Traded chances", traded_death_attempts: "Traded tries",
  flash_thrown: "Flashes", smoke_thrown: "Smokes", he_thrown: "HE", molotov_thrown: "Fire",
  enemies_flashed: "Blinded", enemies_flashed_per_flash: "Blind / flash",
  friends_flashed_per_flash: "Team blind", flash_blind_duration_avg: "Blind time",
  flash_assist_pct: "Flash assists", flashes_leading_to_kill: "Flash kills",
  he_damage_enemies: "HE damage", he_damage_per_he: "HE / nade",
  he_team_damage_per_he: "HE team dmg", molotov_damage_enemies: "Fire damage",
  unused_utility_on_death_avg: "Utility lost",
  shots_fired: "Shots", accuracy_all: "Hit rate", accuracy_head: "HS hits",
  accuracy_enemy_spotted: "Seen hit", spray_accuracy: "Spray",
  counter_strafe_pct: "Stopped", first_bullet_accuracy: "1st bullet",
  ttd_ms: "Seen → dmg", ttk_ms: "Seen → kill", crosshair_placement_deg: "Pre-aim",
  aim_score: "Aim score",
};

function shortLabel(id: string, label: string): string {
  const short = SHORT_LABEL[id];
  if (short) return short;
  // unknown metric: don't invent an abbreviation, just cut the words and keep the tooltip
  const words = label.replace(/[()%]/g, " ").split(/\s+/).filter(Boolean);
  return words.slice(0, 2).join(" ") || label;
}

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
  // Timeline / Activity are event views, not metric tables
  if (tab === "timeline" || tab === "activity") return [];
  return byCategory(tab);
}

function tone(value: number | null, min: number, max: number, higher: boolean): string {
  if (value === null || max <= min) return "text-muted";
  const ratio = (value - min) / (max - min);
  const good = higher ? ratio : 1 - ratio;
  if (good >= 0.67) return "text-good";
  if (good >= 0.33) return "text-warn";
  return "text-bad";
}

/** Details (§B4): the full metric tables per group, two teams, best value starred, colour-scaled. */
export function DetailsView({ rows, registry, winner, onSelect, matchId, rounds, kills, players,
                             tickrate, onReplay }: Props) {
  const label = useTeamLabel();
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
        <h2 className="display text-figure text-ink sm:text-display-sm">Match details</h2>
        <p className="text-caption text-dim">every stat we measure, per team · ★ best in the column</p>
      </div>
      <div className="mt-3 flex flex-wrap gap-4">
        {TABS.map((item) => (
          <button key={item.id} type="button" onClick={() => setTab(item.id)}
            aria-current={tab === item.id ? "page" : undefined}
            className={`-mb-px border-b-2 pb-1.5 text-caption transition-colors ${
              tab === item.id ? "border-signal text-ink" : "border-transparent text-muted hover:text-ink"}`}>
            {item.label}
          </button>
        ))}
      </div>

      {tab === "timeline" ? (
        <div className="mt-4">
          <Timeline rounds={rounds} kills={kills} players={players} tickrate={tickrate}
            onReplay={onReplay} />
        </div>
      ) : tab === "activity" ? (
        <div className="mt-4">
          <Activity matchId={matchId} players={players} onReplay={onReplay} />
        </div>
      ) : columns.length === 0 ? (
        <p className="mt-5 text-body text-muted">No metrics in this group for this match.</p>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[720px] border-collapse text-left">
            <thead>
              <tr className="text-micro text-dim">
                <th className="pb-2 pr-3 font-normal">Player</th>
                {columns.map((column) => (
                  <th key={column.id} className="w-[62px] px-1.5 pb-2 text-right align-bottom font-normal"
                    title={`${column.meta?.label ?? column.id}${column.meta?.coach_hint ? ` — ${column.meta.coach_hint}` : ""}`}>
                    <span className="line-clamp-2 leading-tight">
                      {shortLabel(column.id, column.meta?.label ?? column.id)}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            {(["a", "b"] as const).map((team) => (
              <tbody key={team}>
                <tr>
                  <th colSpan={columns.length + 1} className="border-t border-line-strong py-2 text-left">
                    <span className="flex items-baseline gap-2">
                      <span className="text-caption font-semibold text-ink">{label(team)}</span>
                      {winner === "a" || winner === "b" ? (
                        <span className={`text-micro ${winner === team ? "text-good" : "text-bad"}`}>
                          {winner === team ? "WIN" : "LOSS"}
                        </span>
                      ) : (
                        <span className="text-micro text-dim">DRAW</span>
                      )}
                    </span>
                  </th>
                </tr>
                {rows.filter((row) => row.player.team === team).map((row) => (
                  <tr key={row.key} className="border-t border-line/60 text-caption hover:bg-white/[0.03]"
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
                            <span className="ml-0.5 text-micro" style={{ color: "var(--color-warn)" }}>★</span>
                          ) : null}
                          {value !== null && column.meta?.status === "calibrating" ? (
                            <span className="ml-0.5 text-micro text-dim">~</span>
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
      <p className="mt-3 text-micro leading-relaxed text-dim">
        ~ = our own estimate, not a value from the game. Values are per match; the colour compares
        the players in that column, never an average across matches.
      </p>
    </div>
  );
}
