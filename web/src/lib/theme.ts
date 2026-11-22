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
  "--color-signal": "#8b5cf6",
  "--color-signal-strong": "#7c3aed",
  "--color-signal-hover": "#6d28d9",
  "--color-signal-active": "#5b21b6",
  "--color-signal-soft": "rgba(139, 92, 246, 0.14)",
  "--color-on-signal": "#ffffff",
  "--color-focus": "#a78bfa",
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
  if (!live) return FALLBACK[name]; // stylesheet not applied yet: never cache the fallback
  cache.set(name, live);
  return live;
}

/** The same colour at an exact opacity: accepts #rgb / #rgba / #rrggbb / #rrggbbaa and rgba(). */
export function withOpacity(value: string, opacity: number): string {
  const alpha = Math.max(0, Math.min(1, opacity));
  const hex = /^#([0-9a-f]{3,8})$/i.exec(value.trim());
  if (hex) {
    const raw = hex[1];
    const full = raw.length <= 4
      ? raw.split("").map((part) => part + part).join("")
      : raw;
    if (full.length === 6 || full.length === 8) {
      const r = Number.parseInt(full.slice(0, 2), 16);
      const g = Number.parseInt(full.slice(2, 4), 16);
      const b = Number.parseInt(full.slice(4, 6), 16);
      return `rgba(${r}, ${g}, ${b}, ${alpha})`;
    }
    return value;
  }
  const rgb = /^rgba?\(([^)]+)\)$/i.exec(value.trim());
  if (rgb) {
    const [r, g, b] = rgb[1].split(",").map((part) => Number.parseFloat(part));
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  }
  return value;
}

/** The colour of a token at a given opacity, for canvas fills that need a wash. */
export function alpha(name: TokenName, opacity: number): string {
  return withOpacity(token(name), opacity);
}

// ------------------------------------------------------------------ contrast (WCAG AA)
function channel(value: number): number {
  const c = value / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

/** Relative luminance of a `#rrggbb` colour (WCAG 2.1). */
export function luminance(hex: string): number {
  const raw = hex.replace("#", "");
  const r = Number.parseInt(raw.slice(0, 2), 16);
  const g = Number.parseInt(raw.slice(2, 4), 16);
  const b = Number.parseInt(raw.slice(4, 6), 16);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** Contrast ratio between two `#rrggbb` colours (1–21), the check behind the AA claim. */
export function contrastRatio(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  const [hi, lo] = la >= lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

/** The token fallbacks, for tests and for code that needs a fixed palette (no DOM). */
export const PALETTE = FALLBACK;
