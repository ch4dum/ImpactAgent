"use client";

import { useEffect, useMemo, useState } from "react";

import { useTeamLabel } from "@/components/team-names";
import { api } from "@/lib/api";
import type { PlayerRow } from "@/lib/match";
import type { HeadToHeadResponse, H2HPair } from "@/lib/types";

type Props = { matchId: string; rows: PlayerRow[]; youKey: string | null };

type Pair = { kills: number; deaths: number; damage: number; taken: number };

function pairOf(pairs: H2HPair[], attacker: string, victim: string): Pair {
  const forward = pairs.find((p) => p.attacker === attacker && p.victim === victim);
  const back = pairs.find((p) => p.attacker === victim && p.victim === attacker);
  return {
    kills: forward?.kills ?? 0,
    deaths: back?.kills ?? 0,
    damage: Math.round(forward?.damage ?? 0),
    taken: Math.round(back?.damage ?? 0),
  };
}

/** A two-sided comparison bar: the left part is yours, the right part theirs. */
function VersusBar({ left, right }: { left: number; right: number }) {
  const total = Math.max(1, left + right);
  const mine = (left / total) * 100;
  return (
    <span className="flex h-[4px] w-full overflow-hidden bg-white/[0.07]" aria-hidden>
      <span className="block h-full bg-good/80" style={{ width: `${mine}%` }} />
      <span className="block h-full flex-1 bg-bad/70" />
    </span>
  );
}

/**
 * Head to Head (sitemap §2 "Head to Head"): Simple View picks one player and lists the five
 * enemies with the kills / damage traded two ways; Matrix View is the 5×5 table (our rows × their
 * columns), cell = what we did to them on top, what they did back below, green/red by the
 * difference. The pairs come from the precomputed `analysis/h2h` table — one request per match.
 */
export function HeadToHead({ matchId, rows, youKey }: Props) {
  const label = useTeamLabel();
  const [data, setData] = useState<HeadToHeadResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [mode, setMode] = useState<"simple" | "matrix">("simple");
  const [selected, setSelected] = useState<string | null>(youKey ?? rows[0]?.key ?? null);

  useEffect(() => {
    let cancelled = false;
    api<HeadToHeadResponse>(`/matches/${matchId}/head-to-head`)
      .then((body) => {
        if (!cancelled) setData(body);
      })
      .catch(() => {
        if (!cancelled) setError("The head-to-head table could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [matchId]);

  const rosters = useMemo(() => {
    const byLabel = new Map((data?.players ?? []).map((player) => [player.label, player]));
    const rowsWithLabel = rows.filter((row) => row.player.label && byLabel.has(row.player.label));
    return {
      a: rowsWithLabel.filter((row) => row.player.team === "a"),
      b: rowsWithLabel.filter((row) => row.player.team === "b"),
    };
  }, [rows, data]);

  if (error) return <p className="border-t border-line py-6 text-body text-muted">{error}</p>;
  if (!data) return <div className="h-48 animate-pulse bg-white/[0.03]" />;

  const active = rows.find((row) => row.key === selected) ?? rows[0] ?? null;
  const activeLabel = active?.player.label ?? null;
  const activeTeam = active?.player.team ?? "a";
  const enemies = (activeTeam === "a" ? rosters.b : rosters.a);
  const teammates = activeTeam === "a" ? rosters.a : rosters.b;

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-line pb-3">
        <div>
          <h2 className="display text-figure text-ink sm:text-display-sm">Head to Head</h2>
          <p className="mt-1 text-caption text-dim">
            kills and damage in both directions · our labels, never the raw ids
          </p>
        </div>
        <div className="flex items-center border border-line" role="tablist" aria-label="Head to head view">
          {(["simple", "matrix"] as const).map((value) => (
            <button key={value} type="button" role="tab" aria-selected={mode === value}
              onClick={() => setMode(value)}
              className={`px-3 py-1.5 text-caption transition-colors ${mode === value
                ? "bg-white/[0.08] text-ink" : "text-dim hover:text-ink"}`}>
              {value === "simple" ? "Simple View" : "Matrix View"}
            </button>
          ))}
        </div>
      </div>

      {mode === "simple" ? (
        <div className="mt-4">
          <div className="flex flex-wrap items-center gap-2 text-caption text-dim">
            <span>Player</span>
            <select value={active?.key ?? ""} aria-label="Player"
              onChange={(event) => setSelected(event.target.value)}
              className="h-8 border border-line bg-paper px-2 text-caption text-ink outline-none">
              {rows.map((row) => (
                <option key={row.key} value={row.key} className="bg-paper">
                  {row.player.name} · {label(row.player.team)}
                </option>
              ))}
            </select>
          </div>

          {!active || !activeLabel ? (
            <p className="mt-4 text-body text-muted">Pick a player.</p>
          ) : (
            <ul className="mt-3 divide-y divide-line">
              {enemies.map((enemy) => {
                const pair = pairOf(data.pairs, activeLabel, enemy.player.label ?? "");
                const { kills: k, deaths: d, damage, taken } = pair;
                return (
                  <li key={enemy.key} className="py-3">
                    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                      <p className="text-body text-ink">
                        {active.player.name}
                        <span className="text-dim"> vs </span>
                        {enemy.player.name}
                      </p>
                      <p className="num text-caption text-muted">
                        <span className={k > d ? "text-good" : k < d ? "text-bad" : ""}>
                          {k} : {d}
                        </span>
                        <span className="text-dim"> kills · </span>
                        {damage} dmg dealt · {taken} taken
                      </p>
                    </div>
                    <div className="mt-2 max-w-[560px]">
                      <VersusBar left={k} right={d} />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      ) : (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[560px] border-collapse text-left">
            <thead>
              <tr className="text-caption text-dim">
                <th className="pb-2 pr-3 font-normal">{label(activeTeam)} rows</th>
                {enemies.map((enemy) => (
                  <th key={enemy.key} className="px-2 pb-2 text-center font-normal">
                    {enemy.player.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {teammates.map((row) => {
                const mine = row.player.label ?? "";
                return (
                  <tr key={row.key} className="border-t border-line">
                    <td className="py-2 pr-3 text-body text-ink">
                      {row.player.name}
                      <span className="ml-1 text-micro text-dim">{row.player.label}</span>
                    </td>
                    {enemies.map((enemy) => {
                      const them = enemy.player.label ?? "";
                      const { kills: k, deaths: d } = pairOf(data.pairs, mine, them);
                      const diff = k - d;
                      const tone = diff > 0 ? "text-good" : diff < 0 ? "text-bad" : "text-muted";
                      const bg = diff > 0 ? "bg-good/10" : diff < 0 ? "bg-bad/10" : "";
                      return (
                        <td key={enemy.key} className={`num px-2 py-2 text-center ${bg}`}
                          title={`${row.player.name} vs ${enemy.player.name}: ${k} kills, ${d} deaths`}>
                          <span className={tone}>{k}</span>
                          <span className="text-dim"> / </span>
                          <span className="text-muted">{d}</span>
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-2 text-caption text-dim">
            each cell: kills we got on them / kills they got back · green when we won the exchange
          </p>
        </div>
      )}
    </div>
  );
}
