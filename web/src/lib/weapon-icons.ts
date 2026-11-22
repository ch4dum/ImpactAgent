import aliases from "../../public/killicons/aliases.json";

/**
 * Weapon icon lookup for the kill feed / timeline / replay HUD.
 *
 * The kill tables carry the game's internal weapon names (= the SVG file stem: `m4a1_silencer`,
 * `knife_flip`, …), the replay frames carry lowercased *display* names (`flip knife`). Both resolve
 * through `aliases.json` (`display_to_icon`) so one function serves the Events tables and the
 * replay HUD — the old `weaponLabel()` only matched a hand-written list and missed most weapons.
 *
 * Icons are our own copy of the CS2 kill icons under `public/killicons/` (never fetched at
 * runtime). An unknown weapon returns null and the caller shows the text name instead.
 */
const DISPLAY = aliases.display_to_icon as Record<string, string>;

// internal names the kills table uses that are not their own file stem
const INTERNAL: Record<string, string> = {
  m4a1_silencer_off: "m4a1_silencer",
  usp_silencer_off: "usp_silencer",
  planted_c4: "planted_c4",
  world: "world",
};

export function iconStem(weapon: string | null | undefined): string | null {
  if (!weapon) return null;
  const key = weapon.trim().toLowerCase();
  if (!key) return null;
  if (DISPLAY[key]) return DISPLAY[key];
  if (INTERNAL[key]) return INTERNAL[key];
  // already a stem (kills use these): keep it, the file exists for every weapon in the set
  return key.replace(/\s+/g, "_");
}

/** URL of the weapon's SVG, or null when the weapon has no icon in our set. */
export function weaponIcon(weapon: string | null | undefined): string | null {
  const stem = iconStem(weapon);
  return stem ? `/killicons/${stem}.svg` : null;
}

/** A short, human readable weapon name (the icon carries the identity, this is the fallback). */
export function weaponName(weapon: string | null | undefined): string {
  if (!weapon) return "";
  const name = weapon.trim().toLowerCase();
  const pretty: Record<string, string> = {
    ak47: "AK-47", m4a1: "M4A4", m4a1_silencer: "M4A1-S", awp: "AWP", ssg08: "SSG 08",
    glock: "Glock-18", usp_silencer: "USP-S", hkp2000: "P2000", deagle: "Desert Eagle",
    p250: "P250", tec9: "Tec-9", fiveseven: "Five-SeveN", cz75a: "CZ75-Auto", elite: "Dual Berettas",
    revolver: "R8 Revolver", mp9: "MP9", mac10: "MAC-10", mp7: "MP7", mp5sd: "MP5-SD",
    ump45: "UMP-45", p90: "P90", bizon: "PP-Bizon", galilar: "Galil AR", famas: "FAMAS",
    aug: "AUG", sg556: "SG 553", g3sg1: "G3SG1", scar20: "SCAR-20", nova: "Nova",
    xm1014: "XM1014", sawedoff: "Sawed-Off", mag7: "MAG-7", m249: "M249", negev: "Negev",
    taser: "Zeus x27", hegrenade: "HE Grenade", flashbang: "Flashbang",
    smokegrenade: "Smoke", molotov: "Molotov", incgrenade: "Incendiary", decoy: "Decoy",
    inferno: "Fire", world: "World", planted_c4: "C4",
  };
  if (pretty[name]) return pretty[name];
  const title = (text: string) => text.replace(/\b\w/g, (c) => c.toUpperCase());
  if (DISPLAY[name]) return title(name);
  const display = Object.entries(DISPLAY).find(([, stem]) => stem === name)?.[0];
  if (display) return title(display);
  return weapon.replace(/_/g, " ");
}

export type DeathNotice = "headshot" | "wallbang" | "through_smoke" | "noscope"
  | "attacker_blind" | "domination" | "revenge";

/** The small badges next to a kill (`public/killicons/deathnotice/`). */
export function deathNotices(kill: {
  headshot?: boolean; wallbang?: boolean; through_smoke?: boolean; noscope?: boolean;
  attacker_blind?: boolean;
}): DeathNotice[] {
  const out: DeathNotice[] = [];
  if (kill.headshot) out.push("headshot");
  if (kill.wallbang) out.push("wallbang");
  if (kill.through_smoke) out.push("through_smoke");
  if (kill.noscope) out.push("noscope");
  if (kill.attacker_blind) out.push("attacker_blind");
  return out;
}
