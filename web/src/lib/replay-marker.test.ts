import { describe, expect, it } from "vitest";

import {
  FIRE_RADIUS, RING_WIDTH, SHADOW_OFFSET, circlePath, fireScale, gripOffset, gripPlacement,
  grenadeStem, gunTrack, isGunStem, mapLabel, markerLayers, markerOutline,
} from "@/lib/replay-marker";
import { radarView, viewImageRect, viewWorld, type RadarEntry } from "@/lib/replay-map";

const numbers = (d: string) => (d.match(/-?\d+(\.\d+)?/g) ?? []).map(Number);

/** Centre of an SVG arc (rx = ry = r) from p1 to p2 with the given flags (SVG F.6.5). */
function arcCentre(x1: number, y1: number, x2: number, y2: number, r: number,
                   large: number, sweep: number) {
  const dx = (x1 - x2) / 2;
  const dy = (y1 - y2) / 2;
  const factor = Math.sqrt(Math.max(0, (r * r - dx * dx - dy * dy) / (dx * dx + dy * dy)))
    * (large === sweep ? -1 : 1);
  return { x: factor * dy + (x1 + x2) / 2, y: -factor * dx + (y1 + y2) / 2 };
}

function rotation(transform: string): number {
  const match = /rotate\((-?[\d.]+)\)/.exec(transform);
  return match ? Number(match[1]) : Number.NaN;
}

describe("marker layers (§8.10)", () => {
  it("the outline's circle is centred on the origin", () => {
    for (const radius of [8, 8.5, 12]) {
      const [mx, my, , , bx, by, r, , , large, sweep, ex, ey] = numbers(markerOutline(radius));
      expect(Math.hypot(mx, my)).toBeCloseTo(radius, 1);
      expect(Math.hypot(bx, by)).toBeCloseTo(radius, 1);
      const centre = arcCentre(bx, by, ex, ey, r, large, sweep);
      expect(Math.abs(centre.x)).toBeLessThan(0.05);
      expect(Math.abs(centre.y)).toBeLessThan(0.05);
    }
  });

  it("all three layers rotate by the same yaw, every 45°", () => {
    for (let yaw = -180; yaw < 180; yaw += 45) {
      const layers = markerLayers(yaw, 8);
      const angles = [layers.shadow, layers.ring, layers.fill].map((layer) => rotation(layer.transform));
      expect(angles[0]).toBe(-yaw === 0 ? 0 : -yaw);
      expect(angles[1]).toBe(angles[0]);
      expect(angles[2]).toBe(angles[0]);
      // the shadow is the ring's shape, offset by a fixed amount AFTER the rotation
      expect(layers.shadow.d).toBe(layers.ring.d);
      expect(layers.shadow.transform.startsWith(
        `translate(${SHADOW_OFFSET.x} ${SHADOW_OFFSET.y}) rotate(`)).toBe(true);
      expect(layers.ring.transform).not.toContain("translate");
      expect(layers.fill.transform).not.toContain("translate");
      expect(layers.fill.transform).not.toContain("scale");
    }
  });

  it("the fill is a circle concentric with the ring, inside it", () => {
    const layers = markerLayers(30, 8);
    expect(layers.fill.d).toBe(circlePath(8 - RING_WIDTH));
    const [mx, my, r, , , , , ex, ey] = numbers(layers.fill.d);
    expect(arcCentre(mx, my, ex, ey, r, 1, 1)).toEqual({ x: 0, y: 0 });
    expect(r).toBe(8 - RING_WIDTH);
  });
});

describe("grenade in hand (§8.8)", () => {
  it("recognises the replay frames' display names and the internal names", () => {
    expect(grenadeStem("smoke grenade")).toBe("smokegrenade");
    expect(grenadeStem("high explosive grenade")).toBe("hegrenade");
    expect(grenadeStem("incendiary grenade")).toBe("incgrenade");
    expect(grenadeStem("decoy grenade")).toBe("decoy");
    expect(grenadeStem("flashbang")).toBe("flashbang");
    expect(grenadeStem("molotov")).toBe("molotov");
    expect(grenadeStem("hegrenade")).toBe("hegrenade");
    expect(grenadeStem("ak-47")).toBeNull();
    expect(grenadeStem("c4 explosive")).toBeNull();
  });

  it("the icon above the name is a gun: never a grenade, knife or the bomb", () => {
    expect(isGunStem("ak47")).toBe(true);
    expect(isGunStem("glock")).toBe(true);
    for (const stem of ["smokegrenade", "hegrenade", "incgrenade", "decoy", "flashbang", "molotov",
      "c4", "knife", "knife_flip", "bayonet", null]) {
      expect(isGunStem(stem)).toBe(false);
    }
    expect(gunTrack(["knife", "smokegrenade", "ak47", "hegrenade", "c4", "knife"]))
      .toEqual(["ak47", "ak47", "ak47", "ak47", "ak47", "ak47"]);
    expect(gunTrack(["glock", "flashbang", "m4a1", "molotov"]))
      .toEqual(["glock", "glock", "m4a1", "m4a1"]);
    expect(gunTrack(["knife", "decoy"])).toEqual([null, null]);
  });

  it("sits in the right hand in front of the dot and turns with the yaw", () => {
    const east = gripOffset(0, 8);           // facing +x: right hand is screen-down
    expect(east.x).toBeGreaterThan(0);
    expect(east.y).toBeGreaterThan(0);
    const north = gripOffset(90, 8);         // facing screen-up: right hand is screen-right
    expect(north.x).toBeCloseTo(7.6, 5);
    expect(north.y).toBeCloseTo(-7.6, 5);
    expect(gripPlacement(90, 8)).toBe("rotate(-90) translate(7.6 7.6) rotate(90)");
    for (let yaw = 0; yaw < 360; yaw += 45) {
      expect(Math.hypot(gripOffset(yaw, 8).x, gripOffset(yaw, 8).y)).toBeCloseTo(8 * 0.95 * Math.SQRT2, 5);
    }
  });
});

