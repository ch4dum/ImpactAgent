"use client";

import { ArrowLeft, FileJson, FileText, Loader2, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { CoachPanel } from "@/components/coach/coach-panel";
import { PlayerPanel } from "@/components/match/player-panel";
import { RoundTimeline } from "@/components/match/round-timeline";
import { Scoreboard } from "@/components/match/scoreboard";
import { api, ApiError } from "@/lib/api";
import { API_URL } from "@/lib/env";
import { dateLabel, mapName } from "@/lib/format";
import { pickRow, playerRows } from "@/lib/match";
import type {
  Match,
  MatchResponse,
  Player,
  RegistryMetric,
  Round,
  WpResponse,
} from "@/lib/types";

type Props = { matchId: string };

function Skeleton() {
  return (
    <div className="space-y-5">
      <div className="card-surface h-40 animate-pulse rounded-4xl" />
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <div className="space-y-5">
          <div className="card-surface h-80 animate-pulse rounded-3xl" />
          <div className="card-surface h-64 animate-pulse rounded-3xl" />
        </div>
        <div className="card-surface h-96 animate-pulse rounded-3xl" />
      </div>
    </div>
  );
}

export function MatchView({ matchId }: Props) {
  const { me } = useAuth();
  const [data, setData] = useState<{ match: Match; players: Player[] } | null>(null);
  const [rounds, setRounds] = useState<Round[]>([]);
  const [registry, setRegistry] = useState<RegistryMetric[]>([]);
  const [wp, setWp] = useState<WpResponse | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [selectedPlayer, setSelectedPlayer] = useState<string | null>(null);
  const [selectedRound, setSelectedRound] = useState<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      api<MatchResponse>(`/matches/${matchId}`),
      api<{ rounds: Round[] }>(`/matches/${matchId}/rounds`),
      api<{ metrics: RegistryMetric[] }>("/registry"),
      api<WpResponse>(`/matches/${matchId}/wp`).catch(() => null),
    ])
      .then(([match, roundsBody, registryBody, wpBody]) => {
        if (cancelled) return;
        setData(match);
        setRounds(roundsBody.rounds);
        setRegistry(registryBody.metrics);
        setWp(wpBody);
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
  const activeRow = useMemo(
    () => pickRow(rows, selectedPlayer, me?.steam_id ?? null),
    [rows, selectedPlayer, me?.steam_id],
  );

  if (error) {
    return (
      <div className="card-surface mx-auto mt-10 max-w-lg rounded-3xl p-8 text-center">
        <TriangleAlert className="mx-auto text-accent" size={24} />
        <h1 className="mt-4 text-lg font-semibold text-ink">Match not available</h1>
        <p className="mt-2 text-sm text-muted">{error.message}</p>
        <Link href="/" className="btn-ghost mt-6 text-xs">
          <ArrowLeft size={14} /> Back to upload
        </Link>
      </div>
    );
  }
  if (!data) {
    return (
      <div>
        <div className="mb-5 flex items-center gap-2 text-xs text-dim">
          <Loader2 size={13} className="animate-spin" /> loading the match…
        </div>
        <Skeleton />
      </div>
    );
  }

  const { match, players } = data;
  const winnerLabel =
    match.winner === "a" ? "Team A won" : match.winner === "b" ? "Team B won" : "draw";

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <Link href="/" className="flex items-center gap-1.5 text-xs text-dim transition-colors hover:text-ink">
          <ArrowLeft size={13} /> back
        </Link>
        <span className="text-[11px] text-dim">unlisted · only people with the link can open it</span>
      </div>

      <header className="card-surface relative overflow-hidden rounded-4xl p-6 sm:p-8">
        <div className="glow-orange pointer-events-none absolute -right-20 -top-32 h-64 w-64 opacity-60" />
        <div className="relative flex flex-wrap items-end justify-between gap-6">
          <div>
            <span className="eyebrow">match review</span>
            <h1 className="mt-2 text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
              {mapName(match.map)}
            </h1>
            <p className="mt-2 text-xs text-dim">
              {dateLabel(match.played_at)} · {match.rounds_played} rounds · {match.tickrate} tick
            </p>
          </div>
          <div className="flex items-end gap-5">
            <div className="text-right">
              <p className="text-[10px] uppercase tracking-[0.16em] text-[#8fb6ff]">Team A</p>
              <p className="text-4xl font-semibold tabular leading-none text-ink">{match.score_a}</p>
            </div>
            <span className="pb-1 text-sm text-dim">:</span>
            <div>
              <p className="text-[10px] uppercase tracking-[0.16em] text-[#ffb877]">Team B</p>
              <p className="text-4xl font-semibold tabular leading-none text-ink">{match.score_b}</p>
            </div>
            <span className="mb-0.5 rounded-full border border-line bg-white/[0.03] px-2.5 py-1 text-[10px] uppercase tracking-[0.12em] text-muted">
              {winnerLabel}
            </span>
          </div>
        </div>
      </header>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
        <div className="min-w-0 space-y-5">
          <Scoreboard
            rows={rows}
            activeKey={activeRow?.key ?? null}
            youSteam={me?.steam_id ?? null}
            onSelect={setSelectedPlayer}
          />
          <RoundTimeline
            rounds={rounds}
            wp={wp}
            selectedRound={selectedRound}
            onSelectRound={setSelectedRound}
          />
        </div>
        <aside className="min-w-0 space-y-5">
          <PlayerPanel player={activeRow?.player ?? null} registry={registry} youSteam={me?.steam_id ?? null} />
          <section className="card-surface rounded-3xl p-6">
            <span className="eyebrow">take it with you</span>
            <h2 className="mt-1 text-sm font-semibold text-ink">Export this match</h2>
            <p className="mt-1 text-[11px] leading-relaxed text-dim">
              The same numbers the coach sees, for your own notes or another AI tool.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <a
                className="btn-ghost !px-3 !py-2 text-[11px]"
                href={`${API_URL}/matches/${match.match_id}/export?format=md`}
                target="_blank"
                rel="noreferrer"
              >
                <FileText size={13} /> Markdown
              </a>
              <a
                className="btn-ghost !px-3 !py-2 text-[11px]"
                href={`${API_URL}/matches/${match.match_id}/export?format=json`}
                target="_blank"
                rel="noreferrer"
              >
                <FileJson size={13} /> JSON
              </a>
            </div>
          </section>
        </aside>
      </div>

      <CoachPanel matchId={match.match_id} />
    </div>
  );
}
