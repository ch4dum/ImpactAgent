import { weaponName as weaponText } from "@/lib/weapon-icons";

/** A 2D point in game units. */
export type Point = { x: number; y: number };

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

/**
 * Short, human names for the weapons the HUD shows. One source with the icons:
 * `lib/weapon-icons.ts` resolves both the display names of the replay frames ("flip knife") and
 * the internal names of the kill table ("knife_flip") through `public/killicons/aliases.json`
 * (the old hand-written map silently missed most of them — review of replay-standard §5).
 */
export function weaponLabel(name: string): string {
  return weaponText(name);
}

export const ROUND_SECONDS = 115;
export const C4_SECONDS = 40;

type ClockRound = {
  freeze_end_tick: number | null;
  end_tick?: number | null;
  plant_tick: number | null;
  defuse_tick: number | null;
};

/**
 * The HUD clock (review R213): the round timer (1:55 from freeze end) until the plant, then the
 * C4 timer (0:40). Both stop at the defuse / the round end - a defused bomb does not keep counting.
 */
export function roundClock(round: ClockRound, tick: number, tickrate: number):
  { seconds: number; bomb: boolean } {
  const rate = tickrate || 64;
  const stop = Math.min(round.defuse_tick ?? Infinity, round.end_tick ?? Infinity);
  const at = Math.min(tick, stop);
  if (round.plant_tick !== null && tick >= round.plant_tick) {
    return { seconds: Math.max(0, C4_SECONDS - (at - round.plant_tick) / rate), bomb: true };
  }
  const start = round.freeze_end_tick ?? tick;
  return { seconds: Math.max(0, ROUND_SECONDS - (at - start) / rate), bomb: false };
}

type ProgressEvent = { tick: number; type: string; label: string | null; has_kit: boolean | null };

/**
 * The plant / defuse ring of ONE player, 0..1, or null (review R236): plant = that player's last
 * `plant_start` up to `plant_tick`; defuse = that player's last `defuse_start` (not aborted) up to
 * `defuse_tick`, or 5 / 10 s when the defuse never finished. Nobody else gets a ring, and it is
 * gone after the plant / defuse.
 */
export function bombProgress(events: ProgressEvent[], round: ClockRound, label: string,
                             tick: number, tickrate: number):
  { kind: "plant" | "defuse"; fraction: number } | null {
  const rate = tickrate || 64;
  const lastOf = (type: string) => events
    .filter((event) => event.type === type && event.label === label && event.tick <= tick)
    .sort((a, b) => b.tick - a.tick)[0];
  const plantStart = lastOf("plant_start");
  if (plantStart && round.plant_tick !== null && round.plant_tick > plantStart.tick
      && tick <= round.plant_tick) {
    return { kind: "plant", fraction: (tick - plantStart.tick) / (round.plant_tick - plantStart.tick) };
  }
  const defuseStart = lastOf("defuse_start");
  if (defuseStart) {
    const aborted = events.some((event) => event.type === "defuse_abort"
      && event.tick > defuseStart.tick && event.tick <= tick);
    const seconds = defuseStart.has_kit ? 5 : 10;
    const end = round.defuse_tick !== null && round.defuse_tick >= defuseStart.tick
      ? round.defuse_tick : defuseStart.tick + seconds * rate;
    if (!aborted && tick <= end && end > defuseStart.tick) {
      return { kind: "defuse", fraction: (tick - defuseStart.tick) / (end - defuseStart.tick) };
    }
  }
  return null;
}

/**
 * May a replay hotkey act on this keydown (review R221)? Never inside a text field (typing must
 * work); on a focused button / link only Space and Enter belong to that control - after clicking
 * Play or a player row, ← → [ ] − + L C Z must keep working.
 */
export function replayHotkeyAllowed(target: { closest: (selector: string) => unknown } | null,
                                    key: string): boolean {
  if (!target) return true;
  if (target.closest("input, textarea, select, [contenteditable=''], [contenteditable='true']")) {
    return false;
  }
  if (target.closest("button, a, [role='button']")) return key !== " " && key !== "Enter";
  return true;
}
