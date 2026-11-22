"use client";

import { ArrowUpRight, Filter } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { teamName } from "@/lib/format";
import type { PlayerMatch } from "@/lib/types";
import { useEffect } from "react";

type Filter = { map: string; result: "all" | "win" | "loss"; days: "all" | "30" | "7" };

const DAYS: Record<Filter["days"], number> = { all: 3650, "30": 30, "7": 7 };

function resultOf(match: PlayerMatch): "win" | "loss" | "draw" {
  if (match.winner === "draw") return "draw";
  return match.winner === match.team ? "win" : "loss";
}

/** The matches table: our matches only (the product has no public match list, §9). */
export function MatchesView({ initialQuery = "" }: { initialQuery?: string }) {
  const { me, loading } = useAuth();
  const [matches, setMatches] = useState<PlayerMatch[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>({
    map: "all", result: "all", days: "all",
  });
  const [query, setQuery] = useState(initialQuery);

  useEffect(() => {
    if (!me) return;
    let cancelled = false;
    api<{ matches: PlayerMatch[] }>(`/players/${me.steam_id}/matches?limit=100`)
      .then((body) => {
        if (!cancelled) setMatches(body.matches);
      })
      .catch(() => {
        if (!cancelled) setError("Your matches could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [me]);

  const maps = useMemo(
    () => [...new Set((matches ?? []).map((match) => match.map))].sort(),
    [matches],
  );

  const rows = useMemo(() => {
    const now = referenceTime(matches);
    const needle = query.trim().toLowerCase();
    return (matches ?? []).filter((match) => {
      if (filter.map !== "all" && match.map !== filter.map) return false;
      if (filter.result !== "all" && resultOf(match) !== filter.result) return false;
      const age = (now - new Date(match.played_at).getTime()) / 86_400_000;
      if (age > DAYS[filter.days]) return false;
      if (needle && !match.map.replace(/^de_/, "").includes(needle)
        && !`${match.score_a}:${match.score_b}`.includes(needle)) return false;
      return true;
    });
  }, [matches, filter, query]);

  if (loading || matches === null) {
    return <div className="mt-block h-64 animate-pulse bg-white/[0.03]" />;
  }
  if (error) {
    return <p className="mt-block text-body text-bad">{error}</p>;
  }
  if (!matches.length) {
    return (
      <div className="mt-section border-t border-line pt-10">
        <h1 className="display text-display text-ink">No matches yet</h1>
        <p className="mt-2 max-w-lg text-body-lg text-muted">
          Upload a demo and the match appears here with its replay, team analysis and coach.
        </p>
        <Link href="/upload" className="btn-primary mt-block text-body">Upload a demo</Link>
      </div>
    );
  }

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="display text-display-sm text-ink sm:text-display-md">Matches</h1>
          <p className="mt-1 text-caption text-dim">
            {rows.length} of {matches.length} {matches.length === 1 ? "match" : "matches"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-caption text-muted">
          <Filter size={13} className="text-dim" />
          <input value={query} onChange={(event) => setQuery(event.target.value)}
            placeholder="map or score" aria-label="Filter matches"
            className="h-8 w-28 border border-line bg-transparent px-2 text-caption text-ink outline-none placeholder:text-dim focus:border-line-strong" />
          <select value={filter.map} onChange={(event) => setFilter((current) => ({ ...current, map: event.target.value }))}
            aria-label="Map" className="h-8 border border-line bg-transparent px-2 text-caption text-ink outline-none">
            <option value="all" className="bg-paper">All maps</option>
            {maps.map((map) => (
              <option key={map} value={map} className="bg-paper">{map.replace(/^de_/, "")}</option>
            ))}
          </select>
          <select value={filter.result} onChange={(event) => setFilter((current) => ({ ...current, result: event.target.value as Filter["result"] }))}
            aria-label="Result" className="h-8 border border-line bg-transparent px-2 text-caption text-ink outline-none">
            <option value="all" className="bg-paper">Win or loss</option>
            <option value="win" className="bg-paper">Wins</option>
            <option value="loss" className="bg-paper">Losses</option>
          </select>
          <select value={filter.days} onChange={(event) => setFilter((current) => ({ ...current, days: event.target.value as Filter["days"] }))}
            aria-label="Time" className="h-8 border border-line bg-transparent px-2 text-caption text-ink outline-none">
            <option value="all" className="bg-paper">All time</option>
            <option value="30" className="bg-paper">Last 30 days</option>
            <option value="7" className="bg-paper">Last 7 days</option>
          </select>
        </div>
      </div>

      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[720px] border-collapse text-left">
          <thead>
            <tr className="text-caption text-dim">
              <th className="pb-2 pr-3 font-normal">Map</th>
              <th className="px-2 pb-2 font-normal">Date</th>
              <th className="px-2 pb-2 text-right font-normal">Score</th>
              <th className="px-2 pb-2 text-right font-normal">Impact</th>
              <th className="px-2 pb-2 text-right font-normal">K</th>
              <th className="px-2 pb-2 text-right font-normal">D</th>
              <th className="px-2 pb-2 text-right font-normal">K/D</th>
              <th className="px-2 pb-2 text-right font-normal">Aim</th>
              <th className="px-2 pb-2 text-right font-normal">Status</th>
              <th className="pb-2 pl-2" />
            </tr>
          </thead>
          <tbody>
            {rows.map((match) => {
              const result = resultOf(match);
              const date = new Date(match.played_at).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
              const kd = match.deaths ? match.kills / match.deaths : match.kills;
              return (
                <tr key={match.match_id} className="border-t border-line text-body hover:bg-white/[0.03]">
                  <td className="py-2.5 pr-3 capitalize text-ink">{match.map.replace(/^de_/, "")}</td>
                  <td className="px-2 py-2.5 text-muted">{date}</td>
                  <td className="num px-2 py-2.5 text-right">
                    <span className={result === "win" ? "text-good" : "text-bad"}>{match.score_a} : {match.score_b}</span>
                    <span className="ml-2 text-micro text-dim">{teamName(match.team)}</span>
                  </td>
                  <td className="num px-2 py-2.5 text-right text-ink">
                    {match.impact === null ? "–" : `${match.impact > 0 ? "+" : ""}${match.impact.toFixed(1)}`}
                  </td>
                  <td className="num px-2 py-2.5 text-right text-ink">{match.kills}</td>
                  <td className="num px-2 py-2.5 text-right text-muted">{match.deaths}</td>
                  <td className="num px-2 py-2.5 text-right text-muted">{kd.toFixed(2)}</td>
                  <td className="num px-2 py-2.5 text-right text-ink">
                    {match.aim_score === null || match.aim_score === undefined ? "–" : match.aim_score.toFixed(0)}
                  </td>
                  <td className="px-2 py-2.5 text-right text-caption">
                    <span className={result === "win" ? "text-good" : result === "loss" ? "text-bad" : "text-dim"}>
                      {result === "win" ? "win" : result === "loss" ? "loss" : "draw"}
                    </span>
                  </td>
                  <td className="py-2.5 pl-2 text-right">
                    <Link href={`/matches/${match.match_id}`} aria-label={`Open ${match.map}`}
                      className="text-dim hover:text-ink"><ArrowUpRight size={14} /></Link>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** The filter's "last N days" is measured from the newest match, so the table does not depend on
 * the wall clock (a pure render: no Date.now in the body). */
function referenceTime(matches: PlayerMatch[] | null): number {
  if (!matches || !matches.length) return 0;
  return Math.max(...matches.map((match) => new Date(match.played_at).getTime()));
}