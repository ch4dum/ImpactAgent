/**
 * Radar projection for the 2D replay and Map Zones (docs/design/replay-standard.md §8.1, §9).
 *
 * Every radar comes from one pinned game build (`web/public/radar/maps.json`, built by
 * `scripts/replay_maps.py`): the game's own overhead texture plus `pos_x / pos_y / scale` from the
 * same commit's `resource/overviews/<map>.txt`, so pixel = (x - pos_x) / scale and
 * (pos_y - y) / scale for both the image and everything drawn on it.
 *
 * `radarView` turns an entry into the exact rectangle the image occupies on screen (aspect-fit
 * inside the stage, scaled by zoom/pan), and the `view*` helpers convert world / image-pixel /
 * 0..1-unit coordinates into that same screen space, so markers, utility and zone polygons can
 * never drift apart.
 */

export type RadarEntry = {
  image: string;
  width: number;
  height: number;
  pos_x: number;
  pos_y: number;
  /** world units per image pixel (already adjusted from the overview's 1024 px reference) */
  scale: number;
  raw_scale?: number;
  pixel_factor?: number;
  rotate?: number | null;
  zoom?: number | null;
  lower_image: string | null;
  /** alt of the bottom of the upper level: z below this is the lower level */
  lower_z: number | null;
  /** opaque content box [x, y, w, h] — the PNGs carry transparent padding */
  bounds: [number, number, number, number];
  lower_bounds?: [number, number, number, number] | null;
  anchors?: { world: [number, number, number]; pixel: [number, number] }[];
  lower_anchors?: { world: [number, number, number]; pixel: [number, number] }[];
  /** loading-screen spawn / site positions from Valve's overview file, as 0..1 image fractions */
  overview_anchors?: Record<string, [number, number]>;
  source?: "valve" | "radgen";
};

export type RadarIndex = {
  source?: Record<string, string>;
  maps: Record<string, RadarEntry>;
};

/** Normalised point on the full image, origin top-left (0..1). */
export type UnitPoint = { x: number; y: number };
export type ScreenPoint = { x: number; y: number };

/** The radar image's rectangle on screen plus the crop it draws. */
export type RadarView = {
  entry: RadarEntry;
  lower: boolean;
  /** the crop of the image that is drawn, in image pixels */
  crop: [number, number, number, number];
  /** the crop's rectangle on screen, in CSS pixels */
  x: number;
  y: number;
  width: number;
  height: number;
  /** CSS pixels per image pixel */
  scale: number;
};

/** Greyscale default (the cs2lens look) and the original colours behind a toggle. */
export const RADAR_FILTER = {
  grey: "grayscale(1) brightness(1.05) contrast(1.02)",
  /** Map Zones draws many translucent fills over the map, so the base is lifted a little. */
  greyBright: "grayscale(1) brightness(1.3) contrast(1.02)",
  colour: "none",
} as const;

let pending: Promise<RadarIndex | null> | null = null;
let loaded: RadarIndex | null = null;

/** Load the committed radar index once per session; `null` when it cannot be read. */
export async function loadRadars(): Promise<RadarIndex | null> {
  if (loaded) return loaded;
  if (!pending) {
    pending = fetch(`/radar/maps.json?${RADAR_REV}`)
      .then((response) => (response.ok ? (response.json() as Promise<RadarIndex>) : null))
      .then((body) => {
        loaded = body;
        return body;
      })
      .catch(() => null);
  }
  return pending;
}

// one cache-busting token: the asset set changed with the pinned build, not per page load
const RADAR_REV = "v3";

/** The entry for a map name (`de_mirage`), `null` when that map has no radar. */
export function radarFor(index: RadarIndex | null, map: string | null | undefined): RadarEntry | null {
  if (!index || !map) return null;
  return index.maps[map] ?? null;
}

/** Game world -> radar pixel (top-left origin), no image scaling. */
export function radarPixel(entry: RadarEntry, x: number, y: number): ScreenPoint {
  return {
    x: (x - entry.pos_x) / entry.scale,
    y: (entry.pos_y - y) / entry.scale,
  };
}

