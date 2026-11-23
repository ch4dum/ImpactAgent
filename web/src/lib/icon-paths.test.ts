import { describe, expect, it } from "vitest";

import { iconBox, iconPaths, loadIconPaths } from "./icon-paths";
import { iconStem } from "./weapon-icons";

/**
 * §8.7 / §8.8: every icon the replay draws is a real SVG path, and the drawn width always follows
 * the icon's own aspect ratio (never a square buffer - that is what squashed the grenade in flight).
 */
const icons = JSON.parse(
  require("node:fs").readFileSync(
    new URL("../../public/killicons/paths.json", import.meta.url), "utf-8",
  ),
) as { icons: Record<string, { viewBox: string; vbW: number; vbH: number; body: string }> };

describe("inline icon paths", () => {
  it("keeps the file's viewBox and an inline path for every icon", async () => {
    const loaded = Object.keys(icons.icons);
    expect(loaded.length).toBeGreaterThan(50);
    for (const [stem, icon] of Object.entries(icons.icons)) {
      expect(icon.viewBox.split(" ").length, stem).toBe(4);
      expect(icon.body, stem).toContain("<path");
      expect(icon.vbW, stem).toBeGreaterThan(0);
      expect(icon.vbH, stem).toBeGreaterThan(0);
    }
  });

  it("renders each icon at the aspect ratio of its own viewBox", async () => {
    await loadIconPaths();
    for (const stem of Object.keys(iconPaths())) {
      const box = iconBox(stem, 12);
      expect(box, stem).not.toBeNull();
      const [x, y, w, h] = box!.viewBox.split(" ").map(Number);
      expect(Math.abs(box!.width / box!.height - w / h), stem).toBeLessThan(0.001);
      expect(box!.height).toBe(12);
      expect(box!.width).toBeCloseTo((12 * w) / h, 3);
    }
  });

  it("has an icon for every weapon and grenade the replay can draw", () => {
    const needed = new Set<string>();
    for (const name of ["ak47", "m4a1", "awp", "deagle", "glock", "usp_silencer", "mp9",
      "flashbang", "hegrenade", "smokegrenade", "molotov", "incgrenade", "decoy", "c4"]) {
      const stem = iconStem(name);
      expect(stem, name).not.toBeNull();
      needed.add(stem!);
    }
    for (const kind of ["smokegrenade", "flashbang", "hegrenade", "molotov", "incgrenade", "decoy"]) {
      needed.add(kind);
    }
    for (const stem of needed) expect(icons.icons[stem], stem).toBeDefined();
  });
});
