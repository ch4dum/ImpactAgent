import { describe, expect, it } from "vitest";

import {
  clock, firstTick, interpolate, interpolateAngle, lastTick, sampleAt,
  secondsAt, secondsFromTick, tickFromSeconds, weaponLabel,
} from "./replay";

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

  it("knows the round bounds", () => {
    const data = { round: { freeze_end_tick: 1100, end_tick: 2000 }, frames: { ticks } };
    expect(firstTick(data)).toBe(1000);
    expect(lastTick(data)).toBe(1016);
    expect(firstTick({ round: { freeze_end_tick: 1100 }, frames: { ticks: [] } })).toBe(1100);
  });

  it("returns the next value when the previous sample is missing", () => {
    expect(interpolate(sampleAt(ticks, [null, 20, 30], 1004))).toBe(20);
  });

  it("keeps angles on the short way round", () => {
    expect(interpolateAngle(350, 10, 0.5)).toBeCloseTo(360, 6);
    expect(interpolateAngle(10, 350, 0.5)).toBeCloseTo(0, 6);
    expect(interpolateAngle(null, 42, 0.5)).toBe(42);
  });

  it("converts ticks and seconds both ways", () => {
    const round = { freeze_end_tick: 6400, end_tick: 8000 };
    const frames = { ticks: [6100, 6400, 8000] };
    expect(secondsAt(round, 6400 + 128, 64)).toBe(2);
    expect(secondsFromTick({ round }, 6400 + 128, 64)).toBe(2);
    expect(tickFromSeconds({ round, frames }, 2, 64)).toBe(6528);
  });

  it("formats the clock", () => {
    expect(clock(0)).toBe("0:00");
    expect(clock(97)).toBe("1:37");
    expect(clock(115)).toBe("1:55");
    expect(clock(null)).toBe("–");
  });

  it("resolves display names through the weapon aliases", () => {
    expect(weaponLabel("ak47")).toBe("AK-47");
    expect(weaponLabel("knife_flip")).toContain("Knife");
  });
});
