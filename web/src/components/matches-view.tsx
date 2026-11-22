"use client";

import { ArrowUpRight, Filter } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useState, useEffect } from "react";

import { useAuth } from "@/components/auth-provider";
import { SourceIcon } from "@/components/source-icon";
import { api } from "@/lib/api";
import type { PlayerMatch } from "@/lib/types";

type Filter = { map: string; result: "all" | "win" | "loss"; days: "all" | "30" | "7" };

const DAYS: Record<Filter["days"], number> = { all: 3650, "30": 30, "7": 7 };

function resultOf(match: PlayerMatch): "win" | "loss" | "draw" {
  if (match.winner === "draw") return "draw";
  return match.winner === match.team ? "win" : "loss";
}

function kdOf(match: PlayerMatch): number {
  return match.deaths ? match.kills / match.deaths : match.kills;
}

function scoreOf(match: PlayerMatch): number {
  return match.team === "a" ? match.score_a : match.score_b;
}

type Column = {
  id: string;
  label: string;
  title: string;
  higher: boolean;
  value: (match: PlayerMatch) => number | string | null;
};

/** ก้อน 2 (sitemap §3.3): Map · Date · Score · Rating · K · D · K/D · Aim · Utility · Source. */
export const MATCH_COLUMNS: Column[] = [
  { id: "map", label: "Map", title: "Map", higher: true, value: (m) => m.map },
  { id: "date", label: "Date", title: "Date played", higher: true,
    value: (m) => new Date(m.played_at).getTime() },
  { id: "score", label: "Score", title: "Score, team a : team b", higher: true, value: scoreOf },
  { id: "rating", label: "Rating", title: "Rating 1.0", higher: true,
    value: (m) => m.rating ?? null },
  { id: "kills", label: "K", title: "Kills", higher: true, value: (m) => m.kills },
  { id: "deaths", label: "D", title: "Deaths", higher: false, value: (m) => m.deaths },
  { id: "kd", label: "K/D", title: "Kill / death", higher: true, value: kdOf },
  { id: "aim", label: "Aim", title: "Aim score 0–100", higher: true,
    value: (m) => m.aim_score ?? null },
  { id: "utility", label: "Utility", title: "Utility score 0–100", higher: true,
    value: (m) => m.utility_score ?? null },
  { id: "source", label: "Source", title: "Where the demo came from", higher: true,
    value: (m) => m.source ?? "upload" },
];

function num(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined || Number.isNaN(value)
    ? "–" : value.toFixed(digits);
}

/** A 0–100 value as a value + a thin bar, so a column of them reads at a glance. */
function MiniBar({ value }: { value: number | null | undefined }) {
  const width = typeof value === "number" ? Math.max(0, Math.min(100, value)) : 0;
  return (
    <span className="flex flex-col items-end gap-1">
      <span className="num leading-none">{typeof value === "number" ? value.toFixed(0) : "–"}</span>
      <span className="h-[3px] w-9 bg-white/[0.07]" aria-hidden>
        <span className="block h-full bg-ink/70" style={{ width: `${width}%` }} />
      </span>
    </span>
  );
}

