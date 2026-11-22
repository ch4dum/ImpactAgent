"use client";

import { ratingLabel, ratingText, type RatingValue } from "@/lib/ratings";

/** A 0–100 rating as a filled bar; `null` keeps the bar empty and says why. */
function ScoreBar({ value }: { value: number | null }) {
  const width = value === null ? 0 : Math.max(0, Math.min(100, value));
  return (
    <div className="h-[4px] w-full bg-white/[0.07]" aria-hidden>
      <span className="block h-full bg-ink/75" style={{ width: `${width}%` }} />
    </div>
  );
}

/** A ± rating as a bar from the centre: right is positive (green), left negative (red). */
function DeltaBar({ value }: { value: number | null }) {
  // 1.0 point is the point where the bar is full: the scale stays readable on a 13-round match
  const fraction = value === null ? 0 : Math.max(-1, Math.min(1, value));
  const width = Math.abs(fraction) * 50;
  return (
    <div className="relative h-[4px] w-full bg-white/[0.07]" aria-hidden>
      <span className="absolute inset-y-0 left-1/2 w-px bg-white/20" />
      <span
        className={`absolute inset-y-0 ${fraction < 0 ? "bg-bad/80" : "bg-good/80"}`}
        style={fraction < 0
          ? { right: "50%", width: `${width}%` }
          : { left: "50%", width: `${width}%` }}
      />
    </div>
  );
}

export function RatingBar({ rating, compact = false }: { rating: RatingValue; compact?: boolean }) {
  const text = ratingText(rating);
  const label = ratingLabel(rating);
  const tone = rating.value === null ? "text-dim"
    : rating.kind === "delta"
      ? rating.value > 0 ? "text-good" : rating.value < 0 ? "text-bad" : "text-muted"
      : "text-ink";
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <p className="text-caption text-dim">{rating.label}</p>
        <p className={`num leading-none ${compact ? "text-body" : "text-title"} ${tone}`}>{text}</p>
      </div>
      <div className="mt-1.5">
        {rating.kind === "score"
          ? <ScoreBar value={rating.value} />
          : <DeltaBar value={rating.value} />}
      </div>
      <p className="mt-1 text-micro leading-none text-dim">{label}</p>
    </div>
  );
}

/** The five ratings of the profile card, as a responsive row of bars. */
export function RatingBars({ ratings, compact = false }: {
  ratings: RatingValue[];
  compact?: boolean;
}) {
  return (
    <div className={`grid gap-x-stack-lg gap-y-4 ${compact
      ? "grid-cols-2 sm:grid-cols-3 lg:grid-cols-5"
      : "grid-cols-2 sm:grid-cols-3 lg:grid-cols-5"}`}>
      {ratings.map((rating) => <RatingBar key={rating.id} rating={rating} compact={compact} />)}
    </div>
  );
}
