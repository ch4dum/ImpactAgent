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

describe("round clock and bomb rings (R213, R236)", () => {
  const round = { freeze_end_tick: 1000, end_tick: 9000, plant_tick: 5000, defuse_tick: 6000 };
  it("round timer, then C4, stopped by the defuse", async () => {
    const { roundClock } = await import("./replay");
    expect(roundClock(round, 1000, 64)).toEqual({ seconds: 115, bomb: false });
    expect(roundClock(round, 5000, 64)).toEqual({ seconds: 40, bomb: true });
    expect(roundClock(round, 6000, 64).seconds).toBeCloseTo(40 - 1000 / 64);
    expect(roundClock(round, 8000, 64).seconds).toBeCloseTo(40 - 1000 / 64);   // frozen after defuse
    const short = { freeze_end_tick: 0, end_tick: 2560, plant_tick: null, defuse_tick: null };
    expect(roundClock(short, 0, 64).seconds).toBe(115);   // starts at 1:55, never at the round length
    expect(roundClock(short, 3000, 64).seconds).toBe(75);
  });
  it("only the planter / defuser has a ring, and it ends with the action", async () => {
    const { bombProgress } = await import("./replay");
    const events = [
      { tick: 4800, type: "plant_start", label: "P1", has_kit: null },
      { tick: 5500, type: "defuse_start", label: "P7", has_kit: true },
    ];
    expect(bombProgress(events, round, "P1", 4900, 64)?.fraction).toBeCloseTo(0.5);
    expect(bombProgress(events, round, "P2", 4900, 64)).toBeNull();
    expect(bombProgress(events, round, "P1", 5100, 64)).toBeNull();          // planted: gone
    expect(bombProgress(events, round, "P7", 5750, 64)?.kind).toBe("defuse");
    expect(bombProgress(events, round, "P7", 6100, 64)).toBeNull();          // defused: gone
    expect(bombProgress(events, round, "P3", 5750, 64)).toBeNull();
  });
});

describe("replay hotkeys after a click (R221)", () => {
  const on = (selector: string) => ({ closest: (query: string) => (query.includes(selector) ? {} : null) });
  it("keeps the replay keys on a focused button, but not in a text field", async () => {
    const { replayHotkeyAllowed } = await import("./replay");
    expect(replayHotkeyAllowed(on("button"), "ArrowLeft")).toBe(true);
    expect(replayHotkeyAllowed(on("button"), "c")).toBe(true);
    expect(replayHotkeyAllowed(on("button"), " ")).toBe(false);
    expect(replayHotkeyAllowed(on("input"), "ArrowLeft")).toBe(false);
    expect(replayHotkeyAllowed(null, " ")).toBe(true);
  });
});
