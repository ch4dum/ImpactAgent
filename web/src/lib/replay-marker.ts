/**
 * Pure geometry / naming for the replay player marker (replay-standard §8.3, §8.8, §8.10).
 * Kept out of the component so the layer maths can be unit-tested without a DOM.
 */
import { iconStem } from "@/lib/weapon-icons";

const r2 = (value: number) => Math.round(value * 100) / 100;

/** Half-angle (radians) where the direction nub leaves the circle. */
const NUB_HALF = (28 * Math.PI) / 180;
/** Nub tip distance from the centre, in radii (sticks out ~1/3 r, §8.3). */
const NUB_TIP = 1.34;
/** The white ring: fill radius = ring radius - this many px. */
export const RING_WIDTH = 2;
/** Fixed screen-space shadow offset, as if lit from one place top-left (§8.10). */
export const SHADOW_OFFSET = { x: 1, y: 1.5 } as const;

/**
 * Circle of `radius` CENTRED ON THE ORIGIN with a triangular nub pointing +x. Both nub base points
 * lie on the circle, so the arc's centre is (0, 0) - 2f4e371 put them inside the circle, which moved
 * the arc's centre back by 0.33 r and made the scaled fill sit forward of the ring.
 */
export function markerOutline(radius: number): string {
  const bx = radius * Math.cos(NUB_HALF);
  const by = radius * Math.sin(NUB_HALF);
  return `M ${r2(bx)} ${r2(-by)} L ${r2(radius * NUB_TIP)} 0 L ${r2(bx)} ${r2(by)} `
    + `A ${r2(radius)} ${r2(radius)} 0 1 1 ${r2(bx)} ${r2(-by)} Z`;
}

/** A plain circle path centred on the origin. */
export function circlePath(radius: number): string {
  return `M ${r2(radius)} 0 A ${r2(radius)} ${r2(radius)} 0 1 1 ${r2(-radius)} 0 `
    + `A ${r2(radius)} ${r2(radius)} 0 1 1 ${r2(radius)} 0 Z`;
}

export type MarkerLayer = { d: string; transform: string };

/**
 * The three layers of one marker. All share ONE rotation (the yaw) and ONE centre; only the shadow
 * carries a fixed screen-space offset applied after the rotation, so it has the rotated shape of the
 * marker and never points a fixed way.
 */
export function markerLayers(yaw: number, radius: number):
  { shadow: MarkerLayer; ring: MarkerLayer; fill: MarkerLayer; angle: number } {
  const angle = r2(-yaw);
  const rotate = `rotate(${angle})`;
  const outline = markerOutline(radius);
  return {
    angle,
    shadow: { d: outline, transform: `translate(${SHADOW_OFFSET.x} ${SHADOW_OFFSET.y}) ${rotate}` },
    ring: { d: outline, transform: rotate },
    fill: { d: circlePath(radius - RING_WIDTH), transform: rotate },
  };
}

const GRENADE_STEMS = new Set([
  "smokegrenade", "flashbang", "hegrenade", "molotov", "incgrenade", "decoy",
]);

/**
 * The grenade icon stem of a weapon name, or null. The replay frames carry DISPLAY names
 * ("smoke grenade", "high explosive grenade", "incendiary grenade", "decoy grenade"); 2f4e371 only
 * matched internal names, so only flashbang / molotov were ever recognised as a grenade in hand.
 */
export function grenadeStem(weapon: string | null | undefined): string | null {
  const stem = iconStem(weapon);
  return stem && GRENADE_STEMS.has(stem) ? stem : null;
}

/** A gun for the above-name icon: not a grenade, knife or the bomb. */
export function isGunStem(stem: string | null | undefined): boolean {
  if (!stem) return false;
  if (GRENADE_STEMS.has(stem)) return false;
  if (stem === "c4" || stem === "planted_c4") return false;
  return !(stem.startsWith("knife") || stem === "bayonet");
}

/**
 * Where a held grenade sits: in the right hand, front-side of the dot, rotating with the yaw, icon
 * top pointing forward. Returns the group transform (icon drawn centred on the origin).
 */
export function gripPlacement(yaw: number, radius: number): string {
  const along = radius * 0.95;
  const beside = radius * 0.95;
  return `rotate(${r2(-yaw)}) translate(${r2(along)} ${r2(beside)}) rotate(90)`;
}

/** The size a held grenade is drawn at: about the dot's diameter (§8.8). */
export function gripHeight(radius: number): number {
  return r2(radius * 1.8);
}

const MAX_LABEL = 14;

