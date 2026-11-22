"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import { countLabel } from "@/lib/format";
import type { Player } from "@/lib/types";
import { comparisons, matchIdentity, topStats } from "@/lib/your-match";

type Props = {
  matchId: string;
  player: Player;
  players: Player[];
  isYou: boolean;
};

type Profile = { totals: { matches: number } };
type Cross = { metrics: Record<string, number | null> };

/**
 * Your Match (sitemap §2): the match identity, your top five stats and this match against your
 * recent average. The average only exists with enough matches — below three it says so instead of
 * presenting one game as a baseline. Values are read from the same metric jsonb as the scoreboard;
 * nothing here invents a number.
 */
export function YourMatch({ matchId, player, players, isYou }: Props) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [cross, setCross] = useState<Cross | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!isYou || !player.steam_id) return;
    let cancelled = false;
    Promise.all([
      api<Profile>(`/players/${player.steam_id}`),
      api<Cross>(`/players/${player.steam_id}/metrics?last_n=30`),
    ])
      .then(([who, averages]) => {
        if (cancelled) return;
        setProfile(who);
        setCross(averages);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [isYou, player.steam_id]);

  const identity = matchIdentity(player, players);
  const stats = topStats(player, players);
  const matches = profile?.totals.matches ?? 0;
  const rows = cross ? comparisons(player, cross.metrics, matches) : [];

  return (
    <div>
      <div className="border-b border-line pb-4">
        <p className="text-caption text-dim">This match, for you</p>
        <h2 className="display mt-1 text-display-sm text-ink sm:text-display">{identity.title}</h2>
        <p className="mt-2 max-w-[60ch] text-body leading-relaxed text-muted">{identity.reason}</p>
      </div>

      <section className="mt-stack">
        <h3 className="text-title text-ink">Your top five stats</h3>
        <ol className="mt-2 divide-y divide-line">
          {stats.map((stat, index) => (
            <li key={stat.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2.5">
              <span className="num w-5 text-caption text-dim">#{index + 1}</span>
              <span className="text-body text-ink">{stat.label}</span>
              {stat.matchBest ? (
                <span className="tag" style={{ color: "var(--color-warn)", borderColor: "var(--color-warn)" }}>
                  MATCH BEST
                </span>
              ) : null}
              <span className="text-micro text-dim">{stat.category}</span>
              <span className="num ml-auto text-title text-ink">{stat.formatted}</span>
            </li>
          ))}
          {stats.length === 0 ? (
            <li className="py-3 text-body text-muted">No stat of this match is stored for you.</li>
          ) : null}
        </ol>
      </section>

      <section className="mt-stack-lg">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-title text-ink">This match vs your recent form</h3>
          {isYou && profile ? (
            <span className="text-caption text-dim">
              {countLabel(matches, "match", "matches")} on record
            </span>
          ) : null}
        </div>
        {!isYou ? (
          <p className="mt-2 border-t border-line pt-3 text-body text-muted">
            The average is personal: sign in as this player to see this match next to it.
          </p>
        ) : failed ? (
          <p className="mt-2 border-t border-line pt-3 text-body text-muted">
            Your profile averages could not be loaded.
          </p>
        ) : !profile || !cross ? (
          <div className="mt-2 h-24 animate-pulse bg-white/[0.03]" />
        ) : matches < 3 ? (
          <p className="mt-2 border-t border-line pt-3 text-body leading-relaxed text-muted">
            {matches === 0
              ? "This is your first stored match, so there is no average yet."
              : `Only ${countLabel(matches, "match", "matches")} so far — an average needs at least 3, so nothing is compared here.`}
          </p>
        ) : (
          <table className="mt-3 w-full text-left">
            <thead>
              <tr className="text-caption text-dim">
                <th className="pb-2 pr-3 font-normal">Stat</th>
                <th className="px-2 pb-2 text-right font-normal">This match</th>
                <th className="px-2 pb-2 text-right font-normal">Last 30</th>
                <th className="px-2 pb-2 text-right font-normal">Δ</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const delta = row.value !== null && row.average !== null ? row.value - row.average : null;
                return (
                  <tr key={row.id} className="border-t border-line text-body">
                    <td className="py-2 pr-3 text-muted">{row.label}</td>
                    <td className="num px-2 py-2 text-right text-ink">{row.formatted}</td>
                    <td className="num px-2 py-2 text-right text-muted">{row.averageText}</td>
                    <td className={`num px-2 py-2 text-right ${delta === null ? "text-dim"
                      : delta > 0 ? "text-good" : delta < 0 ? "text-bad" : "text-muted"}`}>
                      {delta === null ? "–" : `${delta > 0 ? "+" : ""}${delta.toFixed(2)}`}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <p className="mt-3 text-caption text-dim">
          Average over the last 30 matches with a value; percentages combine every round behind
          them, never an average of averages · match {matchId.slice(0, 8)}
        </p>
      </section>
    </div>
  );
}
