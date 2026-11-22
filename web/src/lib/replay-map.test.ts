import { describe, expect, it } from "vitest";

import maps from "../../public/radar/maps.json";
import {
  RADAR_FILTER, isLowerLevel, levelImage, loadRadars, radarFor, radarPixel,
  radarUnit, radarView, viewPixels, viewRadius, viewUnit, viewWorld,
} from "./replay-map";

const index = maps as unknown as Parameters<typeof radarFor>[0];

describe("radar source (§8.1)", () => {
  it("serves every CS2 map plus the three community maps from one pinned build", () => {
    const names = Object.keys(index!.maps).sort();
    for (const map of ["de_dust2", "de_mirage", "de_inferno", "de_nuke", "de_cbble",
      "de_ancient", "de_anubis", "de_overpass", "de_train", "de_vertigo", "de_cache",
      "de_debris", "de_eldorado", "de_poseidon", "cs_italy", "cs_office"]) {
      expect(names, map).toContain(map);
    }
    expect(index!.source?.commit).toMatch(/^[0-9a-f]{40}$/);
    // mesh drawing is gone: every entry is a real image
    for (const [name, entry] of Object.entries(index!.maps)) {
      expect(entry.image, name).toMatch(/^radar\/.+\.png$/);
      expect(entry.width).toBeGreaterThan(0);
      expect(entry.bounds![2]).toBeGreaterThan(0);
    }
  });

  it("keeps the native resolution of the extracted texture", () => {
    expect(radarFor(index, "de_dust2")!.width).toBe(1024);
    expect(radarFor(index, "de_debris")!.width).toBe(2048);      // RadGen renders at its own size
    // the 2048 image's scale stays per pixel, so the projection is unchanged by the size
    expect(radarFor(index, "de_debris")!.pixel_factor).toBe(1);
  });
});

describe("radar projection", () => {
  const mirage = radarFor(index, "de_mirage")!;

  it("uses the game's overview values", () => {
    expect(mirage.pos_x).toBe(-3230);
    expect(mirage.pos_y).toBe(1713);
    expect(mirage.scale).toBe(5);
    expect(mirage.width).toBe(1024);
  });

  it("maps the overview corner to pixel 0,0 and the far corner to width,height", () => {
    expect(radarPixel(mirage, mirage.pos_x, mirage.pos_y)).toEqual({ x: 0, y: 0 });
    const far = radarPixel(mirage, mirage.pos_x + mirage.width * mirage.scale,
      mirage.pos_y - mirage.height * mirage.scale);
    expect(far.x).toBeCloseTo(mirage.width, 6);
    expect(far.y).toBeCloseTo(mirage.height, 6);
    expect(radarUnit(mirage, mirage.pos_x, mirage.pos_y)).toEqual({ x: 0, y: 0 });
    expect(radarUnit(mirage, mirage.pos_x + mirage.width * mirage.scale,
      mirage.pos_y - mirage.height * mirage.scale)).toEqual({ x: 1, y: 1 });
  });

  it("keeps every committed anchor on its pixel", () => {
    for (const [name, entry] of Object.entries(index!.maps)) {
      for (const anchor of entry.anchors ?? []) {
        const pixel = radarPixel(entry, anchor.world[0], anchor.world[1]);
        expect(pixel.x, name).toBeCloseTo(anchor.pixel[0], 1);
        expect(pixel.y, name).toBeCloseTo(anchor.pixel[1], 1);
      }
      for (const anchor of entry.lower_anchors ?? []) {
        const pixel = radarPixel(entry, anchor.world[0], anchor.world[1]);
        expect(pixel.x, `${name} lower`).toBeCloseTo(anchor.pixel[0], 1);
        expect(pixel.y, `${name} lower`).toBeCloseTo(anchor.pixel[1], 1);
      }
    }
  });
});

describe("radar view (crisp, aspect correct)", () => {
  const dust2 = radarFor(index, "de_dust2")!;

  it("fits the opaque crop inside the stage without stretching", () => {
    const [bx, by, bw, bh] = dust2.bounds!;
    const view = radarView(dust2, false, 800, 600);
    expect(view.crop).toEqual([bx, by, bw, bh]);
    expect(view.width / view.height).toBeCloseTo(bw / bh, 6);
    expect(view.width).toBeLessThanOrEqual(800 + 1e-6);
    expect(view.height).toBeLessThanOrEqual(600 + 1e-6);
    // centred
    expect(view.x + view.width / 2).toBeCloseTo(400, 6);
    expect(view.y + view.height / 2).toBeCloseTo(300, 6);
  });

  it("zoom and pan move the image, not the geometry inside it", () => {
    const view = radarView(dust2, false, 800, 600);
    const zoomed = radarView(dust2, false, 800, 600, 2, { x: 10, y: -6 });
    expect(zoomed.scale).toBeCloseTo(view.scale * 2, 6);
    expect(zoomed.x).toBeCloseTo((800 - view.width * 2) / 2 + 10, 6);
    const world = [500, 900];
    const plain = viewWorld(view, world[0], world[1]);
    const close = viewWorld(zoomed, world[0], world[1]);
    const centrePlain = { x: 400, y: 300 };
    expect(close.x - centrePlain.x).toBeCloseTo((plain.x - centrePlain.x) * 2 + 10, 6);
    expect(viewRadius(zoomed, 100)).toBeCloseTo(viewRadius(view, 100) * 2, 6);
  });

  it("image pixels and 0..1 units land on the same screen point", () => {
    const view = radarView(dust2, false, 640, 640);
    const fromPixel = viewPixels(view, 700, 300);
    const fromUnit = viewUnit(view, 700 / dust2.width, 300 / dust2.height);
    expect(fromUnit.x).toBeCloseTo(fromPixel.x, 6);
    expect(fromUnit.y).toBeCloseTo(fromPixel.y, 6);
  });

  it("the default look is grey; the toggle is the original colour", () => {
    expect(RADAR_FILTER.grey).toContain("grayscale(1)");
    expect(RADAR_FILTER.colour).toBe("none");
  });
});

describe("levels", () => {
  it("splits nuke at the game's altitude band", () => {
    const nuke = radarFor(index, "de_nuke")!;
    expect(nuke.lower_z).toBe(-495);
    expect(isLowerLevel(nuke, -600)).toBe(true);
    expect(isLowerLevel(nuke, -100)).toBe(false);
    expect(levelImage(nuke, true)).toBe("radar/de_nuke_lower.png");
    expect(levelImage(nuke, false)).toBe("radar/de_nuke.png");
  });

  it("a single-level map never has a lower level", () => {
    const mirage = radarFor(index, "de_mirage")!;
    expect(isLowerLevel(mirage, -1000)).toBe(false);
    expect(levelImage(mirage, true)).toBe("radar/de_mirage.png");
  });

  it("returns null only when the map has no radar at all", () => {
    expect(radarFor(index, "de_not_a_map")).toBeNull();
    expect(radarFor(null, "de_mirage")).toBeNull();
  });
});

describe("loadRadars", () => {
  it("is null in a node test (no fetch), not a crash", async () => {
    await expect(loadRadars()).resolves.toBeNull();
  });
});
