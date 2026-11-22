/**
 * Canvas / SVG colours come from the CSS design tokens (globals.css `@theme`) so a hue is
 * changed in exactly one place. The fallbacks only matter before the stylesheet is applied
 * (tests, first paint); the live value always wins.
 */
const FALLBACK = {
  "--color-paper": "#0b0b0c",
  "--color-paper-deep": "#08080a",
  "--color-ink": "#f3efe6",
  "--color-muted": "#b3aea4",
  "--color-dim": "#928d83",
  "--color-line-strong": "rgba(243, 239, 230, 0.24)",
  "--color-signal": "#ff5a1f",
  "--color-ct": "#6f9cff",
  "--color-terror": "#ff9a4d",
  "--color-good": "#8fd6a0",
  "--color-bad": "#ff7a7a",
  "--color-warn": "#ffd166",
} as const;

export type TokenName = keyof typeof FALLBACK;

const cache = new Map<string, string>();

/** The current value of a design token, e.g. `token("--color-ct")`. */
export function token(name: TokenName): string {
  if (typeof document === "undefined") return FALLBACK[name];
  const hit = cache.get(name);
  if (hit) return hit;
  const live = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const value = live || FALLBACK[name];
  cache.set(name, value);
  return value;
}

/** The same colour at a given opacity, for canvas fills that need a wash rather than a line. */
export function alpha(name: TokenName, opacity: number): string {
  const value = token(name);
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(value);
  if (hex) {
    const raw = hex[1];
    const full = raw.length === 3 ? raw.split("").map((part) => part + part).join("") : raw;
    const r = Number.parseInt(full.slice(0, 2), 16);
    const g = Number.parseInt(full.slice(2, 4), 16);
    const b = Number.parseInt(full.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${opacity})`;
  }
  const rgb = /^rgba?\(([^)]+)\)$/i.exec(value);
  if (rgb) {
    const [r, g, b] = rgb[1].split(",").map((part) => Number.parseFloat(part));
    return `rgba(${r}, ${g}, ${b}, ${opacity})`;
  }
  return value;
}
