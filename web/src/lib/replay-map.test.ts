import { describe, expect, it } from "vitest";

import maps from "../../public/radar/maps.json";
import {
  isLowerLevel, levelImage, loadRadars, meshUnit, radarFor, radarPixel, radarUnit,
} from "./replay-map";
import type { MapPlan } from "./types";

const index = maps as unknown as Parameters<typeof radarFor>[0];

describe("radar projection", () => {
  const mirage = radarFor(index, "de_mirage")!;

  it("uses the game's overview values", () => {
    expect(mirage.pos_x).toBe(-3230);
    expect(mirage.pos_y).toBe(1713);
    expect(mirage.scale).toBe(5);
    expect(mirage.width).toBe(1024);
  });

  it("maps the overview corner to pixel 0,0 and the far corner to 1024,1024", () => {
    expect(radarPixel(mirage, mirage.pos_x, mirage.pos_y)).toEqual({ x: 0, y: 0 });
    const far = radarPixel(mirage, mirage.pos_x + mirage.width * mirage.scale,
      mirage.pos_y - mirage.height * mirage.scale);
    expect(far.x).toBeCloseTo(mirage.width, 6);
    expect(far.y).toBeCloseTo(mirage.height, 6);
    // the drawable point is normalised inside the opaque crop, not the transparent padding
    const [bx, by, bw, bh] = mirage.bounds!;
    expect(radarUnit(mirage, mirage.pos_x + bx * mirage.scale,
      mirage.pos_y - by * mirage.scale)).toEqual({ x: 0, y: 0 });
    expect(radarUnit(mirage, mirage.pos_x + (bx + bw) * mirage.scale,
      mirage.pos_y - (by + bh) * mirage.scale)).toEqual({ x: 1, y: 1 });
  });

  it("keeps every committed anchor on its pixel", () => {
    for (const [name, entry] of Object.entries(index!.maps)) {
      for (const anchor of entry.anchors ?? []) {
        const pixel = radarPixel(entry, anchor.world[0], anchor.world[1]);
        expect(pixel.x, name).toBeCloseTo(anchor.pixel[0], 1);
        expect(pixel.y, name).toBeCloseTo(anchor.pixel[1], 1);
      }
    }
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

  it("returns null for a map without radar (mesh fallback)", () => {
    expect(radarFor(index, "de_cbble")).toBeNull();
    expect(radarFor(null, "de_mirage")).toBeNull();
  });
});

describe("mesh fallback", () => {
  it("uses the plan box and flips y", () => {
    const plan: MapPlan = { map: "de_test", size: 1024, x0: -100, y0: -200, span: 1000,
      image: "/maps/de_test" };
    expect(meshUnit(plan, -100, -200)).toEqual({ x: 0, y: 1 });
    expect(meshUnit(plan, 400, 300)).toEqual({ x: 0.5, y: 0.5 });
  });
});

describe("loadRadars", () => {
  it("is null in a node test (no fetch), not a crash", async () => {
    await expect(loadRadars()).resolves.toBeNull();
  });
});
