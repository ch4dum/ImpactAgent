"use client";

import { ArrowLeft, Loader2, MessageSquare, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import { useAuth } from "@/components/auth-provider";
import { CoachPanel } from "@/components/coach/coach-panel";
import { DetailsView } from "@/components/match/details-view";
import { ImpactView } from "@/components/match/impact-view";
import { PlayerStats } from "@/components/match/player-stats";
import { ReplayView } from "@/components/match/replay-view";
import { RoundBand, type BandRound } from "@/components/match/round-band";
import { RoundDetail } from "@/components/match/round-detail";
import { Scoreboard } from "@/components/match/scoreboard";
import { TeamHighlights, TeamView } from "@/components/match/team-view";
import { api, ApiError } from "@/lib/api";
import { API_URL, COACH_NAME } from "@/lib/env";
import { matchDate, teamName } from "@/lib/format";
import { playerRows } from "@/lib/match";
import type {
  FindingsResponse,
  Kill,
  Match,
  MatchResponse,
  Player,
  PlayerFindings,
  RegistryMetric,
  Round,
  WpResponse,
} from "@/lib/types";
import { readQuery, subscribeQuery, useQueryParam, writeQuery } from "@/lib/use-query";

type Props = { matchId: string };

/** The tabs that exist today; details / impact arrive with the next slices. */
export const MATCH_TABS = [
  { id: "overview", label: "Overview" },
  { id: "replay", label: "Replay" },
  { id: "team", label: "Team" },
  { id: "details", label: "Details" },
  { id: "impact", label: "Impact" },
] as const;
type TabId = (typeof MATCH_TABS)[number]["id"];

type PlayerRound = {
  round_no: number;
  kills: number | null;
  deaths: number | null;
  rating: number | null;
  side: string | null;
};

/** The coach drawer remembers whether you left it open; `?coach=1` is the shareable version. */
const COACH_OPEN_KEY = "ia.coach.open";

function readCoachOpen(): boolean {
  const param = readQuery("coach");
  if (param !== null) return param === "1";
  try {
    return window.localStorage.getItem(COACH_OPEN_KEY) === "1";
  } catch {
    return false;
  }
}

function subscribeCoach(onChange: () => void): () => void {
  const unsubscribe = subscribeQuery(onChange);
  window.addEventListener("popstate", onChange);
  window.addEventListener("storage", onChange);
  return () => {
    unsubscribe();
    window.removeEventListener("popstate", onChange);
    window.removeEventListener("storage", onChange);
  };
}

function rememberCoach(open: boolean): void {
  try {
    window.localStorage.setItem(COACH_OPEN_KEY, open ? "1" : "0");
  } catch {
    // private mode / storage disabled: the drawer still works for this visit
  }
}

function Skeleton() {
  return (
    <div className="space-y-6">
      <div className="h-36 animate-pulse bg-white/[0.03]" />
      <div className="grid gap-section lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="space-y-6">
          <div className="h-52 animate-pulse bg-white/[0.03]" />
          <div className="h-40 animate-pulse bg-white/[0.03]" />
        </div>
        <div className="hidden h-96 animate-pulse bg-white/[0.03] lg:block" />
      </div>
    </div>
  );
}

export function MatchView({ matchId }: Props) {
  const { me } = useAuth();
  const [data, setData] = useState<{ match: Match; players: Player[] } | null>(null);
  const [rounds, setRounds] = useState<Round[]>([]);
  const [wp, setWp] = useState<WpResponse | null>(null);
  const [findings, setFindings] = useState<FindingsResponse | null>(null);
  const [registry, setRegistry] = useState<RegistryMetric[]>([]);
  const [kills, setKills] = useState<Kill[]>([]);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [selectedPlayer, setSelectedPlayer] = useState<string | null>(null);
  const [selectedRound, setSelectedRound] = useState<number | null>(null);
  const [coachDraft, setCoachDraft] = useState("");
  // `useSyncExternalStore` keeps the drawer in step with the URL and with other tabs without a
  // setState-in-effect; the server snapshot is always closed.
  const coachOpen = useSyncExternalStore(subscribeCoach, readCoachOpen, () => false);
  const [roundsByPlayer, setRoundsByPlayer] = useState<Record<string, PlayerRound[]>>({});
  const detailRef = useRef<HTMLDivElement>(null);
  const [tabParam, setTabParam] = useQueryParam("tab", { push: true });
  const tab: TabId = MATCH_TABS.some((item) => item.id === tabParam)
    ? (tabParam as TabId) : "overview";

  const setCoach = useCallback((next: boolean) => {
    rememberCoach(next);
    writeQuery({ coach: next ? "1" : null });
  }, []);
  const openCoach = useCallback(() => setCoach(true), [setCoach]);
  const closeCoach = useCallback(() => setCoach(false), [setCoach]);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api<MatchResponse>(`/matches/${matchId}`),
      api<{ rounds: Round[] }>(`/matches/${matchId}/rounds`),
      api<WpResponse>(`/matches/${matchId}/wp`).catch(() => null),
      api<FindingsResponse>(`/matches/${matchId}/findings`).catch(() => null),
      api<{ metrics: RegistryMetric[] }>("/registry"),
      api<{ kills: Kill[] }>(`/matches/${matchId}/kills`).catch(() => ({ kills: [] })),
    ])
      .then(([match, roundsBody, wpBody, findingsBody, registryBody, killsBody]) => {
        if (cancelled) return;
        setData(match);
        setRounds(roundsBody.rounds);
        setWp(wpBody);
        setFindings(findingsBody);
        setRegistry(registryBody.metrics);
        setKills(killsBody.kills);
        setSelectedRound((current) => current ?? roundsBody.rounds[0]?.round_no ?? null);
      })
      .catch((exc: unknown) => {
        if (cancelled) return;
        const status = exc instanceof ApiError ? exc.status : 0;
        setError({
          status,
          message:
            status === 404
              ? "This match does not exist, or it was removed."
              : status === 0
                ? "The API did not answer. Is it running?"
                : "The match could not be loaded.",
        });
      });
    return () => {
      cancelled = true;
    };
  }, [matchId]);

  const rows = useMemo(() => (data ? playerRows(data.players) : []), [data]);
  const youRow = useMemo(
    () => rows.find((row) => row.player.steam_id !== null && row.player.steam_id === me?.steam_id) ?? null,
    [rows, me?.steam_id],
  );
  const mvpLabel = findings?.mvp ?? null;
  const mvpRow = useMemo(
    () => (mvpLabel ? rows.find((row) => row.player.label === mvpLabel) ?? null : null),
    [rows, mvpLabel],
  );
  const activeRow = useMemo(() => {
    if (selectedPlayer) {
      const hit = rows.find((row) => row.key === selectedPlayer);
      if (hit) return hit;
    }
    return youRow ?? mvpRow ?? rows[0] ?? null;
  }, [rows, selectedPlayer, youRow, mvpRow]);
  const activeFindings: PlayerFindings | null =
    findings && activeRow?.player.label ? findings.players[activeRow.player.label] ?? null : null;
  const activeSteam = activeRow?.player.steam_id ?? null;
  const playerRounds = activeSteam ? roundsByPlayer[activeSteam] ?? [] : [];

  useEffect(() => {
    if (!activeSteam || roundsByPlayer[activeSteam]) return;
    let cancelled = false;
    api<{ rounds: PlayerRound[] }>(`/matches/${matchId}/players/${activeSteam}`)
      .then((body) => {
        if (cancelled) return;
        setRoundsByPlayer((prev) => ({ ...prev, [activeSteam]: body.rounds }));
      })
      .catch(() => {
        if (cancelled) return;
        setRoundsByPlayer((prev) => ({ ...prev, [activeSteam]: [] }));
      });
    return () => {
      cancelled = true;
    };
  }, [activeSteam, matchId, roundsByPlayer]);

  if (error) {
    return (
      <div className="mx-auto max-w-md py-24 text-center">
        <TriangleAlert className="mx-auto text-bad" size={22} />
        <h1 className="mt-4 text-heading text-ink">Match not available</h1>
        <p className="mt-2 text-body-lg text-muted">{error.message}</p>
        <Link href="/" className="btn-line mt-block text-body">
          <ArrowLeft size={14} /> Back
        </Link>
      </div>
    );
  }
  if (!data) {
    return (
      <div>
        <p className="mb-5 flex items-center gap-2 text-caption text-dim">
          <Loader2 size={13} className="animate-spin" /> loading the match
        </p>
        <Skeleton />
      </div>
    );
  }

  const { match, players } = data;
  const activeTeam = activeRow?.player.team ?? "a";
  const yourTeam = youRow?.player.team ?? null;
  const activeIsYou = Boolean(youRow && activeRow && youRow.key === activeRow.key);
  const date = matchDate(match);
  const teamWon = (team: "a" | "b") => match.winner === team;
  const band: BandRound[] = rounds.map((round) => {
    const roundStat = playerRounds.find((row) => Number(row.round_no) === round.round_no) ?? null;
    const side = activeRow?.player.team
      ? (round.ct_team === activeRow.player.team ? "CT" : "T")
      : round.side_a;
    return {
      round_no: round.round_no,
      won: round.winner_team ? round.winner_team === activeTeam : null,
      side,
      site: round.plant_site,
      plant: Boolean(round.plant_tick),
      defuse: Boolean(round.defuse_tick),
      kills: roundStat?.kills ?? null,
      deaths: roundStat?.deaths ?? null,
      delta: roundStat?.rating ?? null,
    };
  });
  const selected = rounds.find((round) => round.round_no === selectedRound) ?? rounds[0] ?? null;
  const rating = youRow?.player.metrics.all?.hltv_rating?.[0] ?? null;
  const impact = youRow?.player.impact ?? null;

  /** Every round / second reference on the page opens the replay at that moment (§0). */
  const openReplay = (roundNo: number, seconds?: number) => {
    setSelectedRound(roundNo);
    setCoach(false);
    rememberCoach(false);
    // one write: the tab, the round and the time land in a single history entry (back returns
    // to the page as it was, not to an intermediate "replay without a round"); closing the
    // drawer belongs to the same entry
    writeQuery({ tab: "replay", round: String(roundNo), coach: null,
                 t: seconds === undefined ? null : String(Math.max(0, Math.round(seconds))), },
               { push: true });
    if (typeof window !== "undefined") window.scrollTo({ top: 0, behavior: "smooth" });
  };
  /** "Ask the coach about round N" fills the question and opens the drawer on every screen. */
  const askRound = (question: string) => {
    setCoachDraft(question);
    setCoach(true);
  };
  const selectTab = (id: TabId) => {
    setTabParam(id === "overview" ? null : id);
    setCoach(false);
    rememberCoach(false);
  };

  return (
    <div>
      <div className="flex items-center justify-between gap-3 text-caption text-dim">
        <Link href="/" className="flex items-center gap-1.5 transition-colors hover:text-ink">
          <ArrowLeft size={13} /> Home
        </Link>
        <details className="relative">
          <summary className="cursor-pointer list-none text-caption text-muted hover:text-ink [&_summary::-webkit-details-marker]:hidden">
            Export
          </summary>
          <div className="absolute right-0 z-20 mt-2 w-40 border border-line bg-paper p-1">
            <a
              className="block px-2 py-1.5 text-caption text-muted hover:bg-white/5 hover:text-ink"
              href={`${API_URL}/matches/${match.match_id}/export?format=md`}
              target="_blank"
              rel="noreferrer"
            >
              Markdown
            </a>
            <a
              className="block px-2 py-1.5 text-caption text-muted hover:bg-white/5 hover:text-ink"
              href={`${API_URL}/matches/${match.match_id}/export?format=json`}
              target="_blank"
              rel="noreferrer"
            >
              JSON
            </a>
          </div>
        </details>
      </div>

      <header className="mt-4 flex flex-wrap items-end justify-between gap-x-block-lg gap-y-5 pb-5">
        <div className="min-w-0">
          <h1 className="display text-display capitalize text-ink sm:text-display-lg">
            {match.map.replace(/^de_/, "")}
          </h1>
          <p className="mt-1 text-caption text-dim">
            {date.uploaded ? "uploaded " : ""}{date.label} · {match.rounds_played} rounds
          </p>
        </div>

        {/* the score, with the team name and its result on each side, so "ours" is never a guess */}
        <div className="flex items-end gap-3 sm:gap-5">
          {(["a", "b"] as const).map((team, index) => {
            const ours = yourTeam === team;
            const won = match.winner === team;
            const drawn = match.winner !== "a" && match.winner !== "b";
            const tone = drawn ? "text-ink" : won ? "text-good" : "text-bad";
            const result = drawn ? "draw" : won ? "won" : "lost";
            return (
              <div key={team} className={`text-center ${index === 1 ? "order-3" : "order-1"}`}>
                <p className="flex items-center justify-center gap-1.5 text-caption">
                  <span className={`inline-block h-1.5 w-1.5 rounded-full ${ours ? "bg-ink" : "bg-dim"}`}
                    aria-hidden />
                  <span className={ours ? "font-medium text-ink" : "text-muted"}>{teamName(team)}</span>
                </p>
                <p className={`num mt-0.5 text-display-lg leading-none sm:text-display-xl ${tone}`}>
                  {team === "a" ? match.score_a : match.score_b}
                </p>
                <p className={`mt-1 text-micro ${tone}`}>
                  {result}
                  {ours ? <span className="text-muted"> · your team</span> : null}
                </p>
              </div>
            );
          })}
          <span className="num order-2 mb-5 text-heading-lg leading-none text-dim" aria-hidden>:</span>
        </div>

        <div className="max-w-full text-body leading-relaxed">
          {yourTeam ? (
            <>
              <p className={teamWon(yourTeam) ? "text-good" : "text-bad"}>
                {teamWon(yourTeam) ? "You won" : "You lost"}
                <span className="text-muted"> · {teamName(yourTeam)}</span>
              </p>
              <p className="mt-1 text-muted">
                your rating <span className="num text-ink">{typeof rating === "number" ? rating.toFixed(2) : "–"}</span>
                {" · "}impact{" "}
                <span className="num text-ink">
                  {typeof impact === "number" ? `${impact > 0 ? "+" : ""}${impact.toFixed(1)}` : "–"}
                </span>
              </p>
            </>
          ) : (
            <>
              <p className={match.winner === "a" || match.winner === "b" ? "text-good" : "text-muted"}>
                {match.winner === "a" || match.winner === "b"
                  ? `${teamName(match.winner)} won`
                  : "Draw"}
              </p>
              <p className="mt-1 text-muted">
                MVP{" "}
                <span className="text-ink">{mvpRow?.player.name ?? "–"}</span>
                {mvpRow?.player.impact !== null && mvpRow?.player.impact !== undefined ? (
                  <span className="num text-muted"> · impact {mvpRow.player.impact.toFixed(1)}</span>
                ) : null}
              </p>
            </>
          )}
        </div>
      </header>

      <nav aria-label="Match tabs"
        className="sticky top-16 z-30 flex items-stretch -mx-4 border-y border-line bg-paper/95 px-4 backdrop-blur sm:-mx-7 sm:px-7">
        <div className="flex min-w-0 flex-1 items-stretch gap-2.5 overflow-x-auto no-scrollbar sm:gap-5">
          {MATCH_TABS.map((item) => {
            const active = tab === item.id;
            return (
              <button key={item.id} type="button" onClick={() => selectTab(item.id)}
                aria-current={active ? "page" : undefined}
                className={`relative shrink-0 py-3 text-body transition-colors ${active ? "text-ink" : "text-muted hover:text-ink"}`}>
                {item.label}
                <span className="absolute inset-x-0 bottom-0 h-[2px]"
                  style={{ background: active ? "var(--color-signal)" : "transparent" }} />
              </button>
            );
          })}
        </div>
        {/* one clear way into the drawer, in the sticky bar at every width: nothing covers the page */}
        {coachOpen ? null : (
          <div className="flex shrink-0 items-center border-l border-line pl-2 sm:pl-3">
            <button type="button" onClick={openCoach} aria-controls="coach-drawer"
              className="btn-primary !gap-1.5 !px-2 !py-1 text-caption sm:!px-3">
              <MessageSquare size={12} />
              <span className="hidden sm:inline">Ask {COACH_NAME}</span>
              <span className="sm:hidden">Ask</span>
            </button>
          </div>
        )}
      </nav>

      {/* The coach is an overlay drawer, not a third column: Replay and Team get the full width. */}
      <div className="mt-block">
        <div className="min-w-0">
          {tab === "replay" ? (
            <ReplayView matchId={match.match_id} rounds={rounds} yourTeam={yourTeam ?? activeTeam}
              tickrate={match.tickrate} />
          ) : tab === "team" ? (
            <TeamView matchId={match.match_id} map={match.map} onReplay={openReplay} />
          ) : tab === "details" ? (
            <DetailsView rows={rows} registry={registry}
              winner={match.winner as "a" | "b" | "draw"} onSelect={setSelectedPlayer} />
          ) : tab === "impact" ? (
            <ImpactView matchId={match.match_id} rows={rows} rounds={rounds}
              roundsPlayed={match.rounds_played} onReplay={openReplay} />
          ) : (
            <>
              <section>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h2 className="display text-display-sm text-ink sm:text-display-sm">Three things that decided it</h2>
                  <span className="text-caption text-dim">team level · from the replay</span>
                </div>
                <div className="mt-3">
                  <TeamHighlights matchId={match.match_id} onReplay={openReplay} />
                </div>
              </section>

              <section className="mt-section">
                <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-3">
                  <h2 className="text-title font-medium text-ink">Rounds</h2>
                  <p className="text-caption text-dim">
                    from {teamName(activeTeam)}&apos;s side ·{" "}
                    {activeIsYou ? "your K/D" : `${activeRow?.player.name ?? "player"}'s K/D`} · the bar is
                    ΔWP
                  </p>
                </div>
                <div className="mt-3">
                  <RoundBand rounds={band} selected={selected?.round_no ?? null} onSelect={setSelectedRound} />
                </div>
              </section>

              <div ref={detailRef} className="mt-block-lg scroll-mt-24 border-t border-line pt-6">
                <RoundDetail
                  round={selected}
                  wp={wp}
                  kills={kills}
                  players={players}
                  yourTeam={activeTeam}
                  onAsk={askRound}
                  onReplay={(roundNo) => openReplay(roundNo)}
                />
              </div>

              <section className="mt-section-lg">
                <h2 className="border-b border-line pb-3 text-title font-medium text-ink">Scoreboard</h2>
                <div className="mt-2">
                  <Scoreboard
                    rows={rows}
                    rounds={rounds}
                    winner={match.winner as "a" | "b" | "draw"}
                    activeKey={activeRow?.key ?? null}
                    youSteam={me?.steam_id ?? null}
                    onSelect={setSelectedPlayer}
                  />
                  <p className="mt-1 text-caption text-dim sm:hidden">
                    swipe the table for K/D, ADR, KAST, HS, rating, impact and the aim score
                  </p>
                </div>
              </section>

              <section className="mt-section">
                <h2 className="border-b border-line pb-3 text-title font-medium text-ink">Player</h2>
                <div className="mt-3">
                  <PlayerStats
                    player={activeRow?.player ?? null}
                    registry={registry}
                    players={players}
                    isYou={activeIsYou}
                  />
                </div>
              </section>
            </>
          )}
        </div>
      </div>

      <CoachPanel
        matchId={match.match_id}
        roundsPlayed={match.rounds_played}
        suggestions={activeFindings?.suggestions ?? []}
        open={coachOpen}
        onClose={closeCoach}
        draft={coachDraft}
        onDraft={setCoachDraft}
        onRound={openReplay}
      />
    </div>
  );
}
