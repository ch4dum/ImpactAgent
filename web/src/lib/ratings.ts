import type { Player } from "./types";

export type RatingKind = "score" | "delta";

export type RatingValue = {
  id: string;
  label: string;
  value: number | null;
  kind: RatingKind;
  /** Why there is no value (shown instead of a bare dash). */
  emptyLabel: string;
  /** Cross-match card only: how many matches fed THIS mean (`<id>_matches`, review R209). */
  matches?: number;
};

function metric(player: Player | null | undefined, id: string): number | null {
  const value = player?.metrics?.all?.[id]?.[0];
  return typeof value === "number" ? value : null;
}

/** The five ratings, with the same labels / empty reasons on every page. */
export function ratingValuesFrom(get: (id: string) => number | null,
                                 count?: (id: string) => number | undefined): RatingValue[] {
  return withCounts(count, [
    { id: "aim_score", label: "Aim", value: get("aim_score"), kind: "score",
      emptyLabel: "needs a match with gunfights" },
    { id: "utility_score", label: "Utility", value: get("utility_score"), kind: "score",
      emptyLabel: "not stored for this match" },
    { id: "positioning_score", label: "Positioning", value: get("positioning_score"),
      kind: "score", emptyLabel: "not stored for this match" },
    { id: "clutch_rating", label: "Clutching", value: get("clutch_rating"),
      kind: "delta", emptyLabel: "not stored for this match" },
    { id: "opening_rating", label: "Opening Duels", value: get("opening_rating"),
      kind: "delta", emptyLabel: "not stored for this match" },
  ]);
}

function withCounts(count: ((id: string) => number | undefined) | undefined,
                    values: RatingValue[]): RatingValue[] {
  if (!count) return values;
  return values.map((rating) => ({ ...rating, matches: count(rating.id) }));
}

/** `<id>_matches` of the `/players/{id}/metrics` body, for the per-card count (R209). */
export function matchesCount(metrics: Record<string, unknown> | null | undefined,
                             id: string): number | undefined {
  const value = metrics?.[`${id}_matches`];
  return typeof value === "number" ? value : undefined;
}

/**
 * The five ratings of the profile card (sitemap §1.1): Aim / Utility / Positioning 0–100 and
 * Clutching / Opening Duels ±. Values come from the metric jsonb (registry ids), so a page never
 * invents a number; a missing one carries the reason that replaced the dash.
 */
export function playerRatings(player: Player | null | undefined): RatingValue[] {
  const aim = typeof player?.aim_score === "number" ? player.aim_score : metric(player, "aim_score");
  return ratingValuesFrom((id) => (id === "aim_score" ? aim : metric(player, id)));
}

/** "+0.2" / "−0.5" (a real minus sign, so a negative reads as negative). */
export function signed(value: number, digits = 1): string {
  const text = Math.abs(value).toFixed(digits);
  if (Math.abs(value) < 10 ** -digits) return (0).toFixed(digits);
  return value > 0 ? `+${text}` : `−${text}`;
}

export function ratingText(rating: RatingValue): string {
  if (rating.value === null) return "–";
  return rating.kind === "score"
    ? rating.value.toFixed(0)
    : signed(rating.value, 2);
}

export function ratingLabel(rating: RatingValue): string {
  if (rating.matches !== undefined) {
    if (rating.value === null || rating.matches === 0) return "no match with a value yet";
    return `mean of ${rating.matches} ${rating.matches === 1 ? "match" : "matches"}`;
  }
  if (rating.value === null) return rating.emptyLabel;
  if (rating.kind === "delta") {
    if (rating.value >= 0.5) return "strong";
    if (rating.value > 0) return "positive";
    if (rating.value <= -0.5) return "costly";
    if (rating.value < 0) return "negative";
    return "neutral";
  }
  if (rating.value >= 80) return "great";
  if (rating.value >= 60) return "good";
  if (rating.value >= 40) return "average";
  if (rating.value >= 20) return "subpar";
  return "poor";
}


/** Fixed distance for the consistency gauges: 0.02 of a round's win probability = 2 pp / round. */
export const CONSISTENCY_BAND = 0.02;

/**
 * Over / under / on par for a side mean against the overall mean (review R208). An absolute band,
 * never a ratio of the reference: a negative or zero reference made `value >= reference * 1.05`
 * true at equality, so a player below zero read as OVERPERFORMING.
 */
export function consistencyVerdict(value: number | null, reference: number | null):
  { label: string; tone: "text-dim" | "text-good" | "text-bad" | "text-muted" } {
  if (value === null) return { label: "no rounds", tone: "text-dim" };
  if (reference === null) return { label: "no reference", tone: "text-dim" };
  if (value - reference > CONSISTENCY_BAND) return { label: "OVERPERFORMING", tone: "text-good" };
  if (reference - value > CONSISTENCY_BAND) return { label: "UNDERPERFORMING", tone: "text-bad" };
  return { label: "ON PAR", tone: "text-muted" };
}
