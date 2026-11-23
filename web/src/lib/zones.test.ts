import { describe, expect, it } from "vitest";

import fs from "node:fs";
import path from "node:path";

import { insideZone, kdColours, zoneBox } from "./zones";
import type { ZoneShape } from "./types";

const zonesDir = path.join(process.cwd(), "public", "zones");
const files = fs.existsSync(zonesDir)
  ? fs.readdirSync(zonesDir).filter((name) => name.endsWith(".json"))
  : [];

const square: ZoneShape = {
  polygons: [{ outer: [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3], [0.1, 0.3]], holes: [] }],
  centroid: [0.2, 0.2],
  areas: 4,
};

describe("zone files (§9)", () => {
  it("exist for the maps we have demos of", () => {
    expect(files).toEqual(expect.arrayContaining([
      "de_ancient.json", "de_dust2.json", "de_inferno.json", "de_mirage.json",
    ]));
  });

  it("hold real polygons in 0..1 image space with a projection that matches the radar", () => {
    const radar = JSON.parse(
      fs.readFileSync(path.join(process.cwd(), "public", "radar", "maps.json"), "utf-8"),
    ) as { maps: Record<string, { pos_x: number; pos_y: number; scale: number; width: number }> };
    for (const name of files) {
      const payload = JSON.parse(fs.readFileSync(path.join(zonesDir, name), "utf-8"));
      const map = radar.maps[payload.map];
      expect(map, payload.map).toBeTruthy();
      expect(payload.projection.pos_x).toBeCloseTo(map.pos_x, 4);
      expect(payload.projection.pos_y).toBeCloseTo(map.pos_y, 4);
      expect(payload.projection.scale).toBeCloseTo(map.scale, 4);
      expect(payload.projection.width).toBe(map.width);
      const places = Object.entries(payload.places);
      expect(places.length).toBeGreaterThan(8);
      for (const [place, zone] of places as [string, ZoneShape][]) {
        expect(zone.polygons.length, place).toBeGreaterThan(0);
        for (const polygon of zone.polygons) {
          expect(polygon.outer.length, place).toBeGreaterThanOrEqual(3);
          for (const [x, y] of polygon.outer) {
            expect(x, place).toBeGreaterThanOrEqual(0);
            expect(x, place).toBeLessThanOrEqual(1);
            expect(y, place).toBeGreaterThanOrEqual(0);
            expect(y, place).toBeLessThanOrEqual(1);
          }
        }
        expect(zone.areas, place).toBeGreaterThan(0);
      }
    }
  });
});

describe("zone helpers", () => {
  it("hit-tests the real polygon, holes included", () => {
    expect(insideZone(square, 0.2, 0.2)).toBe(true);
    expect(insideZone(square, 0.05, 0.2)).toBe(false);
    const withHole: ZoneShape = {
      ...square,
      polygons: [{ outer: square.polygons[0].outer, holes: [[[0.15, 0.15], [0.25, 0.15], [0.25, 0.25], [0.15, 0.25]]] }],
    };
    expect(insideZone(withHole, 0.2, 0.2)).toBe(false);
  });

  it("colours by distance from K/D 1.0 (red -> amber -> green)", () => {
    const low = kdColours(0.2);
    const even = kdColours(1);
    const high = kdColours(2.5);
    expect(low.strength).toBeGreaterThan(0.4);
    expect(even.strength).toBe(0);
    expect(high.strength).toBeGreaterThan(0.4);
    expect(low.fill).toContain("hsla");
    expect(high.fill).toContain("hsla");
    // hue: low near red, high near green
    const hue = (value: string) => Number(value.match(/hsla\((\d+)/)![1]);
    expect(hue(low.fill)).toBeLessThan(45);
    expect(hue(high.fill)).toBeGreaterThan(90);
    // a zone with no events is only outlined
    expect(kdColours(null).strength).toBe(0);
  });

  it("reports a bounding box for the label fit test", () => {
    expect(zoneBox(square)).toEqual({ x: 0.1, y: 0.1, w: expect.closeTo(0.2, 6), h: expect.closeTo(0.2, 6) });
  });
});

describe("zone picking (R227)", () => {
  it("the polygon under the pointer beats a nearer centre; centres only fill the gaps", async () => {
    const { pickZone } = await import("./zones");
    const big = { polygons: [{ outer: [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5], [0.1, 0.1]] as [number, number][], holes: [] }], centroid: [0.3, 0.3] as [number, number], areas: 10 };
    const small = { polygons: [{ outer: [[0.5, 0.1], [0.55, 0.1], [0.55, 0.15], [0.5, 0.15], [0.5, 0.1]] as [number, number][], holes: [] }], centroid: [0.525, 0.125] as [number, number], areas: 1 };
    const places = { Big: big, Small: small };
    const centres = [{ name: "Small", x: 105, y: 25 }, { name: "Big", x: 60, y: 60 }];
    // pointer inside Big, 5 px from Small's centre: Big
    expect(pickZone(places, centres, [0.49, 0.12], { x: 100, y: 25 })).toBe("Big");
    // outside every polygon: the nearest centre within reach
    expect(pickZone(places, centres, [0.9, 0.9], { x: 108, y: 25 })).toBe("Small");
    expect(pickZone(places, centres, [0.9, 0.9], { x: 300, y: 300 })).toBeNull();
    // a map without a polygon file: centres only
    expect(pickZone(null, centres, [0, 0], { x: 61, y: 59 })).toBe("Big");
  });
});

