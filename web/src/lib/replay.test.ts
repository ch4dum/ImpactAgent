import { describe, expect, it } from "vitest";

import {
  clock, firstTick, interpolate, interpolateAngle, lastTick, project, sampleAt,
  secondsAt, secondsFromTick, tickFromSeconds, toPixels, weaponLabel, zoneOwnersAt, zoneSide,
} from "./replay";
import type { MapPlan, ReplayZoneControl } from "./types";

const plan: MapPlan = { map: "de_test", size: 1024, x0: -100, y0: -200, span: 1000, image: "/maps/de_test" };

describe("map projection", () => {
  it("maps world units into a 0..1 square and flips y for the canvas", () => {
    expect(project(plan, { x: -100, y: -200 })).toEqual({ x: 0, y: 1 });
    expect(project(plan, { x: 900, y: 800 })).toEqual({ x: 1, y: 0 });
    expect(project(plan, { x: 400, y: 300 })).toEqual({ x: 0.5, y: 0.5 });
  });

  it("scales to pixels", () => {
    expect(toPixels(plan, { x: 400, y: 300 }, 512)).toEqual({ x: 256, y: 256 });
  });
});

describe("zone overlay", () => {
  const overlay: ReplayZoneControl = {
    bucket_s: 5,
    zones: [{ name: "Middle", x: 0, y: 0 }, { name: "BombsiteA", x: 1, y: 1 }],
    buckets: [
      { second: 0, owners: { Middle: "a", BombsiteA: "b" } },
      { second: 10, owners: { Middle: "b" } },
    ],
  };

  it("shows a bucket only after its last sample (no future information)", () => {
    expect(zoneOwnersAt(overlay, 0)).toEqual({});
    expect(zoneOwnersAt(overlay, 4.9)).toEqual({});
    expect(zoneOwnersAt(overlay, 5)).toEqual({ Middle: "a", BombsiteA: "b" });
    expect(zoneOwnersAt(overlay, 9)).toEqual({ Middle: "a", BombsiteA: "b" });
    expect(zoneOwnersAt(overlay, 10)).toEqual({ Middle: "a", BombsiteA: "b" });
    expect(zoneOwnersAt(overlay, 14.9)).toEqual({ Middle: "a", BombsiteA: "b" });
    expect(zoneOwnersAt(overlay, 15)).toEqual({ Middle: "b" });
  });

  it("draws nothing before the freeze end or without data", () => {
    expect(zoneOwnersAt(overlay, -0.5)).toEqual({});
    expect(zoneOwnersAt(null, 5)).toEqual({});
    expect(zoneOwnersAt({ ...overlay, buckets: [] }, 5)).toEqual({});
  });

  it("colours a zone by the side of the owning team in that round", () => {
    expect(zoneSide("a", "a")).toBe("CT");
    expect(zoneSide("b", "a")).toBe("T");
    expect(zoneSide("a", "b")).toBe("T");     // after the half: team a is T and its dots are T
    expect(zoneSide("b", "b")).toBe("CT");
    expect(zoneSide("a", null)).toBe(null);
  });
});

describe("sampling the 8 Hz track", () => {
  const ticks = [1000, 1008, 1016];
  const xs = [10, 20, null];

  it("interpolates between samples", () => {
    const sample = sampleAt(ticks, xs, 1004);
    expect(sample.value).toBe(10);
    expect(sample.next).toBe(20);
    expect(interpolate(sample)).toBe(15);
  });

  it("clamps before the first and after the last tick", () => {
    expect(interpolate(sampleAt(ticks, xs, 900))).toBe(10);
    expect(interpolate(sampleAt(ticks, xs, 5000))).toBe(null);
  });

  it("returns the next value when the previous sample is missing", () => {
    expect(interpolate(sampleAt(ticks, [null, 20, 30], 1004))).toBe(20);
    expect(interpolate(sampleAt([], [], 1))).toBe(null);
  });

  it("interpolates angles the short way round", () => {
    expect(interpolateAngle(170, -170, 0.5)).toBe(180);
    expect(interpolateAngle(null, 90, 0.4)).toBe(90);
    expect(interpolateAngle(90, null, 0.4)).toBe(90);
  });
});

describe("round clock and deep links", () => {
  const payload = {
    frames: { ticks: [900, 928, 1200] },
    round: { freeze_end_tick: 928, end_tick: 1400 },
  };

  it("formats seconds", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(75)).toBe("1:15");
    expect(clock(null)).toBe("–");
    expect(secondsAt({ freeze_end_tick: 928 }, 1056, 64)).toBe(2);
  });

  it("converts ?t= seconds to a tick and back, clamped to the round", () => {
    expect(tickFromSeconds(payload, 2, 64)).toBe(1056);
    expect(tickFromSeconds(payload, -60, 64)).toBe(900);
    expect(tickFromSeconds(payload, 600, 64)).toBe(1200);
    expect(secondsFromTick(payload, 1056, 64)).toBe(2);
    expect(firstTick(payload)).toBe(900);
    expect(lastTick(payload)).toBe(1200);
  });

  it("labels weapons without leaking engine names", () => {
    expect(weaponLabel("m4a1_silencer")).toBe("M4A1-S");
    expect(weaponLabel("new_gun")).toBe("new gun");
    expect(weaponLabel("")).toBe("");
  });
});
