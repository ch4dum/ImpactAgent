import type { Player } from "./types";

export type RatingKind = "score" | "delta";

export type RatingValue = {
  id: string;
  label: string;
  value: number | null;
  kind: RatingKind;
  /** Why there is no value (shown instead of a bare dash). */
  emptyLabel: string;
};

function metric(player: Player | null | undefined, id: string): number | null {
  const value = player?.metrics?.all?.[id]?.[0];
  return typeof value === "number" ? value : null;
}

/** The five ratings, with the same labels / empty reasons on every page. */
export function ratingValuesFrom(get: (id: string) => number | null): RatingValue[] {
  return [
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
  ];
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