/** The matches table: our matches only (the product has no public match list, §9). */
export function MatchesView({ initialQuery = "" }: { initialQuery?: string }) {
  const { me, loading } = useAuth();
  const router = useRouter();
  const [matches, setMatches] = useState<PlayerMatch[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>({ map: "all", result: "all", days: "all" });
  const [query, setQuery] = useState(initialQuery);
  const [sort, setSort] = useState<{ id: string; dir: 1 | -1 }>({ id: "date", dir: -1 });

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
    const kept = (matches ?? []).filter((match) => {
      if (filter.map !== "all" && match.map !== filter.map) return false;
      if (filter.result !== "all" && resultOf(match) !== filter.result) return false;
      const age = (now - new Date(match.played_at).getTime()) / 86_400_000;
      if (age > DAYS[filter.days]) return false;
      if (needle && !match.map.replace(/^de_/, "").includes(needle)
        && !`${match.score_a}:${match.score_b}`.includes(needle)) return false;
      return true;
    });
    const column = MATCH_COLUMNS.find((entry) => entry.id === sort.id) ?? MATCH_COLUMNS[1];
    return [...kept].sort((a, b) => {
      const left = column.value(a);
      const right = column.value(b);
      if (left === null && right === null) return 0;
      if (left === null) return 1;
      if (right === null) return -1;
      if (typeof left === "string" || typeof right === "string") {
        return String(left).localeCompare(String(right)) * sort.dir;
      }
      return (left - right) * sort.dir;
    });
  }, [matches, filter, query, sort]);

  if (loading || matches === null) {
    return <div className="mt-stack h-64 animate-pulse bg-white/[0.03]" />;
  }
  if (error) {
    return <p className="mt-stack text-body text-bad">{error}</p>;
  }
  if (!matches.length) {
    return (
      <div className="mt-section border-t border-line pt-10">
        <h1 className="display text-display text-ink">No matches yet</h1>
        <p className="mt-2 max-w-lg text-body-lg text-muted">
          Upload a demo and the match appears here with its replay, team analysis and coach.
        </p>
        <Link href="/upload" className="btn-primary mt-stack text-body">Upload a demo</Link>
      </div>
    );
  }

  const toggle = (column: Column) => setSort((current) => current.id === column.id
    ? { id: column.id, dir: current.dir === 1 ? -1 : 1 }
    : { id: column.id, dir: column.higher ? -1 : 1 });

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
        <table className="w-full min-w-[760px] border-collapse text-left">
          <thead>
            <tr className="text-caption text-dim">
              {MATCH_COLUMNS.map((column) => {
                const active = sort.id === column.id;
                return (
                  <th key={column.id} scope="col"
                    className="px-1.5 pb-2 text-right font-normal first:pl-0 first:text-left last:pr-0"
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
              <th scope="col" className="w-6 pb-2"><span className="sr-only">Open</span></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((match) => {
              const result = resultOf(match);
              const date = new Date(match.played_at).toLocaleDateString("en-GB", {
                day: "2-digit", month: "short", year: "numeric",
              });
              const went = (event: React.MouseEvent | React.KeyboardEvent) => {
                // let a real link / button do its own thing, and a ctrl-click open a new tab
                if ((event.target as HTMLElement).closest("a,button")) return;
                if (event.type === "click" && (event as React.MouseEvent).metaKey) return;
                router.push(`/matches/${match.match_id}`);
              };
              return (
                <tr key={match.match_id} onClick={went}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      router.push(`/matches/${match.match_id}`);
                    }
                  }}
                  tabIndex={0}
                  className="cursor-pointer border-t border-line text-body transition-colors hover:bg-white/[0.03] focus-visible:bg-white/[0.04]">
                  <td className="py-2 pr-2 pl-0">
                    <Link href={`/matches/${match.match_id}`}
                      className="capitalize text-ink hover:text-signal">
                      {match.map.replace(/^de_/, "")}
                    </Link>
                  </td>
                  <td className="num px-1.5 py-2 text-right text-muted">{date}</td>
                  <td className="num px-1.5 py-2 text-right">
                    <span className={result === "win" ? "text-good" : result === "loss" ? "text-bad" : "text-muted"}>
                      {match.score_a} : {match.score_b}
                    </span>
                  </td>
                  <td className="num px-1.5 py-2 text-right text-ink">{num(match.rating, 2)}</td>
                  <td className="num px-1.5 py-2 text-right text-ink">{match.kills}</td>
                  <td className="num px-1.5 py-2 text-right text-muted">{match.deaths}</td>
                  <td className="num px-1.5 py-2 text-right text-muted">{num(kdOf(match), 2)}</td>
                  <td className="num px-1.5 py-2 text-right text-ink"><MiniBar value={match.aim_score} /></td>
                  <td className="num px-1.5 py-2 text-right text-ink"><MiniBar value={match.utility_score} /></td>
                  <td className="px-1.5 py-2 text-right"><SourceIcon source={match.source} /></td>
                  <td className="py-2 pl-2 pr-0 text-right">
                    <ArrowUpRight size={14} className="ml-auto text-dim" aria-hidden />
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