/** Game world -> 0..1 of the full image (independent of the crop / zoom). */
export function radarUnit(entry: RadarEntry, x: number, y: number): UnitPoint {
  const pixel = radarPixel(entry, x, y);
  return { x: pixel.x / entry.width, y: pixel.y / entry.height };
}

/** The opaque box drawn on screen: crop the transparent padding so the map fills the stage. */
export function radarBounds(entry: RadarEntry, lower: boolean): [number, number, number, number] {
  const bounds = lower ? entry.lower_bounds : entry.bounds;
  return bounds ?? [0, 0, entry.width, entry.height];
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

/** The crop of the drawn level. */
export function levelBounds(entry: RadarEntry, lower: boolean): [number, number, number, number] {
  return radarBounds(entry, lower);
}

/**
 * The rectangle the radar occupies inside a stage of `boxW x boxH`: aspect-fit the crop box, then
 * apply zoom (>= 1) and pan (CSS px). Native resolution: the caller draws the image into exactly
 * this rectangle at devicePixelRatio, so nothing is stretched.
 */
export function radarView(entry: RadarEntry, lower: boolean, boxW: number, boxH: number,
                          zoom = 1, pan: { x: number; y: number } = { x: 0, y: 0 }): RadarView {
  const crop = radarBounds(entry, lower);
  const fit = Math.min(boxW / crop[2], boxH / crop[3]);
  const scale = fit * Math.max(1, zoom);
  const width = crop[2] * scale;
  const height = crop[3] * scale;
  return {
    entry, lower, crop, scale,
    x: (boxW - width) / 2 + pan.x,
    y: (boxH - height) / 2 + pan.y,
    width, height,
  };
}

/**
 * Where the FULL image element goes so that its crop lands on `view` (§8.10): an `<img>` cannot
 * crop, so it is drawn at its whole size, shifted by the crop origin. Drawing the whole image into
 * the crop rectangle (what 2f4e371 did) squeezed every map with transparent padding - de_ancient's
 * crop is 746 x 859 of 1024, so the players walked off the drawn map.
 */
export function viewImageRect(view: RadarView): { x: number; y: number; width: number; height: number } {
  return {
    x: view.x - view.crop[0] * view.scale,
    y: view.y - view.crop[1] * view.scale,
    width: view.entry.width * view.scale,
    height: view.entry.height * view.scale,
  };
}

/** Image pixel -> screen. */
export function viewPixels(view: RadarView, px: number, py: number): ScreenPoint {
  return {
    x: view.x + (px - view.crop[0]) * view.scale,
    y: view.y + (py - view.crop[1]) * view.scale,
  };
}

/** 0..1 of the full image -> screen (zone polygons are stored this way). */
export function viewUnit(view: RadarView, ux: number, uy: number): ScreenPoint {
  return viewPixels(view, ux * view.entry.width, uy * view.entry.height);
}

/** Game world -> screen. */
export function viewWorld(view: RadarView, x: number, y: number): ScreenPoint {
  const pixel = radarPixel(view.entry, x, y);
  return viewPixels(view, pixel.x, pixel.y);
}

/** A world-space radius in screen pixels. */
export function viewRadius(view: RadarView, world: number): number {
  return (world / view.entry.scale) * view.scale;
}

/** Draw the level image into the view, greyscale by default (replay-standard §8.1). */
export function drawRadar(ctx: CanvasRenderingContext2D, image: HTMLImageElement | null,
                          view: RadarView, colour = false, filter?: string): void {
  if (!image || !image.complete || !image.naturalWidth) return;
  ctx.save();
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.filter = colour ? RADAR_FILTER.colour : (filter ?? RADAR_FILTER.grey);
  const [cx, cy, cw, ch] = view.crop;
  ctx.drawImage(image, cx, cy, cw, ch, view.x, view.y, view.width, view.height);
  ctx.restore();
}
