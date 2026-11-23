"use client";

import { Upload } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { AimPanel, InsightBlock, LatestMatchCard, teamLine } from "@/components/match-summary";
import { RatingBars } from "@/components/ratings";
import { api, ApiError } from "@/lib/api";
import { countLabel } from "@/lib/format";
import { useMatchInsight } from "@/lib/insight";
import { matchesCount, ratingValuesFrom } from "@/lib/ratings";
import type { PlayerMatch } from "@/lib/types";

type Teammate = {
  name: string;
  matches: number;
  wins: number;
  win_pct: number;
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
  const latest = history[0] ?? null;
  const isMe = me?.steam_id === steamId;
  const insight = useMatchInsight(latest?.match_id ?? null, {
    me: isMe,
    playerName: latest?.name ?? null,
    team: latest?.team ?? null,
  });
  const wins = history.filter((match) => match.winner === match.team).length;
  const winRate = history.length ? wins / history.length : null;
  const kd = totals && totals.deaths ? totals.kills / totals.deaths : null;
  const impact = metrics?.metrics.impact ?? null;
  const kast = metrics?.metrics.kast ?? null;
  const adr = metrics?.metrics.adr ?? null;
  // ก้อน 1: the five ratings as bars, the mean of the per-match scores (`cross_match: mean`)
  const ratings = useMemo(() => ratingValuesFrom((id) => {
    const value = metrics?.metrics[id];
    return typeof value === "number" ? value : null;
  }, (id) => matchesCount(metrics?.metrics, id)), [metrics]);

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
    return <p className="mt-stack-lg text-body-lg text-muted">{error}</p>;
  }
  if (!profile || !metrics || matches === null) {
    return <div className="mt-stack h-64 animate-pulse bg-white/[0.03]" />;
  }

  return (
    <div>
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-5">
        <div className="flex items-center gap-4">
          {profile.avatar_url ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={profile.avatar_url} alt="" className="h-14 w-14 rounded-full object-cover" />
          ) : (
            <span className="flex h-14 w-14 items-center justify-center rounded-full bg-white/[0.06] text-title-lg text-ink">
              {(profile.persona_name ?? "?").slice(0, 1).toUpperCase()}
            </span>
          )}
          <div>
            <h1 className="display text-display-sm text-ink sm:text-display">{profile.persona_name ?? "Player"}</h1>
            <p className="mt-1 text-caption text-dim">
              {countLabel(totals?.matches ?? 0, "match", "matches")}
              {metrics.matches !== (totals?.matches ?? 0)
                ? ` · ${countLabel(metrics.matches, "match", "matches")} in the last 30`
                : null}
              {" · "}{isMe ? "this is you" : "profile"}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-end gap-stack text-caption text-muted">
          <Stat label="Win rate" value={pct(winRate)} />
          <Stat label="K/D" value={num(kd, 2)} />
          <Stat label="Impact" value={impact === null ? "–" : `${impact > 0 ? "+" : ""}${num(impact, 1)}`} />
        </div>
      </header>

      {(totals?.matches ?? 0) > 0 ? (
        <section className="mt-stack border-t border-line pt-4" aria-label="Ratings">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-caption text-dim">
              Ratings · last {countLabel(metrics.matches, "match", "matches")}
            </h2>
            <p className="text-micro text-dim">0–100 · ± points per round · our own formulas</p>
          </div>
          <div className="mt-3">
            <RatingBars ratings={ratings} />
          </div>
        </section>
      ) : null}

      <nav className="mt-4 flex gap-5 border-b border-line" aria-label="Profile tabs">
        {TABS.map((item) => (
          <button key={item.id} type="button" onClick={() => setTab(item.id)}
            aria-current={tab === item.id ? "page" : undefined}
            className={`-mb-px border-b-2 pb-2 text-body transition-colors ${
              tab === item.id ? "border-signal text-ink" : "border-transparent text-muted hover:text-ink"}`}>
            {item.label}
          </button>
        ))}
      </nav>

      {tab === "overview" ? (
        history.length === 0 ? (
          <EmptyProfile isMe={isMe} />
        ) : history.length < 3 ? (
          <LowDataProfile latest={latest} insight={insight} isMe={isMe}
            kd={kd} winRate={winRate} wins={wins} adr={adr} kast={kast} impact={impact}
            matches={history.length} />
        ) : (
          <div className="mt-stack grid gap-stack-lg lg:grid-cols-[minmax(0,1fr)_320px]">
            <div>
              <h2 className="text-body text-ink">Last 30 matches</h2>
              <dl className="mt-3 grid grid-cols-2 gap-x-stack-lg gap-y-4 sm:grid-cols-3">
                <Figure label="Aim score" value={num(metrics.metrics.aim_score ?? null, 0)} hint={metrics.metrics.aim_score_matches ? `mean of ${countLabel(metrics.metrics.aim_score_matches, "match", "matches")}` : "not enough evidence"} />
                <Figure label="Impact / round" value={impact === null ? "–" : `${impact > 0 ? "+" : ""}${num(impact, 2)}`} hint="win probability points" />
                <Figure label="KAST" value={pct(kast)} hint="kill, assist, survive or trade" />
                <Figure label="ADR" value={num(adr, 0)} hint="damage per round" />
                <Figure label="K/D (career)" value={num(kd, 2)} hint={`${totals?.kills ?? 0} kills · ${totals?.deaths ?? 0} deaths`} />
                <Figure label="Win rate" value={pct(winRate)} hint={`${wins} of ${countLabel(history.length, "match", "matches")}`} />
              </dl>
              <p className="mt-stack text-caption leading-relaxed text-dim">
                Averages over the last 30 matches with a value; the ratings above are the mean of
                the per-match scores. Percentages combine every round behind them, never an average
                of averages.
              </p>
            </div>
            <div>
              <h2 className="text-body text-ink">Recent</h2>
              <ul className="mt-2 divide-y divide-line">
                {history.slice(0, 6).map((match) => (
                  <li key={match.match_id}>
                    <Link href={`/matches/${match.match_id}`}
                      className="flex items-baseline justify-between gap-3 py-2 text-caption text-muted hover:text-ink">
                      <span className="capitalize">{match.map.replace(/^de_/, "")}</span>
                      <span className={`num ${match.winner === match.team ? "text-good" : "text-bad"}`}>
                        {match.score_a} : {match.score_b}
                      </span>
                      <span className="num text-caption text-dim">{match.kills}/{match.deaths}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        )
      ) : null}

      {tab === "history" ? (
        <History rows={history} isYou={isMe} />
      ) : null}

      {tab === "maps" ? (
        <div className="mt-stack overflow-x-auto">
          <table className="w-full min-w-[520px] text-left">
            <thead>
              <tr className="text-caption text-dim">
                <th className="pb-2 pr-3 font-normal">Map</th>
                <th className="px-2 pb-2 text-right font-normal">Matches</th>
                <th className="px-2 pb-2 text-right font-normal">Win rate</th>
                <th className="px-2 pb-2 text-right font-normal">K/D</th>
                <th className="px-2 pb-2 text-right font-normal">Aim</th>
              </tr>
            </thead>
            <tbody>
              {byMap.map((row) => (
                <tr key={row.map} className="border-t border-line text-body">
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
          <div className="mt-stack h-32 animate-pulse bg-white/[0.03]" />
        ) : teammates.length === 0 ? (
          <p className="mt-stack text-body text-muted">No teammates in the last 30 matches.</p>
        ) : (
          <ul className="mt-4 divide-y divide-line">
            {teammates.map((mate) => (
              <li key={mate.name} className="flex items-baseline justify-between gap-4 py-2.5 text-body">
                <span className="truncate text-ink">{mate.name}</span>
                <span className="num shrink-0 text-caption text-dim">
                  {countLabel(mate.matches, "match", "matches")} · <span className={mate.win_pct >= 50 ? "text-good" : "text-muted"}>{mate.win_pct.toFixed(0)}%</span>

                </span>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}

function LowDataProfile({ latest, insight, isMe, kd, winRate, wins, adr, kast, impact, matches }: {
  latest: PlayerMatch;
  insight: ReturnType<typeof useMatchInsight>;
  isMe: boolean;
  kd: number | null;
  winRate: number | null;
  wins: number;
  adr: number | null;
  kast: number | null;
  impact: number | null;
  matches: number;
}) {
  return (
    <div className="mt-stack grid gap-stack lg:grid-cols-[minmax(0,1fr)_320px] lg:gap-stack-lg">
      <div className="flex flex-col gap-stack">
        <LatestMatchCard match={latest} isYou={isMe}
          eyebrow={isMe && matches === 1 ? "Your match" : "Latest match"} />
        <dl className="grid grid-cols-2 gap-x-stack-lg gap-y-4 sm:grid-cols-4">
          <Figure label="K/D (career)" value={num(kd, 2)} hint="all matches so far" />
          <Figure label="Win rate" value={pct(winRate)} hint={`${wins} of ${countLabel(matches, "match", "matches")}`} />
          <Figure label="KAST" value={pct(kast)} hint="kill, assist, survive or trade" />
          <Figure label="ADR" value={num(adr, 0)} hint="damage per round" />
          <Figure label="Impact / round" value={impact === null ? "–" : `${impact > 0 ? "+" : ""}${num(impact, 1)}`} hint="win probability points" />
        </dl>
      </div>
      <aside className="flex flex-col gap-stack">
        <InsightBlock match={latest} insight={insight} />
        <AimPanel match={latest} note="this match · more matches make the profile mean something" />
        {isMe ? (
          <div className="border-t border-line pt-4">
            <Link href="/upload" className="btn-primary w-full text-caption">
              <Upload size={14} /> Upload another demo
            </Link>
            <p className="mt-2 text-micro leading-relaxed text-dim">
              {matches === 1 ? "One match in." : `${matches} matches in.`} The summary across matches
              appears at three.
            </p>
          </div>
        ) : null}
      </aside>
    </div>
  );
}

function EmptyProfile({ isMe }: { isMe: boolean }) {
  return (
    <div className="mt-stack-lg border border-line px-6 py-8 sm:px-10 sm:py-12">
      <p className="text-caption text-dim">No matches yet</p>
      <h2 className="display mt-2 max-w-[20ch] text-display-sm text-ink sm:text-display">
        {isMe ? "Your first demo fills this page" : "This player has no recorded matches"}
      </h2>
      <p className="mt-3 max-w-[52ch] text-lead leading-relaxed text-muted">
        {isMe
          ? "Upload one match and this page gets the aim score, the K/D, the maps and the teammates you win with."
          : "When they upload a match, their aim score, K/D and map history appear here."}
      </p>
      {isMe ? (
        <Link href="/upload" className="btn-primary mt-stack text-caption">
          <Upload size={14} /> Upload a demo
        </Link>
      ) : null}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="num text-heading leading-none text-ink">{value}</p>
      <p className="mt-1 text-micro text-dim">{label}</p>
    </div>
  );
}

function Figure({ label, value, hint }: { label: string; value: string; hint: string }) {
  return (
    <div className="border-t border-line pt-2">
      <dt className="text-caption text-dim">{label}</dt>
      <dd className="num mt-1 text-heading-lg leading-none text-ink">{value}</dd>
      <p className="mt-1 text-micro text-dim">{hint}</p>
    </div>
  );
}

function History({ rows, isYou }: { rows: PlayerMatch[]; isYou: boolean }) {
  if (!rows.length) {
    return <p className="mt-stack text-body text-muted">No matches yet.</p>;
  }
  return (
    <div className="mt-stack overflow-x-auto">
      <table className="w-full min-w-[640px] text-left">
        <thead>
          <tr className="text-caption text-dim">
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
            <tr key={match.match_id} className="border-t border-line text-body hover:bg-white/[0.03]">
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
              <td className="px-2 py-2 text-right text-caption text-dim">
                {teamLine(match, isYou)}
              </td>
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
