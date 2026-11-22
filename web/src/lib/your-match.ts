import { signed } from "./ratings";
import type { Player } from "./types";

/** One of the five stats on the Your Match tab. */
export type TopStat = {
  id: string;
  label: string;
  category: string;
  value: number;
  formatted: string;
  matchBest: boolean;
};

/** One "this match vs the last 30 matches" row. */
export type Comparison = {
  id: string;
  label: string;
  value: number | null;
  average: number | null;
  formatted: string;
  averageText: string;
};

const STATS: { id: string; label: string; category: string; format: (v: number) => string }[] = [
  { id: "impact", label: "Impact", category: "RATING", format: (v) => signed(v, 2) },
  { id: "hltv_rating", label: "HLTV Rating", category: "RATING", format: (v) => v.toFixed(2) },
  { id: "aim_score", label: "Aim score", category: "AIM", format: (v) => v.toFixed(0) },
  { id: "utility_score", label: "Utility score", category: "UTILITY", format: (v) => v.toFixed(0) },
  { id: "positioning_score", label: "Positioning", category: "POSITIONING", format: (v) => v.toFixed(0) },
  { id: "clutch_rating", label: "Clutching", category: "CLUTCH", format: (v) => signed(v, 2) },
  { id: "opening_rating", label: "Opening Duels", category: "POSITIONING", format: (v) => signed(v, 2) },
  { id: "kills", label: "Kills", category: "IMPACT", format: (v) => String(Math.round(v)) },
  { id: "adr", label: "ADR", category: "IMPACT", format: (v) => v.toFixed(0) },
  { id: "trade_kills_succeed", label: "Trade kills", category: "TRADES", format: (v) => String(Math.round(v)) },
];

function metric(player: Player | null | undefined, id: string): number | null {
  if (!player) return null;
  if (id === "kills") return player.kills;
  if (id === "adr") return player.adr;
  const value = player.metrics.all?.[id]?.[0];
  return typeof value === "number" ? value : null;
}

/**
 * The player's five strongest numbers of the match (sitemap "Your Top 5 Stats"). "Match best" is
 * the top value in the lobby for that stat, counted only when somebody else has a value too.
 */
export function topStats(player: Player, players: Player[], max = 5): TopStat[] {
  const rows: TopStat[] = [];
  for (const stat of STATS) {
    const value = metric(player, stat.id);
    if (value === null) continue;
    const others = players
      .filter((other) => other !== player)
      .map((other) => metric(other, stat.id))
      .filter((entry): entry is number => entry !== null);
    const higher = stat.id === "clutch_rating" || stat.id === "opening_rating"
      ? value > 0 : true;
    const matchBest = others.length > 0 && others.every((other) => value >= other) && higher;
    rows.push({ ...stat, value, formatted: stat.format(value), matchBest });
  }
  // a match best first, then the signed ratings, then the bigger numbers
  const weight: Record<string, number> = {
    impact: 10, hltv_rating: 9, aim_score: 8, utility_score: 7, positioning_score: 6,
    clutch_rating: 5, opening_rating: 5, kills: 4, adr: 3, trade_kills_succeed: 2,
  };
  return rows
    .sort((a, b) => Number(b.matchBest) - Number(a.matchBest)
      || (weight[b.id] ?? 0) - (weight[a.id] ?? 0))
    .slice(0, max);
}

export type Identity = { title: string; reason: string };

/**
 * A one-line identity from where the player ranks in this lobby (sitemap "Match Identity"). Every
 * rule compares the player with the other nine; the first rule that matches wins, so the title is
 * deterministic and never random.
 */
export function matchIdentity(player: Player, players: Player[]): Identity {
  const rank = (id: string): { rank: number; count: number } => {
    const values = players
      .map((other) => ({ own: other === player, value: metric(other, id) }))
      .filter((entry): entry is { own: boolean; value: number } => entry.value !== null);
    const mine = values.find((entry) => entry.own);
    if (!mine) return { rank: values.length + 1, count: values.length };
    return { rank: values.filter((entry) => entry.value > mine.value).length + 1, count: values.length };
  };
  const value = (id: string) => metric(player, id) ?? 0;
  // a claim about "best in the lobby" needs somebody to beat: one value is not a comparison
  const best = (id: string) => {
    const { rank: position, count } = rank(id);
    return position === 1 && count >= 2;
  };

  if (best("impact")) {
    return { title: "The Carry", reason: `top impact in the lobby (${signed(value("impact"), 2)})` };
  }
  if (best("clutch_rating") && value("clutch_rating") > 0.15) {
    return { title: "The Closer",
      reason: `won the clutch rounds (${signed(value("clutch_rating"), 2)} per round)` };
  }
  if (best("opening_rating") && value("opening_rating") > 0.2) {
    return { title: "The Entry", reason: `won the first duels (${signed(value("opening_rating"), 2)} per round)` };
  }
  if (best("utility_score")) {
    return { title: "The Utility Engine", reason: `best utility score in the lobby (${value("utility_score").toFixed(0)})` };
  }
  if (best("aim_score")) {
    return { title: "The Sharpshooter", reason: `best aim score in the lobby (${value("aim_score").toFixed(0)})` };
  }
  if (best("positioning_score")) {
    return { title: "The Anchor", reason: `best positioning score in the lobby (${value("positioning_score").toFixed(0)})` };
  }
  if (rank("impact").rank <= 5) {
    return { title: "The Grinder", reason: "middle of the board on impact, above it on volume" };
  }
  return { title: "The Support", reason: "the impact came from the rounds around you" };
}

const COMPARE: { id: string; label: string; format: (v: number) => string }[] = [
  { id: "impact", label: "Impact / round", format: (v) => signed(v, 2) },
  { id: "aim_score", label: "Aim score", format: (v) => v.toFixed(0) },
  { id: "utility_score", label: "Utility score", format: (v) => v.toFixed(0) },
  { id: "clutch_rating", label: "Clutching", format: (v) => signed(v, 2) },
  { id: "opening_rating", label: "Opening Duels", format: (v) => signed(v, 2) },
  { id: "adr", label: "ADR", format: (v) => v.toFixed(0) },
  { id: "kills", label: "Kills", format: (v) => String(Math.round(v)) },
];

/** Metrics the profile endpoint aggregates as a sum across matches (`cross_match: sum`). */
const SUMMED = new Set(["kills"]);

/** "This match vs the last 30 matches": this match's value next to the profile mean. */
export function comparisons(
  player: Player,
  averages: Record<string, number | null>,
  matches = 1,
): Comparison[] {
  return COMPARE.map((entry) => {
    const value = metric(player, entry.id);
    let average = typeof averages[entry.id] === "number" ? averages[entry.id] : null;
    // the API returns a *sum* for counts: the per-match average is sum / matches (review R206)
    if (average !== null && SUMMED.has(entry.id) && matches > 0) average /= matches;
    return {
      id: entry.id,
      label: entry.label,
      value,
      average,
      formatted: value === null ? "–" : entry.format(value),
      averageText: average === null ? "–" : entry.format(average),
    };
  });
}
