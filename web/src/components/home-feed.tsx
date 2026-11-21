"use client";

import { ArrowUpRight, Loader2, TriangleAlert, Upload } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { teamName } from "@/lib/format";
import type { PlayerMatch, UploadRequest } from "@/lib/types";

function resultOf(match: PlayerMatch): "win" | "loss" | "draw" {
  if (match.winner === "draw") return "draw";
  return match.winner === match.team ? "win" : "loss";
}

/** Home (§A): the feed of this player's matches, the jobs still running, and an empty state. */
export function HomeFeed() {
  const { me } = useAuth();
  const [matches, setMatches] = useState<PlayerMatch[] | null>(null);
  const [uploads, setUploads] = useState<UploadRequest[]>([]);

  useEffect(() => {
    if (!me) return;
    let cancelled = false;
    api<{ matches: PlayerMatch[] }>(`/players/${me.steam_id}/matches?limit=8`)
      .then((body) => {
        if (!cancelled) setMatches(body.matches);
      })
      .catch(() => {
        if (!cancelled) setMatches([]);
      });
    api<{ uploads: UploadRequest[] }>("/me/uploads")
      .then((body) => {
        if (!cancelled) setUploads(body.uploads ?? []);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [me]);

  const pending = uploads.filter((upload) => ["processing", "queued", "uploading", "created"].includes(upload.status));
  const failed = uploads.filter((upload) => upload.status === "failed");

  if (matches === null) {
    return <div className="mt-6 h-64 animate-pulse bg-white/[0.03]" />;
  }

  return (
    <div>
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-4">
        <div>
          <h1 className="display text-[32px] text-ink sm:text-[40px]">
            {greeting()}, {me?.persona_name ?? "player"}
          </h1>
          <p className="mt-1 text-[12px] text-dim">
            {matches.length ? `${matches.length} recent matches` : "your matches land here"} · replay,
            team analysis and the coach are one click away
          </p>
        </div>
        {matches.length === 0 ? (
          <Link href="/upload" className="btn-primary text-[13px]">
            <Upload size={14} /> Upload a demo
          </Link>
        ) : null}
      </header>

      {pending.length ? (
        <div className="mt-4 border border-line px-4 py-3">
          <p className="flex items-center gap-2 text-[12px] text-muted">
            <Loader2 size={13} className="animate-spin" />
            {pending.length === 1 ? "1 demo is" : `${pending.length} demos are`} processing
          </p>
          <ul className="mt-2 space-y-1">
            {pending.map((upload) => (
              <li key={upload.request_id} className="flex items-baseline justify-between gap-3 text-[11px] text-dim">
                <span className="truncate">{upload.filename}</span>
                <span>{upload.stage ?? upload.status}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {failed.length ? (
        <div className="mt-3 border border-bad/40 px-4 py-3">
          {failed.map((upload) => (
            <p key={upload.request_id} className="flex items-start gap-2 text-[12px] text-bad">
              <TriangleAlert size={13} className="mt-0.5 shrink-0" />
              <span>
                <span className="text-ink">{upload.filename}</span> could not be parsed —{" "}
                {humanError(upload.error)} <Link href="/upload" className="underline">try again</Link>
              </span>
            </p>
          ))}
        </div>
      ) : null}

      {matches.length === 0 ? (
        <div className="mt-10 border-t border-line pt-10">
          <h2 className="display text-[30px] text-ink">The first match starts with a demo</h2>
          <p className="mt-2 max-w-lg text-[14px] text-muted">
            In the game, open the scoreboard → watch the match → download the demo. Drop the file on
            the upload page: we parse it, build the 2D replay and the team analysis, then the coach
            can answer questions about it.
          </p>
          <Link href="/upload" className="btn-primary mt-6 text-[13px]">Upload a demo</Link>
        </div>
      ) : (
        <ul className="mt-4 divide-y divide-line">
          {matches.map((match) => {
            const result = resultOf(match);
            return (
              <li key={match.match_id}>
                <Link href={`/matches/${match.match_id}`}
                  className="group flex items-center justify-between gap-4 py-4 transition-colors hover:bg-white/[0.02]">
                  <div className="min-w-0">
                    <p className="flex items-baseline gap-2 text-[11px]">
                      <span className={`font-semibold ${result === "win" ? "text-good" : "text-bad"}`}>
                        {result === "win" ? "WIN" : result === "loss" ? "LOSS" : "DRAW"}
                      </span>
                      <span className="num text-dim">
                        {new Date(match.played_at).toLocaleDateString("en-GB", { day: "2-digit", month: "short" })}
                      </span>
                      <span className="text-[10px] text-dim">{teamName(match.team)}</span>
                    </p>
                    <p className="mt-0.5 flex items-baseline gap-2">
                      <span className="display truncate text-[19px] capitalize text-ink">
                        {match.map.replace(/^de_/, "")}
                      </span>
                      <span className="num text-[12px] text-muted">{match.score_a} : {match.score_b}</span>
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-5 text-right sm:gap-7">
                    <Cell value={`${match.kills}/${match.deaths}/${match.assists}`} label="K/D/A" />
                    <Cell value={match.impact === null ? "–" : `${match.impact > 0 ? "+" : ""}${match.impact.toFixed(1)}`} label="impact" />
                    <Cell value={match.aim_score === null ? "–" : match.aim_score.toFixed(0)} label="aim" />
                    <ArrowUpRight size={14} className="text-dim group-hover:text-ink" />
                  </div>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return "Late night";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function humanError(error: string | null | undefined): string {
  const code = (error ?? "").toLowerCase();
  if (code.includes("not a") || code.includes("magic") || code.includes("input")) {
    return "the file is not a demo we can read (a .dem, .dem.bz2, .dem.gz or .dem.zst is fine).";
  }
  if (code.includes("timeout")) return "the parse took too long.";
  if (code.includes("big") || code.includes("size")) return "the demo is larger than the limit.";
  return "the parse failed.";
}

function Cell({ value, label }: { value: string; label: string }) {
  return (
    <div>
      <p className="num text-[13px] leading-none text-ink">{value}</p>
      <p className="mt-1 text-[10px] leading-none text-dim">{label}</p>
    </div>
  );
}