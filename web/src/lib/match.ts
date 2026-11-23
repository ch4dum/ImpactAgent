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

/**
 * One team's value for a scoreboard column (review R207): Σnum / Σden when every player's cell
 * carries its numerator and denominator (ratios: ADR, K/D, KAST …, data-model §1), otherwise the
 * mean of the players that have a value. A missing value is left out, never counted as 0; a team
 * with no value at all is null (sorted last).
 */
export function teamAggregate(rows: PlayerRow[], team: "a" | "b", id: string,
                              value: (row: PlayerRow) => number | null): number | null {
  const mine = rows.filter((row) => row.player.team === team);
  const cells = mine.map((row) => row.player.metrics?.all?.[id]);
  const ratio = cells.length > 0 && cells.every((cell) => Array.isArray(cell)
    && typeof cell[1] === "number" && typeof cell[2] === "number");
  if (ratio) {
    let num = 0;
    let den = 0;
    for (const cell of cells) {
      num += Number(cell?.[1]);
      den += Number(cell?.[2]);
    }
    return den > 0 ? num / den : null;
  }
  const values = mine.map(value).filter((item): item is number => item !== null);
  return values.length ? values.reduce((sum, item) => sum + item, 0) / values.length : null;
}

/** Team order for "Sort by team": the header's own direction (dir -1 = ↓ = largest first). */
export function teamOrder(a: number | null, b: number | null, dir: 1 | -1): ("a" | "b")[] {
  if (a === null && b === null) return ["a", "b"];
  if (a === null) return ["b", "a"];
  if (b === null) return ["a", "b"];
  return (a - b) * dir <= 0 ? ["a", "b"] : ["b", "a"];
}