describe("map labels (§8.10)", () => {
  it("show the display name like the team panel, not the P# label", () => {
    expect(mapLabel({ label: "P3", name: "ch4dum" }, "P3")).toBe("ch4dum");
    expect(mapLabel({ label: "P7", name: "Player 7" }, "P7")).toBe("Player 7");
    expect(mapLabel({ label: "P1", name: "" }, "P1")).toBe("P1");
    expect(mapLabel(undefined, "P2")).toBe("P2");
    expect(mapLabel({ label: "P4", name: "averyveryverylongname" }, "P4")).toBe("averyveryvery…");
    expect(mapLabel({ label: "P5", name: "ไทยชื่อยาวมากมากมากมาก" }, "P5")).toHaveLength(14);
  });
});

describe("molotov disc (§8.10)", () => {
  it("grows in, holds, then shrinks; radius constant", () => {
    expect(FIRE_RADIUS).toBe(200);
    expect(fireScale(0, 0, 640, 64)).toBe(0.25);
    expect(fireScale(64 * 0.3, 0, 640, 64)).toBeCloseTo(0.5, 5);
    expect(fireScale(320, 0, 640, 64)).toBe(1);
    expect(fireScale(640 - 64 * 0.4, 0, 640, 64)).toBeCloseTo(0.5, 5);
    expect(fireScale(640, 0, 640, 64)).toBe(0.25);
  });
});

describe("radar image placement (§8.10)", () => {
  const ancient: RadarEntry = {
    image: "radar/de_ancient.png", width: 1024, height: 1024, pos_x: -2953, pos_y: 2164, scale: 5,
    lower_image: null, lower_z: null, bounds: [127, 77, 746, 859],
  };

  it("the full image is shifted by the crop so the crop lands on the view", () => {
    const view = radarView(ancient, false, 900, 900);
    const rect = viewImageRect(view);
    // image pixel (px, py) is drawn at rect.x + px * scale - it must equal viewWorld's mapping
    const world = { x: -1000, y: 500 };
    const px = (world.x - ancient.pos_x) / ancient.scale;
    const py = (ancient.pos_y - world.y) / ancient.scale;
    const screen = viewWorld(view, world.x, world.y);
    expect(rect.x + px * view.scale).toBeCloseTo(screen.x, 6);
    expect(rect.y + py * view.scale).toBeCloseTo(screen.y, 6);
    expect(rect.width).toBeCloseTo(1024 * view.scale, 6);
    // the crop's top-left is the view's top-left
    expect(rect.x + 127 * view.scale).toBeCloseTo(view.x, 6);
    expect(rect.y + 77 * view.scale).toBeCloseTo(view.y, 6);
  });
});

describe("player pose between 8 Hz samples (R237)", () => {
  it("interpolates position and yaw the short way, never across death or teleport", async () => {
    const { playerPose } = await import("@/lib/replay-marker");
    const ticks = [0, 8, 16, 24];
    const player = { x: [0, 80, 2000, 2010], y: [0, 0, 0, 0], yaw: [170, -170, 0, 0],
      alive: [1, 1, 1, 0] };
    const mid = playerPose(player, ticks, 4);
    expect(mid.index).toBe(0);
    expect(mid.x).toBe(40);
    expect(Math.abs(((mid.yaw % 360) + 360) % 360 - 180)).toBeLessThan(1e-9);   // via 180°, not 0°
    expect(playerPose(player, ticks, 12).x).toBe(80);     // 1920-unit jump: teleport, no slide
    expect(playerPose(player, ticks, 20).x).toBe(2000);   // dies at 24: no slide into the death
    expect(playerPose(player, ticks, 99).index).toBe(3);
  });
});