/**
 * The map label is the same name the team panels show (§8.10): the display name, which the API
 * already replaces by "Player N" for a redacted player. The P1..P10 label is only a fallback when
 * the payload has no name at all.
 */
export function mapLabel(player: { label: string; name?: string | null } | undefined,
                         fallback: string): string {
  const name = player?.name?.trim();
  if (!name) return player?.label ?? fallback;
  const chars = [...name];
  return chars.length > MAX_LABEL ? `${chars.slice(0, MAX_LABEL - 1).join("")}…` : name;
}

/** Spread radius of a molotov / incendiary in world units (evidence: replay-standard §12). */
export const FIRE_RADIUS = 200;

/** 0.25..1: the fire grows in over 0.6 s and shrinks over its last 0.8 s. */
export function fireScale(tick: number, start: number, end: number, rate: number): number {
  const growth = Math.min(1, Math.max(0, (tick - start) / (rate * 0.6)));
  const shrink = Math.min(1, Math.max(0, (end - tick) / (rate * 0.8)));
  return Math.max(0.25, Math.min(growth, shrink));
}

/** Per frame: the gun stem to show above the name (see `gunFor` in replay-map.tsx). */
export function gunTrack(stems: (string | null)[]): (string | null)[] {
  const out: (string | null)[] = [];
  let last: string | null = null;
  for (const stem of stems) {
    if (isGunStem(stem)) last = stem;
    out.push(last);
  }
  let next: string | null = null;
  for (let at = out.length - 1; at >= 0; at -= 1) {
    if (isGunStem(stems[at])) next = stems[at];
    if (out[at] === null) out[at] = next;
  }
  return out;
}

/** Screen offset of the held grenade from the dot centre: the translation inside `gripPlacement`. */
export function gripOffset(yaw: number, radius: number): { x: number; y: number } {
  const theta = (-yaw * Math.PI) / 180;
  const a = radius * 0.95;
  const b = radius * 0.95;
  return { x: a * Math.cos(theta) - b * Math.sin(theta), y: a * Math.sin(theta) + b * Math.cos(theta) };
}

/** Seconds over which a thrown grenade slides from the hand onto its real path (no pop, §8.8). */
export const RELEASE_SECONDS = 0.25;

/** Farther than this between two 8 Hz samples is a respawn / teleport, never walked (units). */
export const TELEPORT_UNITS = 300;

type PoseColumns = {
  x: (number | null)[]; y: (number | null)[]; yaw: (number | null)[];
  z?: (number | null)[]; alive: number[];
};

/**
 * Where a player is drawn at an exact tick (review R237): position and yaw interpolated between
 * the two 8 Hz samples around it (yaw along the short way round, so ±180° never spins the nub),
 * except across a death / respawn or a teleport, where the earlier sample is kept.
 * `index` is the sample the discrete columns (alive, weapon, flags) are read from.
 */
export function playerPose(player: PoseColumns, ticks: number[], tick: number):
  { index: number; x: number | null; y: number | null; z: number | null; yaw: number } {
  let index = 0;
  let lo = 0;
  let hi = ticks.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (ticks[mid] <= tick) {
      index = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  const next = Math.min(index + 1, ticks.length - 1);
  const x0 = player.x[index] ?? null;
  const y0 = player.y[index] ?? null;
  const yaw0 = player.yaw[index] ?? 0;
  const z0 = player.z?.[index] ?? null;
  const span = ticks[next] - ticks[index];
  const fraction = span > 0 ? Math.max(0, Math.min(1, (tick - ticks[index]) / span)) : 0;
  const x1 = player.x[next] ?? null;
  const y1 = player.y[next] ?? null;
  const same = next !== index && player.alive[index] === player.alive[next];
  const near = x0 !== null && y0 !== null && x1 !== null && y1 !== null
    && Math.hypot(x1 - x0, y1 - y0) <= TELEPORT_UNITS;
  if (!same || !near || fraction === 0 || x0 === null || y0 === null || x1 === null || y1 === null) {
    return { index, x: x0, y: y0, z: z0, yaw: yaw0 };
  }
  const yaw1 = player.yaw[next] ?? yaw0;
  const delta = ((yaw1 - yaw0 + 540) % 360) - 180;
  const z1 = player.z?.[next] ?? z0;
  return {
    index,
    x: x0 + (x1 - x0) * fraction,
    y: y0 + (y1 - y0) * fraction,
    z: z0 === null || z1 === null ? z0 : z0 + (z1 - z0) * fraction,
    yaw: yaw0 + delta * fraction,
  };
}
