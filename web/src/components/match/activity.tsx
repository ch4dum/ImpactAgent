"use client";

import { useEffect, useMemo, useState } from "react";

import { useTeamLabel } from "@/components/team-names";
import { api } from "@/lib/api";
import type { ActivityResponse, Player } from "@/lib/types";

type Props = {
  matchId: string;
  players: Player[];
  onReplay: (roundNo: number, seconds?: number) => void;
};

/**
 * Activity (sitemap Match Details → Activity): players × rounds. A cell shows the kills of that
 * round, an X when the player died, a dot when they survived without a kill, and the damage as the
 * colour intensity of the cell. The last column is the match total; clicking a cell opens the 2D
 * replay at that round.
 */
export function Activity({ matchId, players, onReplay }: Props) {
  const label = useTeamLabel();
  const [data, setData] = useState<ActivityResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api<ActivityResponse>(`/matches/${matchId}/activity`)
      .then((body) => {
        if (!cancelled) setData(body);
      })
      .catch(() => {
        if (!cancelled) setError("The round-by-round table could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [matchId]);

  const maxDamage = useMemo(() => {
    const values = (data?.players ?? []).flatMap((row) => row.rounds.map((round) => round.damage));
    return Math.max(100, ...values);
  }, [data]);

  if (error) return <p className="mt-4 text-body text-muted">{error}</p>;
  if (!data) return <div className="mt-4 h-48 animate-pulse bg-white/[0.03]" />;

  const byLabel = new Map(players.map((player) => [player.label, player]));
  const order = [...data.players].sort((a, b) => (a.team === b.team
    ? a.label.localeCompare(b.label) : a.team === "a" ? -1 : 1));

  return (
    <div>
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-3">
        <h3 className="text-title text-ink">Activity</h3>
        <p className="text-caption text-dim">
          players × rounds · kills, deaths and damage · click a cell for the replay
        </p>
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="border-collapse text-left">
          <thead>
            <tr className="text-micro text-dim">
              <th scope="col" className="sticky left-0 z-10 bg-paper py-1 pr-3 text-left font-normal">
                Player
              </th>
              {data.rounds.map((round) => (
                <th key={round.round_no} scope="col" className="w-8 pb-1 text-center font-normal">
                  <button type="button" onClick={() => onReplay(round.round_no)}
                    className="num text-dim hover:text-ink" title={`Round ${round.round_no}`}>
                    {round.round_no}
                  </button>
                </th>
              ))}
              <th scope="col" className="pb-1 pl-2 text-right font-normal">Σ</th>
            </tr>
          </thead>
          <tbody>
            {order.map((row) => {
              const player = byLabel.get(row.label);
              const byRound = new Map(row.rounds.map((round) => [round.round_no, round]));
              return (
                <tr key={row.label} className="border-t border-line/60">
                  <th scope="row" className="sticky left-0 z-10 bg-paper py-1 pr-3 text-left font-normal">
                    <span className="block max-w-[132px] truncate text-caption text-ink">
                      {row.name}
                    </span>
                    <span className="text-micro text-dim">{label(row.team)}</span>
                  </th>
                  {data.rounds.map((round) => {
                    const cell = byRound.get(round.round_no);
                    if (!cell) {
                      return <td key={round.round_no} className="px-0.5 py-1 text-center text-dim">·</td>;
                    }
                    const alpha = Math.min(0.55, 0.08 + (cell.damage / maxDamage) * 0.5);
                    return (
                      <td key={round.round_no} className="px-0.5 py-1 text-center">
                        <button type="button" onClick={() => onReplay(round.round_no)}
                          title={`Round ${round.round_no}: ${cell.kills} kills, ${cell.deaths} deaths, ${cell.damage} damage`}
                          className="num flex h-7 w-7 flex-col items-center justify-center text-micro leading-none text-ink"
                          style={{ background: `rgba(139, 92, 246, ${alpha})` }}>
                          {cell.kills > 0 ? <span>{cell.kills}</span> : null}
                          {cell.deaths > 0 ? <span className="text-bad">✕</span> : null}
                          {cell.kills === 0 && cell.deaths === 0 ? <span className="text-dim">·</span> : null}
                        </button>
                      </td>
                    );
                  })}
                  <td className="num py-1 pl-2 text-right text-caption text-ink">
                    {row.kills}<span className="text-dim">/</span>{row.deaths}
                    <span className="ml-2 text-micro text-dim">{Math.round(row.damage)}</span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2 text-caption text-dim">
        cell: kills, ✕ = died that round, · = survived without a kill · the fill is the damage of
        that round (purple = our primary hue, not a side colour).
      </p>
    </div>
  );
}
