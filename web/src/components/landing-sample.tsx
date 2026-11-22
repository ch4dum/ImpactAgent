"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { FindingsList } from "@/components/match/findings";
import { api } from "@/lib/api";
import { matchDate } from "@/lib/format";
import { SAMPLE_FINDINGS, SAMPLE_MATCH, SAMPLE_PLAYERS } from "@/lib/sample";
import { teamLabels } from "@/lib/teams";
import type { FindingsResponse, MatchResponse, Player } from "@/lib/types";

function labelsOf(players: Player[]) {
  return teamLabels({
    players: players.map((player) => ({
      team: player.team,
      name: player.name,
      rating: player.metrics.all?.hltv_rating?.[0] ?? null,
      impact: player.impact,
      kills: player.kills,
    })),
  });
}

/**
 * The landing's real sample match (next-phase §A): `GET /sample` returns the one match the owner
 * published, and the full match page needs no account. When no sample is configured the card
 * falls back to the static preview so the page is still explainable.
 */
export function LandingSample() {
  const router = useRouter();
  const [sample, setSample] = useState<MatchResponse | null | undefined>(undefined);
  const [findings, setFindings] = useState<FindingsResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    api<MatchResponse>("/sample")
      .then(async (body) => {
        if (cancelled) return;
        setSample(body);
        try {
          const found = await api<FindingsResponse>(`/matches/${body.match.match_id}/findings`);
          if (!cancelled) setFindings(found);
        } catch {
          // findings are a bonus: the sample still opens
        }
      })
      .catch(() => {
        if (!cancelled) setSample(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (sample === undefined) {
    return <div className="mt-section h-64 animate-pulse bg-white/[0.03]" />;
  }
  if (sample === null) return <StaticSample />;

  const match = sample.match;
  const mvpLabel = findings?.mvp ?? null;
  const mvp = sample.players.find((player) => player.label === mvpLabel) ?? sample.players[0];
  const three = (mvpLabel && findings?.players[mvpLabel]?.findings) || [];
  const round = three.find((finding) => finding.round_no)?.round_no ?? 1;
  const rating = mvp?.metrics?.all?.hltv_rating?.[0];
  const labels = labelsOf(sample.players);

  const openRound = (roundNo: number) => {
    router.push(`/matches/${match.match_id}?tab=replay&round=${roundNo}&t=0`);
  };

  return (
    <div id="sample" className="relative mt-section scroll-mt-24">
      <div className="border border-line bg-raise p-1.5 sm:p-2">
        <div className="relative overflow-hidden bg-paper px-4 pb-4 pt-3 sm:px-6 sm:pb-5 sm:pt-4">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line pb-3">
            <div className="flex items-baseline gap-3">
              <span className="display text-heading-lg capitalize text-ink">
                {match.map.replace(/^de_/, "")}
              </span>
              <span className="num text-body text-dim">
                {match.score_a} : {match.score_b}
              </span>
            </div>
            <span className="text-caption text-dim">
              {match.winner === "draw" ? "Draw" : `${labels[match.winner as "a" | "b"]} won`} ·{" "}
              {matchDate(match).label} · public sample
            </span>
          </div>

          <div className="grid gap-x-stack-lg gap-y-4 pt-4 sm:grid-cols-[minmax(0,1fr)_230px]">
            <div>
              <p className="text-caption text-dim">Three things that decided it</p>
              <div className="mt-1">
                {three.length ? (
                  <FindingsList findings={three} onRound={openRound} playerName={mvp?.name} />
                ) : (
                  <p className="py-4 text-body-lg text-muted">
                    The findings for this match are still being built.
                  </p>
                )}
              </div>
            </div>
            <div className="border-t border-line pt-3 sm:border-l sm:border-t-0 sm:pl-6 sm:pt-0">
              <p className="text-caption text-dim">{mvp?.label ?? "MVP"} · match MVP</p>
              <p className="mt-1 truncate text-title-lg text-ink">{mvp?.name ?? "–"}</p>
              <p className="mt-3 text-caption leading-relaxed text-dim">
                {rating === undefined || rating === null
                  ? "–"
                  : `rating ${Number(rating).toFixed(2)}`}
                {mvp?.impact === null || mvp?.impact === undefined
                  ? ""
                  : ` · impact ${mvp.impact > 0 ? "+" : ""}${mvp.impact.toFixed(1)}`}
                {mvp?.aim_score === null || mvp?.aim_score === undefined
                  ? ""
                  : ` · aim ${Math.round(mvp.aim_score)}`}
              </p>
              <div className="mt-4 flex flex-col items-start gap-2.5">
                <Link href={`/matches/${match.match_id}`} className="btn-primary !px-3.5 !py-1.5 text-caption">
                  Open the full match
                </Link>
                <button type="button" onClick={() => openRound(round)} className="btn-line !px-3.5 !py-1.5 text-caption">
                  Watch the 2D replay
                </button>
                <p className="text-caption leading-relaxed text-dim">
                  Replay, team analysis and the coach work without an account on this match.
                </p>
              </div>
            </div>
          </div>
        </div>
      </div>
      <p className="mt-3 text-caption text-dim">
        A real match parsed from a demo — every number links back to the round it came from.
      </p>
    </div>
  );
}

/** No `SAMPLE_MATCH_ID` configured: keep the page meaningful with the checked-in sample data. */
function StaticSample() {
  const jumpToRounds = () => {
    document.getElementById("how")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  return (
    <div className="relative mt-section">
      <div className="border border-line bg-raise p-1.5 sm:p-2">
        <div className="relative overflow-hidden bg-paper px-4 pb-4 pt-3 sm:px-6 sm:pb-5 sm:pt-4">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line pb-3">
            <div className="flex items-baseline gap-3">
              <span className="display text-heading-lg capitalize text-ink">Mirage</span>
              <span className="num text-body text-dim">
                {SAMPLE_MATCH.score_a} : {SAMPLE_MATCH.score_b}
              </span>
            </div>
            <span className="text-caption text-dim">{labelsOf(SAMPLE_PLAYERS).a} won · sample data</span>
          </div>
          <div className="grid gap-x-stack-lg gap-y-4 pt-4 sm:grid-cols-[minmax(0,1fr)_230px]">
            <div>
              <p className="text-caption text-dim">Three things that decided it</p>
              <div className="mt-1">
                <FindingsList findings={SAMPLE_FINDINGS.slice(0, 2)} onRound={jumpToRounds}
                  playerName={SAMPLE_PLAYERS[1].name} />
              </div>
            </div>
            <div className="border-t border-line pt-3 sm:border-l sm:border-t-0 sm:pl-6 sm:pt-0">
              <p className="text-caption text-dim">{SAMPLE_PLAYERS[1].name} · you</p>
              <p className="num mt-1 text-display-sm leading-none text-ink">
                {SAMPLE_MATCH.score_a}
                <span className="text-title-lg text-dim"> : </span>
                {SAMPLE_MATCH.score_b}
              </p>
              <p className="mt-1 text-caption text-muted">rating 1.42 · impact +4.8</p>
            </div>
          </div>
        </div>
      </div>
      <p className="mt-3 text-caption text-dim">
        The real match view with sample data, not a mock-up chart.
      </p>
    </div>
  );
}
