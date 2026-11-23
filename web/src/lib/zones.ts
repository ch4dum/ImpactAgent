/**
 * Map Zones shapes and colouring (docs/design/replay-standard.md §9).
 *
 * The polygons are real nav-mesh areas unioned per in-game callout, built by
 * `scripts/build_zones.py` and served from `web/public/zones/<map>.json` in the same 0..1 image
 * space as the radar (`web/public/radar/maps.json`). No per-map fetch is needed on the server:
 * these are static assets, like the radars.
 */
import type { ZoneShape, ZonesFile } from "@/lib/types";

const cache = new Map<string, Promise<ZonesFile | null>>();

/** Load one map's zone file (once per session); `null` when that map has no zones (no demo yet). */
export function loadZones(map: string | null | undefined): Promise<ZonesFile | null> {
  if (!map) return Promise.resolve(null);
  const existing = cache.get(map);
  if (existing) return existing;
  const pending = fetch(`/zones/${map}.json?v1`)
    .then((response) => (response.ok ? (response.json() as Promise<ZonesFile>) : null))
    .catch(() => null);
  cache.set(map, pending);
  return pending;
}

/** Point-in-polygon (even-odd) over a zone's rings, so a click picks the real shape. */
export function insideZone(shape: ZoneShape, x: number, y: number): boolean {
  let inside = false;
  for (const polygon of shape.polygons) {
    for (const ring of [polygon.outer, ...polygon.holes]) {
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
        const [xi, yi] = ring[i];
        const [xj, yj] = ring[j];
        if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) {
          inside = !inside;
        }
      }
    }
  }
  return inside;
}

/** Bounding box of a zone in 0..1 units, for the label placement test. */
export function zoneBox(shape: ZoneShape): { x: number; y: number; w: number; h: number } {
  let minX = 1;
  let minY = 1;
  let maxX = 0;
  let maxY = 0;
  for (const polygon of shape.polygons) {
    for (const [x, y] of polygon.outer) {
      minX = Math.min(minX, x);
      minY = Math.min(minY, y);
      maxX = Math.max(maxX, x);
      maxY = Math.max(maxY, y);
    }
  }
  return { x: minX, y: minY, w: Math.max(0, maxX - minX), h: Math.max(0, maxY - minY) };
}

/** K/D -> colour: red below 1, amber at 1, green above; stronger = further away (§9). */
export function kdColours(kd: number | null): { fill: string; stroke: string; strength: number } {
  if (kd === null || Number.isNaN(kd)) {
    return { fill: "rgba(243,239,230,0.03)", stroke: "rgba(243,239,230,0.16)", strength: 0 };
  }
  const t = Math.max(-1, Math.min(1, (kd - 1) / 1.4));
  const hue = t >= 0 ? 45 + t * 95 : 45 + t * 45;             // 0 = amber, 140 = green, 0 = red
  const strength = Math.abs(t);
  return {
    fill: `hsla(${hue}, 52%, 46%, ${(0.14 + 0.30 * strength).toFixed(3)})`,
    stroke: `hsla(${hue}, 60%, 62%, ${(0.45 + 0.4 * strength).toFixed(3)})`,
    strength,
  };
}

/** The polygon path in 0..1 space scaled to a canvas size, for path hit tests and fills. */
export function zonePath(shape: ZoneShape, width: number, height: number,
                         toScreen: (x: number, y: number) => { x: number; y: number }): Path2D {
  const path = new Path2D();
  for (const polygon of shape.polygons) {
    polygon.outer.forEach(([x, y], index) => {
      const point = toScreen(x * width, y * height);
      if (index === 0) path.moveTo(point.x, point.y);
      else path.lineTo(point.x, point.y);
    });
    path.closePath();
    for (const hole of polygon.holes) {
      hole.forEach(([x, y], index) => {
        const point = toScreen(x * width, y * height);
        if (index === 0) path.moveTo(point.x, point.y);
        else path.lineTo(point.x, point.y);
      });
      path.closePath();
    }
  }
  return path;
}

/**
 * The zone under the pointer (review R227): the polygon that contains the point wins; only when no
 * polygon does (a gap between areas, or a map without a polygon file) the nearest centre within
 * `reach` px is used. A centre never steals a click from the polygon the pointer is really in.
 */
export function pickZone(places: Record<string, ZoneShape> | null | undefined,
                         centres: { name: string; x: number; y: number }[],
                         unit: [number, number], screen: { x: number; y: number },
                         reach = 16,
                         overlays: Record<string, ZoneShape> = {}): string | null {
  // a lower-floor overlay is drawn on top, so it is picked first
  for (const [name, shape] of Object.entries(overlays)) {
    if (insideZone(shape, unit[0], unit[1])) return name;
  }
  for (const [name, shape] of Object.entries(places ?? {})) {
    if (insideZone(shape, unit[0], unit[1])) return name;
  }
  let best: { name: string; distance: number } | null = null;
  for (const centre of centres) {
    const distance = Math.hypot(centre.x - screen.x, centre.y - screen.y);
    if (distance < reach && (!best || distance < best.distance)) best = { name: centre.name, distance };
  }
  return best?.name ?? null;
}

/** Where a zone's name goes: the pole of inaccessibility from the build, else the centroid. */
export function zoneAnchor(shape: ZoneShape): [number, number] {
  return shape.label ?? shape.centroid;
}

/**
 * The overlays the page draws (grid style, owner 2026-11-23): a callout under another floor that
 * HAS events in the current filter, as a ZoneShape of its own blocks. Without events it stays
 * hidden like any empty zone.
 */
export function visibleOverlays(places: Record<string, ZoneShape> | null | undefined,
                                hasEvents: (name: string) => boolean): Record<string, ZoneShape> {
  const out: Record<string, ZoneShape> = {};
  for (const [name, shape] of Object.entries(places ?? {})) {
    if (!shape.overlay || !hasEvents(name)) continue;
    out[name] = { polygons: shape.overlay.polygons, centroid: shape.overlay.label,
      label: shape.overlay.label, areas: shape.areas };
  }
  return out;
}
