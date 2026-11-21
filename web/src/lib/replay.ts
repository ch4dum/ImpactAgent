import type { MapPlan, ReplayZoneControl } from "@/lib/types";

/** A 2D point in game units. */
export type Point = { x: number; y: number };

/**
 * Map plan box (from `GET /maps/{map}/meta`): world -> normalised position.
 *
 * The PNG is drawn with game +y pointing up, so the browser flips y: 0.0 is the bottom of the
 * picture. Keeping the flip here (and not in the image) means one formula for the canvas, the
 * heatmap and the deep-link maths.
 */
export function project(plan: MapPlan, point: Point): Point {
  return {
    x: (point.x - plan.x0) / plan.span,
    y: 1 - (point.y - plan.y0) / plan.span,
  };
}

/** World units -> canvas pixels for a square canvas of `size` CSS pixels. */
export function toPixels(plan: MapPlan, point: Point, size: number): Point {
  const unit = project(plan, point);
  return { x: unit.x * size, y: unit.y * size };
}

/** Pixels per world unit on a square canvas (utility radii and hit areas scale with it). */
export function pixelsPerUnit(plan: MapPlan, size: number): number {
  return plan.span ? size / plan.span : 0;
}

/**
 * Zone control at `seconds` into the round: the owners of the last 5 s bucket whose state has
 * already been sampled. A bucket's state is its last sampled tick, so bucket `b` is shown from
 * `b + bucket_s` on (not from `b`, which would reveal the future — review R172).
 */
export function zoneOwnersAt(
  overlay: ReplayZoneControl | null | undefined,
  seconds: number,
): Record<string, "a" | "b"> {
  if (!overlay || !overlay.buckets.length || seconds < 0 || overlay.bucket_s <= 0) return {};
  let owners: Record<string, "a" | "b"> = {};
  for (const bucket of overlay.buckets) {
    if (bucket.second + overlay.bucket_s > seconds) break;
    owners = bucket.owners;
  }
  return owners;
}

/**
 * Which side holds a zone in this round: the team is `a`/`b`, the player dots are CT/T, so the
 * overlay must follow the round's side (review R171). `null` when the round has no ct_team.
 */
export function zoneSide(owner: "a" | "b", ctTeam: string | null): "CT" | "T" | null {
  if (ctTeam !== "a" && ctTeam !== "b") return null;
  return owner === ctTeam ? "CT" : "T";
}

function lowerBound(ticks: number[], tick: number): number {
  let lo = 0;
  let hi = ticks.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (ticks[mid] < tick) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export type Sample<T> = { value: T | null; next: T | null; fraction: number };

/**
 * Linear sample of one column at an arbitrary tick (the replay is 8 Hz, playback is 60 fps).
 * Nulls are real ("no sample"): the caller keeps drawing the previous value.
 */
export function sampleAt(ticks: number[], values: (number | null)[], tick: number): Sample<number> {
  if (!ticks.length) return { value: null, next: null, fraction: 0 };
  const i = lowerBound(ticks, tick);
  if (i <= 0) return { value: values[0] ?? null, next: values[0] ?? null, fraction: 0 };
  if (i >= ticks.length) {
    const last = values[values.length - 1] ?? null;
    return { value: last, next: last, fraction: 0 };
  }
  const t0 = ticks[i - 1];
  const t1 = ticks[i];
  const fraction = t1 === t0 ? 0 : (tick - t0) / (t1 - t0);
  return { value: values[i - 1] ?? null, next: values[i] ?? null, fraction };
}

export function interpolate(sample: Sample<number>): number | null {
  if (sample.value === null) return sample.next;
  if (sample.next === null) return sample.value;
  return sample.value + (sample.next - sample.value) * sample.fraction;
}

/** Interpolate an angle in degrees along the short way round. */
export function interpolateAngle(previous: number | null, next: number | null, fraction: number): number | null {
  if (previous === null) return next;
  if (next === null) return previous;
  let delta = ((next - previous + 540) % 360) - 180;
  return previous + delta * fraction;
}

/** Whole seconds as "m:ss". */
export function clock(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "–";
  const total = Math.max(0, Math.round(seconds));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/** The round's seconds on the match clock (freeze end is 0). */
export function secondsAt(round: { freeze_end_tick: number | null }, tick: number, tickrate: number): number {
  if (!round.freeze_end_tick || !tickrate) return 0;
  return (tick - round.freeze_end_tick) / tickrate;
}

/** The first tick of the sampled window, or the freeze end when the track is missing. */
export function firstTick(payload: { frames: { ticks: number[] }; round: { freeze_end_tick: number | null } }): number {
  return payload.frames.ticks[0] ?? payload.round.freeze_end_tick ?? 0;
}

export function lastTick(payload: { frames: { ticks: number[] }; round: { end_tick?: number | null; freeze_end_tick?: number | null } }): number {
  const ticks = payload.frames.ticks;
  return ticks.length ? ticks[ticks.length - 1] : payload.round.end_tick ?? 0;
}

/** A `?t=` deep link (seconds after freeze end) -> a tick, clamped to the round. */
export function tickFromSeconds(payload: { frames: { ticks: number[] }; round: { freeze_end_tick: number | null } }, seconds: number, tickrate: number): number {
  const base = payload.round.freeze_end_tick ?? firstTick(payload);
  return Math.min(lastTick(payload), Math.max(firstTick(payload), base + seconds * tickrate));
}

/** Tick -> the value for a `?t=` link, in whole seconds. */
export function secondsFromTick(payload: { round: { freeze_end_tick: number | null } }, tick: number, tickrate: number): number {
  const base = payload.round.freeze_end_tick;
  if (!base || !tickrate) return 0;
  return Math.max(0, Math.round((tick - base) / tickrate));
}

/** Weapon id -> name once per payload. */
export function weaponName(weapons: { id: number; name: string | null }[], id: number): string {
  return weapons.find((weapon) => weapon.id === id)?.name ?? "";
}

/** Short, human names for the weapons the HUD shows. */
export function weaponLabel(name: string): string {
  const map: Record<string, string> = {
    ak47: "AK-47", m4a1: "M4A4", m4a1_silencer: "M4A1-S", awp: "AWP", ssg08: "SSG 08",
    glock: "Glock", usp_silencer: "USP-S", hkp2000: "P2000", deagle: "Deagle", p250: "P250",
    tec9: "Tec-9", fiveseven: "Five-SeveN", mp9: "MP9", mac10: "MAC-10", mp7: "MP7",
    ump45: "UMP-45", p90: "P90", galilar: "Galil", famas: "FAMAS", aug: "AUG", sg556: "SG 553",
    g3sg1: "G3SG1", scar20: "SCAR-20", nova: "Nova", xm1014: "XM1014", m249: "M249",
    negev: "Negev", knife: "Knife", taser: "Zeus", c4: "C4",
  };
  return map[name] ?? (name ? name.replace(/_/g, " ") : "");
}
