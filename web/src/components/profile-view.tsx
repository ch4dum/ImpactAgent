"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";

import { useAuth } from "@/components/auth-provider";
import { api, ApiError } from "@/lib/api";
import { teamName } from "@/lib/format";
import type { PlayerMatch } from "@/lib/types";

type Teammate = {
  steam_id: string;
  name: string;
  matches: number;
  wins: number;
  win_pct: number;
  kills: number;
  deaths: number;
  kd: number | null;
};

type CrossMetrics = {
  steam_id: string;
  matches: number;
  metrics: Record<string, number | null> & { aim_score?: number | null; aim_score_matches?: number };
};

type Props = { steamId: string };

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "history", label: "Match History" },
  { id: "maps", label: "Maps" },
  { id: "teammates", label: "Teammates" },
] as const;
type TabId = (typeof TABS)[number]["id"];

function pct(value: number | null | undefined, digits = 0): string {
  return value === null || value === undefined || Number.isNaN(value)
    ? "–" : `${(value * 100).toFixed(digits)}%`;
}

function num(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined || Number.isNaN(value) ? "–" : value.toFixed(digits);
}

/** Profile (§A): Overview / Match History / Maps / Teammates, from the player API. */
export function ProfileView({ steamId }: Props) {
  const { me } = useAuth();
  const [tab, setTab] = useState<TabId>("overview");
  const [profile, setProfile] = useState<{ persona_name: string | null; avatar_url: string | null } | null>(null);
  const [totals, setTotals] = useState<{ matches: number; kills: number; deaths: number; assists: number } | null>(null);
  const [metrics, setMetrics] = useState<CrossMetrics | null>(null);
  const [matches, setMatches] = useState<PlayerMatch[] | null>(null);
  const [teammates, setTeammates] = useState<Teammate[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api<{ profile: { persona_name: string | null; avatar_url: string | null }; totals: typeof totals }>(`/players/${steamId}`),
      api<CrossMetrics>(`/players/${steamId}/metrics?last_n=30`),
      api<{ matches: PlayerMatch[] }>(`/players/${steamId}/matches?limit=30`),
    ])
      .then(([who, cross, history]) => {
        if (cancelled) return;
        setProfile(who.profile);
        setTotals(who.totals);
        setMetrics(cross);
        setMatches(history.matches);
      })
      .catch((exc: unknown) => {
        if (cancelled) return;
        const status = exc instanceof ApiError ? exc.status : 0;
        setError(status === 404 ? "No profile for this player (or they hid their data)."
          : status === 0 ? "The API did not answer." : "The profile could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [steamId]);

  useEffect(() => {
    if (tab !== "teammates" || teammates) return;
    let cancelled = false;
    api<{ teammates: Teammate[] }>(`/players/${steamId}/teammates?last_n=30`)
      .then((body) => {
        if (!cancelled) setTeammates(body.teammates);
      })
      .catch(() => {
        if (!cancelled) setTeammates([]);
      });
    return () => {
      cancelled = true;
    };
  }, [steamId, tab, teammates]);

  const history = useMemo(() => matches ?? [], [matches]);
  const wins = history.filter((match) => match.winner === match.team).length;
  const winRate = history.length ? wins / history.length : null;
  const kd = totals && totals.deaths ? totals.kills / totals.deaths : null;
  const aim = metrics?.metrics.aim_score ?? null;
  const impact = metrics?.metrics.impact ?? null;
  const kast = metrics?.metrics.kast ?? null;
  const adr = metrics?.metrics.adr ?? null;

  const byMap = useMemo(() => {
    const groups = new Map<string, PlayerMatch[]>();
    for (const match of history) {
      groups.set(match.map, [...(groups.get(match.map) ?? []), match]);
    }
    return [...groups.entries()].map(([map, rows]) => {
      const won = rows.filter((row) => row.winner === row.team).length;
      const kills = rows.reduce((sum, row) => sum + row.kills, 0);
      const deaths = rows.reduce((sum, row) => sum + row.deaths, 0);
      const aims = rows.map((row) => row.aim_score).filter((value): value is number => value !== null);
      return {
        map, matches: rows.length, winPct: won / rows.length,
        kd: deaths ? kills / deaths : kills,
        aim: aims.length ? aims.reduce((sum, value) => sum + value, 0) / aims.length : null,
      };
    }).sort((a, b) => b.matches - a.matches);
  }, [history]);

  if (error) {
    return <p className="mt-8 text-[14px] text-muted">{error}</p>;
  }
  if (!profile || !metrics || matches === null) {
    return <div className="mt-6 h-64 animate-pulse bg-white/[0.03]" />;
  }

  return (
    <div>
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-5">
        <div className="flex items-center gap-4">
          {profile.avatar_url ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={profile.avatar_url} alt="" className="h-14 w-14 rounded-full object-cover" />
          ) : (
            <span className="flex h-14 w-14 items-center justify-center rounded-full bg-white/[0.06] text-[18px] text-ink">
              {(profile.persona_name ?? "?").slice(0, 1).toUpperCase()}
            </span>
          )}
          <div>
            <h1 className="display text-[32px] text-ink sm:text-[40px]">{profile.persona_name ?? "Player"}</h1>
            <p className="mt-1 text-[12px] text-dim">
              {totals?.matches ?? 0} matches · {metrics.matches} in the last 30 ·{" "}
              {me?.steam_id === steamId ? "this is you" : "profile"}
            </p>
          </div>
        </div>
        <div className="flex gap-6 text-[12px] text-muted">
          <Stat label="Win rate" value={pct(winRate)} />
          <Stat label="K/D" value={num(kd, 2)} />
          <Stat label="Aim" value={num(aim, 0)} />
          <Stat label="Impact" value={impact === null ? "–" : `${impact > 0 ? "+" : ""}${num(impact, 1)}`} />
        </div>
      </header>

      <nav className="mt-4 flex gap-5 border-b border-line" aria-label="Profile tabs">
        {TABS.map((item) => (
          <button key={item.id} type="button" onClick={() => setTab(item.id)}
            aria-current={tab === item.id ? "page" : undefined}
            className={`-mb-px border-b-2 pb-2 text-[13px] transition-colors ${
              tab === item.id ? "border-signal text-ink" : "border-transparent text-muted hover:text-ink"}`}>
            {item.label}
          </button>
        ))}
      </nav>

      {tab === "overview" ? (
        <div className="mt-6 grid gap-8 lg:grid-cols-[minmax(0,1fr)_320px]">
          <div>
            <h2 className="text-[13px] text-ink">Last 30 matches</h2>
            <dl className="mt-3 grid grid-cols-2 gap-x-8 gap-y-4 sm:grid-cols-3">
              <Figure label="Aim score" value={num(aim, 0)} hint={metrics.metrics.aim_score_matches ? `mean of ${metrics.metrics.aim_score_matches} matches` : "not enough evidence"} />
              <Figure label="Impact / round" value={impact === null ? "–" : `${impact > 0 ? "+" : ""}${num(impact, 2)}`} hint="win probability points" />
              <Figure label="KAST" value={pct(kast)} hint="kill, assist, survive or trade" />
              <Figure label="ADR" value={num(adr, 0)} hint="damage per round" />
              <Figure label="K/D" value={num(kd, 2)} hint={`${totals?.kills ?? 0} kills · ${totals?.deaths ?? 0} deaths`} />
              <Figure label="Win rate" value={pct(winRate)} hint={`${wins}/${history.length} matches`} />
            </dl>
            <p className="mt-6 text-[11px] leading-relaxed text-dim">
              The averages are the last 30 matches with a value (Aim: the mean of the per-match
              scores). Percentages never average across players: the API combines them as Σnum/Σden.
            </p>
          </div>
          <div>
            <h2 className="text-[13px] text-ink">Recent</h2>
            <ul className="mt-2 divide-y divide-line">
              {history.slice(0, 6).map((match) => (
                <li key={match.match_id}>
                  <Link href={`/matches/${match.match_id}`}
                    className="flex items-baseline justify-between gap-3 py-2 text-[12px] text-muted hover:text-ink">
                    <span className="capitalize">{match.map.replace(/^de_/, "")}</span>
                    <span className={`num ${match.winner === match.team ? "text-good" : "text-bad"}`}>
                      {match.score_a} : {match.score_b}
                    </span>
                    <span className="num text-[11px] text-dim">{match.kills}/{match.deaths}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {tab === "history" ? (
        <History rows={history} />
      ) : null}

      {tab === "maps" ? (
        <div className="mt-6 overflow-x-auto">
          <table className="w-full min-w-[520px] text-left">
            <thead>
              <tr className="text-[11px] text-dim">
                <th className="pb-2 pr-3 font-normal">Map</th>
                <th className="px-2 pb-2 text-right font-normal">Matches</th>
                <th className="px-2 pb-2 text-right font-normal">Win rate</th>
                <th className="px-2 pb-2 text-right font-normal">K/D</th>
                <th className="px-2 pb-2 text-right font-normal">Aim</th>
              </tr>
            </thead>
            <tbody>
              {byMap.map((row) => (
                <tr key={row.map} className="border-t border-line text-[13px]">
                  <td className="py-2 pr-3 capitalize text-ink">{row.map.replace(/^de_/, "")}</td>
                  <td className="num px-2 py-2 text-right text-muted">{row.matches}</td>
                  <td className="num px-2 py-2 text-right text-ink">{pct(row.winPct)}</td>
                  <td className="num px-2 py-2 text-right text-muted">{num(row.kd, 2)}</td>
                  <td className="num px-2 py-2 text-right text-muted">{row.aim === null ? "–" : num(row.aim, 0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}

      {tab === "teammates" ? (
        teammates === null ? (
          <div className="mt-6 h-32 animate-pulse bg-white/[0.03]" />
        ) : teammates.length === 0 ? (
          <p className="mt-6 text-[13px] text-muted">No teammates in the last 30 matches.</p>
        ) : (
          <ul className="mt-4 divide-y divide-line">
            {teammates.map((mate) => (
              <li key={mate.steam_id} className="flex items-baseline justify-between gap-4 py-2.5 text-[13px]">
                <span className="truncate text-ink">{mate.name}</span>
                <span className="num shrink-0 text-[11px] text-dim">
                  {mate.matches} matches · <span className={mate.win_pct >= 50 ? "text-good" : "text-muted"}>{mate.win_pct.toFixed(0)}%</span>
                  {" · "}K/D {mate.kd === null ? "–" : mate.kd.toFixed(2)}
                </span>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="num text-[20px] leading-none text-ink">{value}</p>
      <p className="mt-1 text-[10px] text-dim">{label}</p>
    </div>
  );
}

function Figure({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className="border-t border-line pt-2">
      <dt className="text-[11px] text-dim">{label}</dt>
      <dd className="num mt-1 text-[24px] leading-none text-ink">{value}</dd>
      <p className="mt-1 text-[10px] text-dim">{hint}</p>
    </div>
  );
}

function History({ rows }: { rows: PlayerMatch[] }) {
  if (!rows.length) {
    return <p className="mt-6 text-[13px] text-muted">No matches yet.</p>;
  }
  return (
    <div className="mt-6 overflow-x-auto">
      <table className="w-full min-w-[640px] text-left">
        <thead>
          <tr className="text-[11px] text-dim">
            <th className="pb-2 pr-3 font-normal">Map</th>
            <th className="px-2 pb-2 font-normal">Date</th>
            <th className="px-2 pb-2 text-right font-normal">Score</th>
            <th className="px-2 pb-2 text-right font-normal">Team</th>
            <th className="px-2 pb-2 text-right font-normal">K</th>
            <th className="px-2 pb-2 text-right font-normal">D</th>
            <th className="px-2 pb-2 text-right font-normal">A</th>
            <th className="px-2 pb-2 text-right font-normal">Aim</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((match) => (
            <tr key={match.match_id} className="border-t border-line text-[13px] hover:bg-white/[0.03]">
              <td className="py-2 pr-3 text-ink">
                <Link href={`/matches/${match.match_id}`} className="capitalize hover:text-signal">
                  {match.map.replace(/^de_/, "")}
                </Link>
              </td>
              <td className="px-2 py-2 text-muted">
                {new Date(match.played_at).toLocaleDateString("en-GB", { day: "2-digit", month: "short" })}
              </td>
              <td className={`num px-2 py-2 text-right ${match.winner === match.team ? "text-good" : "text-bad"}`}>
                {match.score_a} : {match.score_b}
              </td>
              <td className="px-2 py-2 text-right text-[11px] text-dim">{teamName(match.team)}</td>
              <td className="num px-2 py-2 text-right text-ink">{match.kills}</td>
              <td className="num px-2 py-2 text-right text-muted">{match.deaths}</td>
              <td className="num px-2 py-2 text-right text-muted">{match.assists}</td>
              <td className="num px-2 py-2 text-right text-muted">
                {match.aim_score === null ? "–" : match.aim_score.toFixed(0)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