describe("zone label anchor", () => {
  it("uses the pole of inaccessibility from the build, else the centroid", async () => {
    const { zoneAnchor } = await import("./zones");
    const base = { polygons: [], centroid: [0.1, 0.2] as [number, number], areas: 1 };
    expect(zoneAnchor(base)).toEqual([0.1, 0.2]);
    expect(zoneAnchor({ ...base, label: [0.3, 0.4] })).toEqual([0.3, 0.4]);
  });

  it("every committed zone file carries a label inside the image", async () => {
    const { readFileSync, readdirSync } = await import("node:fs");
    const dir = `${process.cwd()}/public/zones`;
    for (const file of readdirSync(dir).filter((name) => name.endsWith(".json"))) {
      const body = JSON.parse(readFileSync(`${dir}/${file}`, "utf8"));
      for (const zone of Object.values(body.places) as { label?: number[] }[]) {
        expect(zone.label).toBeDefined();
        expect(zone.label![0]).toBeGreaterThanOrEqual(0);
        expect(zone.label![1]).toBeLessThanOrEqual(1);
      }
    }
  });
});

describe("lower-floor overlays (grid style)", () => {
  const square = (x: number, y: number, s: number) => ({
    outer: [[x, y], [x + s, y], [x + s, y + s], [x, y + s], [x, y]] as [number, number][], holes: [],
  });
  const places = {
    Middle: { polygons: [square(0.1, 0.1, 0.4)], centroid: [0.3, 0.3] as [number, number], areas: 9 },
    Underpass: {
      polygons: [], centroid: [0.3, 0.3] as [number, number], areas: 3,
      overlay: { polygons: [square(0.25, 0.25, 0.1)], label: [0.3, 0.3] as [number, number] },
    },
  };
  it("is shown and clickable only when the callout has events", async () => {
    const { pickZone, visibleOverlays } = await import("./zones");
    const none = visibleOverlays(places, () => false);
    expect(Object.keys(none)).toEqual([]);
    expect(pickZone(places, [], [0.3, 0.3], { x: 0, y: 0 }, 16, none)).toBe("Middle");
    const shown = visibleOverlays(places, (name) => name === "Underpass");
    expect(Object.keys(shown)).toEqual(["Underpass"]);
    // drawn on top, so it wins the click inside its blocks; outside them Middle still answers
    expect(pickZone(places, [], [0.3, 0.3], { x: 0, y: 0 }, 16, shown)).toBe("Underpass");
    expect(pickZone(places, [], [0.15, 0.15], { x: 0, y: 0 }, 16, shown)).toBe("Middle");
  });
});
