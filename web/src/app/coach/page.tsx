"use client";

import { MessageSquare } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { api } from "@/lib/api";
import { COACH_NAME } from "@/lib/env";
import type { PlayerMatch } from "@/lib/types";

const EXAMPLES = [
  "ทำไมเราถึงแพ้ฝั่ง CT?",
  "อีกทีมเล่นยังไงใส่เรา?",
  "การตายของผมครั้งไหนแพงที่สุด?",
  "Where do we keep losing space on this map?",
];

/** `/coach`: the coach lives on a match page (it needs the match data), so pick a match here. */
export default function CoachPage() {
  const { me, loading } = useAuth();
  const [matches, setMatches] = useState<PlayerMatch[] | null>(null);

  useEffect(() => {
    if (!me) return;
    let cancelled = false;
    api<{ matches: PlayerMatch[] }>(`/players/${me.steam_id}/matches?limit=6`)
      .then((body) => {
        if (!cancelled) setMatches(body.matches);
      })
      .catch(() => {
        if (!cancelled) setMatches([]);
      });
    return () => {
      cancelled = true;
    };
  }, [me]);

  return (
    <div className="max-w-3xl">
      <h1 className="display text-display-sm text-ink sm:text-display-md">Ask {COACH_NAME}</h1>
      <p className="mt-2 max-w-xl text-body-lg leading-relaxed text-muted">
        {COACH_NAME} reads one match: the 2D replay, the team analysis and every stat. Open a match
        and the coach is one button away in the corner of the page, so the replay keeps the full
        width. Answers are in the language you ask in, and every round it names opens the replay at
        that second.
      </p>
      <ul className="mt-4 flex flex-wrap gap-2">
        {EXAMPLES.map((example) => (
          <li key={example} className="border border-line px-2.5 py-1 text-caption text-muted">{example}</li>
        ))}
      </ul>

      <h2 className="mt-stack-lg border-b border-line pb-2 text-body text-ink">Pick a match</h2>
      {loading || matches === null ? (
        <div className="mt-4 h-32 animate-pulse bg-white/[0.03]" />
      ) : matches.length === 0 ? (
        <p className="mt-4 text-body text-muted">
          No matches yet — <Link href="/upload" className="underline">upload a demo</Link> first.
        </p>
      ) : (
        <ul className="mt-2 divide-y divide-line">
          {matches.map((match) => (
            <li key={match.match_id} className="flex items-center justify-between gap-3 py-3">
              <div className="min-w-0">
                <p className="truncate text-body capitalize text-ink">{match.map.replace(/^de_/, "")}</p>
                <p className="num text-caption text-dim">
                  {match.score_a} : {match.score_b} · {new Date(match.played_at).toLocaleDateString("en-GB", {
                    day: "2-digit", month: "short",
                  })}
                </p>
              </div>
              <Link href={`/matches/${match.match_id}`} className="btn-line shrink-0 !px-3 !py-1.5 text-caption">
                <MessageSquare size={13} /> Open the coach
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
