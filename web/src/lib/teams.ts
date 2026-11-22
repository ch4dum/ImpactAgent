/**
 * Team names, one rule for every page (ก้อน 0).
 *
 * 1. the real team name from the demo, when it had one (a competitive / league demo can carry a
 *    clan name; a matchmaking demo only says CT / TERRORIST, which is a side, not a name);
 * 2. otherwise, when the viewer is in this match: "Your Team" / "Enemy Team";
 * 3. otherwise: "Team <highest-rated player of that team>".
 *
 * "Team A" / "Team B" are never shown: `a` / `b` are internal keys only.
 */
export type TeamKey = "a" | "b";

export type TeamInfo = {
  /** The team's players; the best one names the team when nothing better exists. */
  players?: {
    team: TeamKey;
    name: string;
    rating?: number | null;
    impact?: number | null;
    kills?: number | null;
  }[];
  /** Real names from the demo (`match.team_names`), null / missing when it had none. */
  teamNames?: Partial<Record<TeamKey, string | null>> | null;
  /** The viewer's side, when the viewer is a player in this match. */
  yourTeam?: TeamKey | null;
  /** A name already chosen for the team's best player (e.g. from the player list API). */
  bestPlayers?: Partial<Record<TeamKey, string | null>>;
};

/** A side label is not a team name: these come from the game's own team entity. */
const NOT_A_NAME = new Set(["", "ct", "terrorist", "t", "team a", "team b", "unassigned",
  "spectator", "none"]);

export function isRealTeamName(value: string | null | undefined): boolean {
  if (typeof value !== "string") return false;
  return !NOT_A_NAME.has(value.trim().toLowerCase());
}

function score(player: NonNullable<TeamInfo["players"]>[number]): number {
  if (typeof player.rating === "number") return player.rating;
  if (typeof player.impact === "number") return player.impact;
  return player.kills ?? 0;
}

/** The highest-rated player of a team: HLTV rating, then impact, then kills. */
export function bestPlayerOf(info: TeamInfo, team: TeamKey): string | null {
  const given = info.bestPlayers?.[team];
  if (typeof given === "string" && given.trim()) return given.trim();
  const rows = (info.players ?? []).filter((player) => player.team === team && player.name?.trim());
  if (!rows.length) return null;
  const best = rows.reduce((left, right) => (score(right) > score(left) ? right : left));
  return best.name.trim();
}

export function teamLabel(team: TeamKey, info: TeamInfo): string {
  const real = info.teamNames?.[team];
  if (isRealTeamName(real)) return (real as string).trim();
  if (info.yourTeam === "a" || info.yourTeam === "b") {
    return info.yourTeam === team ? "Your Team" : "Enemy Team";
  }
  const best = bestPlayerOf(info, team);
  return best ? `Team ${best}` : "Team";
}

export function teamLabels(info: TeamInfo): Record<TeamKey, string> {
  return { a: teamLabel("a", info), b: teamLabel("b", info) };
}

export function otherTeam(team: TeamKey): TeamKey {
  return team === "a" ? "b" : "a";
}
