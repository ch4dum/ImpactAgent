import type { Player } from "./types";

const numberFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

/** A fraction (0.72) as a percentage string; `null` stays an em dash, never a fake 0. */
export function pctLabel(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return `${(value * 100).toFixed(digits)}%`;
}

export function numLabel(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return value.toFixed(digits);
}

export function kdRatio(kills: number, deaths: number): number {
  return deaths > 0 ? kills / deaths : kills;
}

/** Tick -> "m:ss" on the match clock. */
export function matchClock(tick: number, tickrate: number | null | undefined): string {
  if (!tickrate) return String(tick);
  const seconds = Math.max(0, Math.round(tick / tickrate));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

export function teamLabel(team: "a" | "b"): string {
  return team === "a" ? "Team A" : "Team B";
}

export function difficultyLabel(value: number | null | undefined): string {
  if (value === null || value === undefined) return "–";
  return numberFormat.format(value);
}

/**
 * A player row keyed by something stable: a redacted player has `steam_id = null`, so the key
 * falls back to its position in the (unsorted) API list — unique, and unaffected by sorting.
 */
export type PlayerRow = { key: string; player: Player };

export function playerRows(players: Player[]): PlayerRow[] {
  return players.map((player, index) => ({
    key: player.steam_id ?? `anon:${index}`,
    player,
  }));
}

/** The selected row, or the signed-in user's own row, or the first player. */
export function pickRow(
  rows: PlayerRow[],
  selectedKey: string | null,
  youSteam: string | null,
): PlayerRow | null {
  if (selectedKey !== null) {
    const hit = rows.find((row) => row.key === selectedKey);
    if (hit) return hit;
  }
  if (youSteam) {
    const mine = rows.find((row) => row.player.steam_id === youSteam);
    if (mine) return mine;
  }
  return rows[0] ?? null;
}
