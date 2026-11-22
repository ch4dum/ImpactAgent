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

/** Whose insight to show: the signed-in user (default), another profile, or the team fallback. */
export type InsightScope = {
  me?: boolean;
  playerName?: string | null;
  team?: "a" | "b" | null;
};

/**
 * One sentence that already exists in the API for this match: the selected player's strongest
 * finding, with the team item for that match's side as the fallback. Home shows the signed-in
 * user; a profile shows that player (never the viewer's findings). The state is tagged with its
 * match id and scope, so a slow answer for the old match never paints on the new one.
 */
export function useMatchInsight(matchId: string | null, scope: InsightScope = {}): Insight | null {
  const me = scope.me ?? true;
  const playerName = scope.playerName ?? null;
  const team = scope.team ?? null;
  const [loaded, setLoaded] = useState<{ key: string; insight: Insight | null } | null>(null);
  const key = `${matchId ?? ""}|${me ? "me" : "other"}|${playerName ?? ""}|${team ?? ""}`;

  useEffect(() => {
    if (!matchId) return;
    let cancelled = false;
    const set = (insight: Insight | null) => {
      if (!cancelled) setLoaded({ key, insight });
    };
    const loadTeam = () =>
      api<TeamResponse>(`/matches/${matchId}/team${team ? `?team=${team}` : ""}`).then((body) => {
        const item = body.items?.[0];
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
        const players = Object.values(body.players ?? {});
        const mine = me && body.you ? body.players[body.you] : null;
        const named = !me && playerName
          ? players.find((player) => player.name === playerName && (!team || player.team === team))
          : null;
        const finding = (mine ?? named)?.findings?.[0];
        if (!finding) {
          void loadTeam().catch(() => set(null));
          return;
        }
        set({
          sentence: finding.sentence,
          value: finding.value,
          valueLabel: finding.value_label,
          round: finding.round_no,
          source: me ? "your match" : "this match",
        });
      })
      .catch(() => {
        void loadTeam().catch(() => set(null));
      });
    return () => {
      cancelled = true;
    };
  }, [matchId, key, me, playerName, team]);

  return loaded && loaded.key === key ? loaded.insight : null;
}
