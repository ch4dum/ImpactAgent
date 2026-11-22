"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import type { FindingsResponse, TeamResponse } from "@/lib/types";

export type Insight = {
  sentence: string;
  value: string | null;
  valueLabel: string | null;
  round: number | null;
  source: string;
};

/**
 * One sentence that already exists in the API for this match: the player's own strongest finding,
 * with the first team item as the fallback. Home and Profile show the same line for the same match.
 * The state is tagged with its match id, so a slow answer for the old match never paints on the new.
 */
export function useMatchInsight(matchId: string | null): Insight | null {
  const [loaded, setLoaded] = useState<{ id: string; insight: Insight | null } | null>(null);

  useEffect(() => {
    if (!matchId) return;
    let cancelled = false;
    const set = (insight: Insight | null) => {
      if (!cancelled) setLoaded({ id: matchId, insight });
    };
    const loadTeam = () =>
      api<TeamResponse>(`/matches/${matchId}/team`).then((team) => {
        const item = team.items?.[0];
        set(item ? {
          sentence: item.sentence,
          value: item.value,
          valueLabel: item.value_label,
          round: item.rounds?.[0]?.round_no ?? null,
          source: "team level",
        } : null);
      });
    api<FindingsResponse>(`/matches/${matchId}/findings`)
      .then((body) => {
        if (cancelled) return;
        const finding = (body.you ? body.players[body.you] : null)?.findings?.[0];
        if (!finding) {
          void loadTeam().catch(() => set(null));
          return;
        }
        set({
          sentence: finding.sentence,
          value: finding.value,
          valueLabel: finding.value_label,
          round: finding.round_no,
          source: "your match",
        });
      })
      .catch(() => {
        void loadTeam().catch(() => set(null));
      });
    return () => {
      cancelled = true;
    };
  }, [matchId]);

  return loaded && loaded.id === matchId ? loaded.insight : null;
}
