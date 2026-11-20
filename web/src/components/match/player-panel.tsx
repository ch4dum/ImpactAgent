"use client";

import { ChevronDown, Crosshair, Info } from "lucide-react";

import { formatMetric, metricGroups } from "@/lib/metrics";
import { kdRatio, numLabel, pctLabel, teamLabel } from "@/lib/match";
import type { Player, RegistryMetric } from "@/lib/types";

type Props = {
  player: Player | null;
  registry: RegistryMetric[];
  youSteam: string | null;
};

export function PlayerPanel({ player, registry, youSteam }: Props) {
  if (!player) {
    return (
      <section className="card-surface rounded-3xl p-6">
        <span className="eyebrow">player</span>
        <p className="mt-3 text-sm text-muted">Select a row in the scoreboard to see every metric.</p>
      </section>
    );
  }
  const groups = metricGroups(registry, player.metrics.all);
  const isYou = player.steam_id !== null && player.steam_id === youSteam;
  return (
    <section className="card-surface rounded-3xl p-6">
      <div className="flex items-start justify-between gap-3">
        <div>
          <span className="eyebrow">{teamLabel(player.team)}</span>
          <h2 className="mt-1 flex items-center gap-2 text-lg font-semibold text-ink">
            <span className="truncate">{player.name}</span>
            {isYou && (
              <span className="rounded-full border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-[9px] uppercase tracking-[0.12em] text-accent-2">
                you
              </span>
            )}
          </h2>
        </div>
        <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-line bg-white/[0.03] text-accent-2">
          <Crosshair size={16} />
        </span>
      </div>

      <dl className="mt-5 grid grid-cols-3 gap-2 text-center">
        {[
          ["K / D / A", `${player.kills} / ${player.deaths} / ${player.assists}`],
          ["K/D", kdRatio(player.kills, player.deaths).toFixed(2)],
          ["ADR", numLabel(player.adr, 0)],
          ["KAST", pctLabel(player.kast_pct)],
          ["HS", pctLabel(player.hs_pct)],
          ["Impact", numLabel(player.impact, 1)],
        ].map(([label, value]) => (
          <div key={label} className="rounded-xl border border-line bg-white/[0.02] px-2 py-2">
            <dt className="text-[9px] uppercase tracking-[0.14em] text-dim">{label}</dt>
            <dd className="mt-1 text-[13px] font-medium tabular text-ink">{value}</dd>
          </div>
        ))}
      </dl>

      <div className="mt-6 space-y-2">
        {groups.map((group, index) => (
          <details
            key={group.category}
            open={index < 2}
            className="group rounded-xl border border-line/70 bg-white/[0.015] px-3 py-1 [&_summary::-webkit-details-marker]:hidden"
          >
            <summary className="flex cursor-pointer list-none items-center justify-between py-1.5">
              <span className="text-[10px] uppercase tracking-[0.18em] text-dim">{group.label}</span>
              <span className="flex items-center gap-1 text-[10px] text-dim">
                {group.rows.length}
                <ChevronDown size={11} className="transition-transform group-open:rotate-180" />
              </span>
            </summary>
            <dl className="divide-y divide-line/60 pb-1">
              {group.rows.map(({ meta, value }) => (
                <div key={meta.id} className="flex items-center justify-between gap-3 py-1.5">
                  <dt className="flex min-w-0 items-center gap-1.5 text-[12px] text-muted">
                    <span className="truncate" title={meta.coach_hint ?? meta.label}>
                      {meta.label}
                    </span>
                    {meta.status === "calibrating" && (
                      <span title="still being calibrated" className="text-dim">
                        <Info size={10} />
                      </span>
                    )}
                  </dt>
                  <dd className="text-[12px] tabular text-ink">{formatMetric(meta, value)}</dd>
                </div>
              ))}
            </dl>
          </details>
        ))}
      </div>
      <p className="mt-4 text-[10px] leading-relaxed text-dim">
        Metrics with an info mark are still being calibrated; they are shown for reference, not used by
        the coach as proof.
      </p>
    </section>
  );
}
