"use client";

import { useTeamLabel } from "@/components/team-names";
import { formatMetric, metricGroups } from "@/lib/metrics";
import { kdRatio, pctLabel, numLabel } from "@/lib/match";
import type { Player, RegistryMetric } from "@/lib/types";

type Props = {
  player: Player | null;
  registry: RegistryMetric[];
  players: Player[];
  isYou: boolean;
};

const MAIN = ["hltv_rating", "impact", "adr", "kast", "hs_kill_pct"];

function valueOf(player: Player, id: string): number | null {
  const values = player.metrics.all?.[id];
  return typeof values?.[0] === "number" ? values[0] : null;
}

function average(players: Player[], id: string): number | null {
  // Counts and percentages aggregate as Σnum/Σden (data-model §1), never as a mean of ratios.
  // Metrics without num/den (impact, rating) fall back to the mean of the values.
  const entries = players
    .map((p) => p.metrics.all?.[id])
    .filter((v): v is [number | null, number | null, number | null] => Array.isArray(v));
  if (!entries.length) return null;
  if (entries.every((v) => typeof v[1] === "number" && typeof v[2] === "number")) {
    const num = entries.reduce((sum, v) => sum + (v[1] ?? 0), 0);
    const den = entries.reduce((sum, v) => sum + (v[2] ?? 0), 0);
    return den > 0 ? num / den : null;
  }
  const values = entries
    .map((v) => v[0])
    .filter((v): v is number => typeof v === "number");
  if (!values.length) return null;
  return values.reduce((sum, v) => sum + v, 0) / values.length;
}

function fmt(value: number | null, digits = 2): string {
  return value === null ? "–" : value.toFixed(digits);
}

/**
 * Six principal stats with a match-average context; every other registry metric lives under
 * "All stats" by group. No card, no per-stat box: a definition list with rules.
 */
export function PlayerStats({ player, registry, players, isYou }: Props) {
  const label = useTeamLabel();
  if (!player) {
    return (
      <p className="border-t border-line py-6 text-body-lg text-muted">
        Select a row in the scoreboard to see that player&apos;s numbers.
      </p>
    );
  }
  const groups = metricGroups(registry, player.metrics.all);
  const rating = valueOf(player, "hltv_rating");
  const impact = valueOf(player, "impact");
  const adr = valueOf(player, "adr");
  const kast = valueOf(player, "kast");
  const hs = valueOf(player, "hs_kill_pct");
  const kd = kdRatio(player.kills, player.deaths);

  const rows: { label: string; value: string; context: string | null }[] = [
    {
      label: "Rating",
      value: fmt(rating),
      context: compare(rating, average(players, "hltv_rating"), 2),
    },
    {
      label: "Impact",
      value: impact === null ? "–" : `${impact > 0 ? "+" : ""}${impact.toFixed(1)}`,
      context: compare(impact, average(players, "impact"), 1, "pp"),
    },
    {
      label: "ADR",
      value: numLabel(adr, 0),
      context: compare(adr, average(players, "adr"), 0),
    },
    {
      label: "KAST",
      value: pctLabel(kast, 0),
      context: compare(kast, average(players, "kast"), 0, "pct"),
    },
    {
      label: "Headshots",
      value: pctLabel(hs, 0),
      context: compare(hs, average(players, "hs_kill_pct"), 0, "pct"),
    },
    {
      label: "K/D",
      value: kd.toFixed(2),
      context: null,
    },
    {
      label: "Aim",
      value: player.aim_score === null ? "–" : player.aim_score.toFixed(0),
      context: "0–100 · this match",
    },
  ];

  return (
    <div>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-heading font-medium text-ink">
          {player.name}
          {isYou ? <span className="tag ml-2">you</span> : null}
        </h2>
        <span className="text-caption text-dim">
          {label(player.team)} · {player.rounds_played} rounds
        </span>
      </div>

      <dl className="mt-4 grid grid-cols-2 gap-x-stack-lg sm:grid-cols-3">
        {rows.map((row) => (
          <div key={row.label} className="border-t border-line py-3">
            <dt className="text-caption text-dim">{row.label}</dt>
            <dd className="num mt-0.5 text-heading-lg leading-none text-ink">{row.value}</dd>
            {row.context ? <p className="mt-1 text-caption text-dim">{row.context}</p> : null}
          </div>
        ))}
      </dl>

      <details className="group mt-5 border-t border-line pt-3">
        <summary className="flex cursor-pointer list-none items-center justify-between py-1 text-body text-muted hover:text-ink [&_summary::-webkit-details-marker]:hidden">
          <span>All stats</span>
          <span className="text-caption text-dim group-open:hidden">open</span>
          <span className="hidden text-caption text-dim group-open:inline">close</span>
        </summary>
        <div className="mt-3 grid gap-x-stack-lg sm:grid-cols-2">
          {groups.map((group) => (
            <section key={group.category} className="mb-4">
              <h3 className="text-caption text-dim">{group.label}</h3>
              <dl className="mt-1">
                {group.rows
                  .filter(({ meta }) => !MAIN.includes(meta.id))
                  .map(({ meta, value }) => (
                    <div
                      key={meta.id}
                      className="flex items-baseline justify-between gap-3 border-t border-line/60 py-1.5"
                    >
                      <dt className="min-w-0 truncate text-caption text-muted" title={meta.coach_hint ?? meta.label}>
                        {meta.label}
                        {meta.status === "calibrating" ? (
                          <span className="ml-1 text-dim" title="our own estimate, not a value from the game">≈</span>
                        ) : null}
                      </dt>
                      <dd className="num shrink-0 text-caption text-ink">{formatMetric(meta, value)}</dd>
                    </div>
                  ))}
              </dl>
            </section>
          ))}
        </div>
      </details>
    </div>
  );
}

function compare(value: number | null, mean: number | null, digits: number, unit?: string): string | null {
  if (value === null || mean === null) return null;
  const diff = value - mean;
  const word = Math.abs(diff) < (unit === "pct" ? 0.01 : 0.05) ? "at" : diff > 0 ? "above" : "below";
  const show = unit === "pct" ? `${(mean * 100).toFixed(digits)}%` : mean.toFixed(digits);
  return `${word} the match average of ${unit === "pp" && mean > 0 ? "+" : ""}${show}`;
}
