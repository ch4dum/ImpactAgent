import { describe, expect, it } from "vitest";

import { deathNotices, iconStem, weaponIcon, weaponName } from "./weapon-icons";

describe("weapon icons", () => {
  it("resolves the internal names of the kill table", () => {
    expect(iconStem("m4a1_silencer")).toBe("m4a1_silencer");
    expect(iconStem("knife_flip")).toBe("knife_flip");
    expect(weaponIcon("m4a1_silencer")).toBe("/killicons/m4a1_silencer.svg");
    // both silenced variants share one icon
    expect(iconStem("m4a1_silencer_off")).toBe("m4a1_silencer");
  });

  it("resolves the display names of the replay frames through aliases.json", () => {
    expect(iconStem("flip knife")).toBe("knife_flip");
    expect(iconStem("AK-47")).toBe("ak47");
    expect(iconStem("Desert Eagle")).toBe("deagle");
    expect(iconStem("Zeus x27")).toBe("taser");
    expect(iconStem("High Explosive Grenade")).toBe("hegrenade");
    expect(weaponIcon("M4A1-S")).toBe("/killicons/m4a1_silencer.svg");
  });

  it("returns null for nothing, and a readable fallback name", () => {
    expect(weaponIcon(null)).toBeNull();
    expect(iconStem("")).toBeNull();
    expect(weaponName("m4a1_silencer")).toBe("M4A1-S");
    expect(weaponName("flip knife")).toBe("Flip Knife");
    expect(weaponName("new_gun")).toBe("new gun");
    expect(weaponName("")).toBe("");
  });

  it("lists the death-notice badges of a kill", () => {
    expect(deathNotices({ headshot: true, wallbang: true })).toEqual(["headshot", "wallbang"]);
    expect(deathNotices({ headshot: true, through_smoke: true, noscope: true,
      attacker_blind: true })).toEqual(["headshot", "through_smoke", "noscope", "attacker_blind"]);
    expect(deathNotices({})).toEqual([]);
  });
});
