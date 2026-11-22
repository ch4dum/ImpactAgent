"use client";

import { createContext, useContext, type ReactNode } from "react";

import type { TeamKey } from "@/lib/teams";

/** Labels resolved once per page (lib/teams.ts) and read by every component below it. */
const TeamNamesContext = createContext<Record<TeamKey, string>>({ a: "Team", b: "Team" });

export function TeamNamesProvider({ labels, children }: {
  labels: Record<TeamKey, string>;
  children: ReactNode;
}) {
  return <TeamNamesContext.Provider value={labels}>{children}</TeamNamesContext.Provider>;
}

/** `const label = useTeamLabel(); label("a")` -> "Your Team" / "Falcons" / "Team Chainnizy". */
export function useTeamLabel(): (team: TeamKey | string | null | undefined) => string {
  const labels = useContext(TeamNamesContext);
  return (team) => (team === "a" || team === "b" ? labels[team] : "–");
}
