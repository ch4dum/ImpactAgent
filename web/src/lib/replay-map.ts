/**
 * Radar projection for the 2D replay (docs/design/replay-standard.md §7.1).
 *
 * World (x, y) -> radar pixel uses the game's own overview values (`pos_x`, `pos_y`, `scale`)
 * taken from awpy's map_data and written to `public/radar/maps.json` by
 * `scripts/replay_maps.py`:  px = (x - pos_x) / scale,  py = (pos_y - y) / scale.
 *
 * The pixel origin is the top-left of the image. Maps without a radar (no overview values) fall
 * back to our own mesh plan (`MapPlan`: x0/y0/span on a square image, drawn by build_radar.py).
 */
import type { MapPlan } from "@/lib/types";

export type RadarEntry = {
  image: string;
  width: number;
  height: number;
  pos_x: number;
  pos_y: number;
  scale: number;
  lower_image: string | null;
  /** alt of the bottom of the upper level: z below this is the lower level */
  lower_z: number | null;
  /** opaque content box [x, y, w, h] — the PNGs carry transparent padding */
  bounds?: [number, number, number, number];
  lower_bounds?: [number, number, number, number] | null;
  anchors?: { world: [number, number, number]; pixel: [number, number] }[];
  lower_anchors?: { world: [number, number, number]; pixel: [number, number] }[];
};

export type RadarIndex = {
  source?: Record<string, string>;
  maps: Record<string, RadarEntry>;
};

/** Normalised point on a square image, origin top-left (0..1). */
export type UnitPoint = { x: number; y: number };

let pending: Promise<RadarIndex | null> | null = null;
let loaded: RadarIndex | null = null;

/** Load the committed radar index once per session; `null` when it cannot be read. */
export async function loadRadars(): Promise<RadarIndex | null> {
  if (loaded) return loaded;
  if (!pending) {
    pending = fetch("/radar/maps.json")
      .then((response) => (response.ok ? (response.json() as Promise<RadarIndex>) : null))
      .then((body) => {
        loaded = body;
        return body;
      })
      .catch(() => null);
  }
  return pending;
}

/** The entry for a map name (`de_mirage`), `null` when that map has no radar. */
export function radarFor(index: RadarIndex | null, map: string | null | undefined): RadarEntry | null {
  if (!index || !map) return null;
  return index.maps[map] ?? null;
}

/** Game world -> radar pixel (top-left origin), no image scaling. */
export function radarPixel(entry: RadarEntry, x: number, y: number): UnitPoint {
  return {
    x: (x - entry.pos_x) / entry.scale,
    y: (entry.pos_y - y) / entry.scale,
  };
}

/** The opaque box drawn on screen: crop the transparent padding so the map fills the height. */
export function radarBounds(entry: RadarEntry, lower: boolean): [number, number, number, number] {
  const bounds = lower ? entry.lower_bounds : entry.bounds;
  return bounds ?? [0, 0, entry.width, entry.height];
}

/** Game world -> normalised point inside the cropped image (0..1). */
export function radarUnit(entry: RadarEntry, x: number, y: number,
                         lower = false): UnitPoint {
  const [bx, by, bw, bh] = radarBounds(entry, lower);
  const pixel = radarPixel(entry, x, y);
  return { x: (pixel.x - bx) / bw, y: (pixel.y - by) / bh };
}

/** Is this z on the lower level? False for single-level maps. */
export function isLowerLevel(entry: RadarEntry | null, z: number | null | undefined): boolean {
  if (!entry || entry.lower_z === null || z === null || z === undefined) return false;
  return z < entry.lower_z;
}

/** The image to draw for the chosen level; the upper image is the default. */
export function levelImage(entry: RadarEntry, lower: boolean): string {
  return lower && entry.lower_image ? entry.lower_image : entry.image;
}

/** Mesh fallback (maps without real radar files): the existing plan box, normalised, y up. */
export function meshUnit(plan: MapPlan, x: number, y: number): UnitPoint {
  return {
    x: (x - plan.x0) / plan.span,
    y: 1 - (y - plan.y0) / plan.span,
  };
}
