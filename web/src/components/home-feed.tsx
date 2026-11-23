"use client";

import { Loader2, TriangleAlert, Upload } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import {
  InsightBlock,
  LatestMatchCard,
  MatchRow,
} from "@/components/match-summary";
import { RatingBars } from "@/components/ratings";
import { api } from "@/lib/api";
import { countLabel } from "@/lib/format";
import { useMatchInsight } from "@/lib/insight";
import { matchesCount, ratingValuesFrom } from "@/lib/ratings";
import type { PlayerMatch, UploadRequest } from "@/lib/types";

/**
 * Home (§A): the latest match as the one thing to look at, one insight from it, the aim score and
 * the way back to upload. A player with one match sees a finished page, not an empty list — and a
 * player with none sees what uploading will give them.
 */
export function HomeFeed() {
  const { me } = useAuth();
  const [matches, setMatches] = useState<PlayerMatch[] | null>(null);
  const [uploads, setUploads] = useState<UploadRequest[]>([]);
  const [cross, setCross] = useState<{ matches: number; metrics: Record<string, number | null> } | null>(null);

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
    // ก้อน 4: the five ratings on top of Home are the profile means (cross_match: mean)
    api<{ matches: number; metrics: Record<string, number | null> }>(
      `/players/${me.steam_id}/metrics?last_n=30`)
      .then((body) => {
        if (!cancelled) setCross({ matches: body.matches, metrics: body.metrics });
      })
      .catch(() => {
        if (!cancelled) setCross(null);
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

  const latest = matches?.[0] ?? null;
  const earlier = useMemo(() => (matches ?? []).slice(1), [matches]);
  const insight = useMatchInsight(latest?.match_id ?? null);
  const ratings = useMemo(() => ratingValuesFrom((id) => {
    const value = cross?.metrics?.[id];
    return typeof value === "number" ? value : null;
  }, (id) => matchesCount(cross?.metrics, id)), [cross]);

  const pending = uploads.filter((upload) => ["processing", "queued", "uploading", "created"].includes(upload.status));
  const failed = uploads.filter((upload) => upload.status === "failed");

  if (matches === null) {
    return <div className="mt-stack h-64 animate-pulse bg-white/[0.03]" />;
  }

  return (
    <div>
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-4">
        <div>
          <h1 className="display text-display-sm text-ink sm:text-display">
            {greeting()}, {me?.persona_name ?? "player"}
          </h1>
          <p className="mt-1 text-caption text-dim">
            {matches.length === 0
              ? "upload one demo and this page becomes your match review"
              : matches.length === 1
                ? "your first match is in · replay, team analysis and the coach are one click away"
                : `${matches.length} recent matches · replay, team analysis and the coach are one click away`}
          </p>
        </div>
        {matches.length === 0 ? (
          <Link href="/upload" className="btn-line text-caption">
            <Upload size={14} /> Upload a demo
          </Link>
        ) : null}
      </header>

      {matches.length ? (
        <section className="mt-stack border-t border-line pt-4" aria-label="Your ratings">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-caption text-dim">
              Your ratings{cross ? ` · up to the last ${countLabel(cross.matches, "match", "matches")}` : ""}
            </h2>
            <p className="text-micro text-dim">0–100 · ± points per round · our own formulas</p>
          </div>
          <div className="mt-3">
            <RatingBars ratings={ratings} />
          </div>
        </section>
      ) : null}

      {pending.length ? (
        <div className="mt-4 border border-line px-4 py-3">
          <p className="flex items-center gap-2 text-caption text-muted">
            <Loader2 size={13} className="animate-spin" />
            {pending.length === 1 ? "1 demo is" : `${pending.length} demos are`} processing
          </p>
          <ul className="mt-2 space-y-1">
            {pending.map((upload) => (
              <li key={upload.request_id} className="flex items-baseline justify-between gap-3 text-caption text-dim">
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
            <p key={upload.request_id} className="flex items-start gap-2 text-caption text-bad">
              <TriangleAlert size={13} className="mt-0.5 shrink-0" />
              <span>
                <span className="text-ink">{upload.filename}</span> could not be parsed —{" "}
                {humanError(upload.error)} <Link href="/upload" className="underline">try again</Link>
              </span>
            </p>
          ))}
        </div>
      ) : null}

      {latest === null ? (
        <EmptyHome />
      ) : (
        <>
          <section className="mt-stack grid gap-stack lg:grid-cols-[minmax(0,1fr)_320px] lg:gap-stack-lg">
            <LatestMatchCard match={latest} />
            <aside className="flex flex-col gap-stack">
              <InsightBlock match={latest} insight={insight} />
              <div className="border-t border-line pt-4">
                <p className="text-caption text-dim">Next demo</p>
                <Link href="/upload" className="btn-primary mt-2 w-full text-caption">
                  <Upload size={14} /> Upload another demo
                </Link>
                <p className="mt-2 text-micro leading-relaxed text-dim">
                  One file per match. The coach reads the newest one as soon as it is parsed.
                </p>
              </div>
            </aside>
          </section>

          {earlier.length ? (
            <section className="mt-section">
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-3">
                <h2 className="text-title font-medium text-ink">Earlier matches</h2>
                <Link href="/matches" className="text-caption text-muted transition-colors hover:text-ink">
                  All matches →
                </Link>
              </div>
              <ul className="divide-y divide-line">
                {earlier.map((match) => (
                  <li key={match.match_id}>
                    <MatchRow match={match} />
                  </li>
                ))}
              </ul>
            </section>
          ) : (
            <p className="mt-stack-lg text-caption text-dim">
              One match so far. The trends on your profile start at three.
            </p>
          )}
        </>
      )}
    </div>
  );
}

function EmptyHome() {
  return (
    <div className="mt-section">
      <div className="border border-line px-6 py-8 sm:px-10 sm:py-12">
        <p className="text-caption text-dim">No matches yet</p>
        <h2 className="display mt-2 max-w-[18ch] text-display-sm text-ink sm:text-display">
          The first match starts with a demo
        </h2>
        <p className="mt-3 max-w-[52ch] text-lead leading-relaxed text-muted">
          In the game, open the scoreboard → watch the match → download the demo. Drop the file on
          the upload page: we parse it, build the 2D replay and the team analysis, then the coach
          can answer questions about it.
        </p>
        <Link href="/upload" className="btn-primary mt-stack text-caption">
          <Upload size={14} /> Upload a demo
        </Link>
      </div>
      <ol className="mt-stack-lg grid gap-stack sm:grid-cols-3">
        {[
          { title: "Replay", body: "Every round on the map, 8 times a second, with the bomb and the utility." },
          { title: "Three things", body: "The team patterns that decided the match, each linked to its round." },
          { title: "Ask the coach", body: "A drawer over the match: why a death, a buy or a loss happened." },
        ].map((item, index) => (
          <li key={item.title} className="border-t border-line pt-3">
            <p className="num text-micro text-dim">{String(index + 1).padStart(2, "0")}</p>
            <h3 className="mt-1 text-title text-ink">{item.title}</h3>
            <p className="mt-1 text-caption leading-relaxed text-muted">{item.body}</p>
          </li>
        ))}
      </ol>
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
