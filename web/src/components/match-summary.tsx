"use client";

import { ArrowUpRight, Crosshair } from "lucide-react";
import Link from "next/link";

import type { Insight } from "@/lib/insight";
import type { PlayerMatch } from "@/lib/types";

/** "Your Team" on your own pages; "Team <best player>" on someone else's (lib/teams.ts). */
export function teamLine(match: PlayerMatch, isYou: boolean): string {
  if (isYou) return "Your Team";
  return match.team_top ? `Team ${match.team_top}` : "Team";
}

export function resultOf(match: PlayerMatch): "win" | "loss" | "draw" {
  if (match.winner === "draw") return "draw";
  return match.winner === match.team ? "win" : "loss";
}

/**
 * The latest match as a card: map, score and the three numbers a player checks first. Shared by
 * Home and Profile so the low-data state looks the same on both.
 */
export function LatestMatchCard({ match, eyebrow = "Latest match", isYou = true }: {
  match: PlayerMatch;
  eyebrow?: string;
  isYou?: boolean;
}) {
  const result = resultOf(match);
  const tone = result === "win" ? "text-good" : result === "loss" ? "text-bad" : "text-ink";
  const date = new Date(match.played_at).toLocaleDateString("en-GB", {
    day: "2-digit", month: "short", year: "numeric",
  });
  return (
    <Link href={`/matches/${match.match_id}`}
      className="group block self-start border border-line bg-raise/30 p-5 transition-colors hover:border-line-strong sm:p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-caption text-dim">{eyebrow}</p>
        <p className="num text-caption text-dim">{date}</p>
      </div>
      <div className="mt-3 flex flex-wrap items-end justify-between gap-x-stack gap-y-4">
        <div className="min-w-0">
          <h2 className="display text-display-sm capitalize text-ink sm:text-display">
            {match.map.replace(/^de_/, "")}
          </h2>
          <p className="mt-1 flex flex-wrap items-center gap-2 text-caption">
            <span className={`font-semibold ${tone}`}>
              {result === "win" ? "WIN" : result === "loss" ? "LOSS" : "DRAW"}
            </span>
            <span className="num text-ink">{match.score_a} : {match.score_b}</span>
            <span className="text-dim">{teamLine(match, isYou)} · {match.rounds_played} rounds</span>
          </p>
        </div>
        <div className="flex items-end gap-5">
          <div className="text-right">
            <p className="num text-display-sm leading-none text-ink">
              {match.kills}<span className="text-dim">/</span>{match.deaths}<span className="text-dim">/</span>{match.assists}
            </p>
            <p className="mt-1 text-micro text-dim">K / D / A</p>
          </div>
          <div className="text-right">
            <p className="num text-display-sm leading-none text-ink">
              {match.impact === null ? "–" : `${match.impact > 0 ? "+" : ""}${match.impact.toFixed(1)}`}
            </p>
            <p className="mt-1 text-micro text-dim">impact</p>
          </div>
          <ArrowUpRight size={18} className="mb-1 text-dim transition-colors group-hover:text-ink" />
        </div>
      </div>
      <p className="mt-5 flex items-center gap-2 border-t border-line pt-3 text-caption text-muted transition-colors group-hover:text-ink">
        Open the match <span aria-hidden>→</span>
      </p>
    </Link>
  );
}

/** The aim score is the one number a player can act on: keep it big, with its range. */
export function AimPanel({ match, note }: { match: PlayerMatch; note?: string }) {
  const aim = match.aim_score;
  return (
    <div className="border-t border-line pt-4">
      <p className="flex items-center gap-1.5 text-caption text-dim">
        <Crosshair size={12} /> Aim score
      </p>
      {aim === null || aim === undefined ? (
        <>
          <p className="mt-1 text-title text-muted">Not enough shots</p>
          <p className="mt-1 text-micro leading-relaxed text-dim">
            The score needs a match with enough gunfights; the next demo fills it in.
          </p>
        </>
      ) : (
        <>
          <p className="mt-1 flex items-baseline gap-2">
            <span className="num text-display leading-none text-ink">{aim.toFixed(0)}</span>
            <span className="text-caption text-dim">/ 100</span>
          </p>
          <div className="mt-2 h-[3px] w-full bg-white/[0.07]">
            <span className="block h-full bg-ink/70" style={{ width: `${Math.max(0, Math.min(100, aim))}%` }} />
          </div>
          <p className="mt-2 text-micro leading-relaxed text-dim">
            {note ?? "this match · our own measure of first-bullet and spray control"}
          </p>
        </>
      )}
    </div>
  );
}

/** One sentence from the match, with its round chip — never a new number. */
export function InsightBlock({ match, insight }: { match: PlayerMatch; insight: Insight | null }) {
  return (
    <div>
      <p className="text-caption text-dim">What stood out</p>
      {insight ? (
        <div className="mt-2 border-t border-line pt-3">
          <p className="text-lead leading-snug text-ink">{insight.sentence}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            {insight.round !== null ? (
              <Link className="chip-round"
                href={`/matches/${match.match_id}?tab=replay&round=${insight.round}`}>
                round {insight.round} →
              </Link>
            ) : null}
            {insight.value ? (
              <span className="num text-caption text-dim">
                {insight.value}
                {insight.valueLabel ? ` ${insight.valueLabel}` : ""}
              </span>
            ) : null}
          </div>
          <p className="mt-2 text-micro text-dim">from the replay · {insight.source}</p>
        </div>
      ) : (
        <p className="mt-2 border-t border-line pt-3 text-body text-muted">
          Open the match for the three things that decided it.
        </p>
      )}
    </div>
  );
}

export function MatchRow({ match }: { match: PlayerMatch }) {
  const result = resultOf(match);
  return (
    <Link href={`/matches/${match.match_id}`}
      className="group flex items-center justify-between gap-4 py-3 transition-colors hover:bg-white/[0.02]">
      <div className="min-w-0">
        <p className="flex items-baseline gap-2 text-micro">
          <span className={`font-semibold ${result === "win" ? "text-good" : result === "loss" ? "text-bad" : "text-dim"}`}>
            {result === "win" ? "WIN" : result === "loss" ? "LOSS" : "DRAW"}
          </span>
          <span className="num text-dim">
            {new Date(match.played_at).toLocaleDateString("en-GB", { day: "2-digit", month: "short" })}
          </span>
        </p>
        <p className="mt-0.5 flex items-baseline gap-2">
          <span className="display truncate text-title-lg capitalize text-ink">
            {match.map.replace(/^de_/, "")}
          </span>
          <span className="num text-caption text-muted">{match.score_a} : {match.score_b}</span>
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-4 text-right sm:gap-stack">
        <Cell value={`${match.kills}/${match.deaths}`} label="K/D" />
        <Cell value={match.impact === null ? "–" : `${match.impact > 0 ? "+" : ""}${match.impact.toFixed(1)}`} label="impact" />
        <Cell value={match.aim_score === null ? "–" : match.aim_score.toFixed(0)} label="aim" />
      </div>
    </Link>
  );
}

function Cell({ value, label }: { value: string; label: string }) {
  return (
    <div>
      <p className="num text-body leading-none text-ink">{value}</p>
      <p className="mt-1 text-micro leading-none text-dim">{label}</p>
    </div>
  );
}
