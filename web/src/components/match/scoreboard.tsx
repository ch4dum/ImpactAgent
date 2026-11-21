"use client";

import { numLabel, pctLabel, type PlayerRow } from "@/lib/match";
import { teamName } from "@/lib/format";
import type { Round } from "@/lib/types";

type Props = {
  rows: PlayerRow[];
  rounds: Round[];
  activeKey: string | null;
  youSteam: string | null;
  onSelect: (key: string) => void;
};

function ratingOf(row: PlayerRow): number | null {
  const values = row.player.metrics.all?.hltv_rating;
  const value = values?.[0];
  return typeof value === "number" ? value : null;
}

function startingSide(rounds: Round[], team: "a" | "b"): "CT" | "T" | null {
  const first = rounds[0];
  if (!first?.ct_team) return null;
  return first.ct_team === team ? "CT" : "T";
}

/**
 * The scoreboard: comparison only. Rows are separated by the team rules, not by a coloured line
 * between every player, and the user's row is the one row with a solid marker.
 */
export function Scoreboard({ rows, rounds, activeKey, youSteam, onSelect }: Props) {
  const teams: ("a" | "b")[] = ["a", "b"];
  const headers = ["Player", "K", "D", "A", "ADR", "KAST", "HS", "Rating", "Impact"];

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[600px] table-fixed border-collapse text-left">
        <colgroup>
          <col style={{ width: "30%" }} />
          <col style={{ width: "7.5%" }} />
          <col style={{ width: "7.5%" }} />
          <col style={{ width: "7.5%" }} />
          <col style={{ width: "10%" }} />
          <col style={{ width: "10%" }} />
          <col style={{ width: "9%" }} />
          <col style={{ width: "9.5%" }} />
          <col style={{ width: "9%" }} />
        </colgroup>
        <thead>
          <tr className="text-[11px] text-dim">
            {headers.map((header, index) => (
              <th
                key={header}
                scope="col"
                className={`pb-2 font-normal ${index === 0 ? "pr-3 text-left" : "px-1.5 text-right"} ${
                  index === headers.length - 1 ? "pr-0" : ""
                }`}
              >
                {header}
              </th>
            ))}
          </tr>
        </thead>
        {teams.map((team) => {
          const side = startingSide(rounds, team);
          const teamRows = rows.filter((row) => row.player.team === team);
          return (
            <tbody key={team}>
              <tr>
                <th colSpan={headers.length} className="border-t border-line-strong py-2 text-left">
                  <span className="flex items-baseline gap-2">
                    <span className="text-[13px] font-semibold text-ink">{teamName(team)}</span>
                    {side ? (
                      <span className="text-[11px] text-dim">
                        started {side}
                      </span>
                    ) : null}
                  </span>
                </th>
              </tr>
              {teamRows.map((row) => {
                const isYou = row.player.steam_id !== null && row.player.steam_id === youSteam;
                const active = row.key === activeKey;
                const rating = ratingOf(row);
                return (
                  <tr
                    key={row.key}
                    onClick={() => onSelect(row.key)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        onSelect(row.key);
                      }
                    }}
                    tabIndex={0}
                    aria-current={active ? "true" : undefined}
                    className={`cursor-pointer text-[13px] transition-colors ${
                      active ? "bg-white/[0.055]" : "hover:bg-white/[0.03]"
                    }`}
                  >
                    <td className="relative py-2 pr-3">
                      {isYou ? (
                        <span className="absolute inset-y-0 left-0 w-[2px] bg-signal" aria-hidden />
                      ) : null}
                      <span className={`block truncate pl-2 ${isYou ? "text-ink" : "text-muted"}`}>
                        {row.player.name}
                        {isYou ? (
                          <span className="ml-2 text-[11px] text-signal">you</span>
                        ) : null}
                      </span>
                    </td>
                    <td className="px-1.5 py-2 text-right num text-ink">{row.player.kills}</td>
                    <td className="px-1.5 py-2 text-right num text-muted">{row.player.deaths}</td>
                    <td className="px-1.5 py-2 text-right num text-muted">{row.player.assists}</td>
                    <td className="px-1.5 py-2 text-right num text-ink">{numLabel(row.player.adr, 0)}</td>
                    <td className="px-1.5 py-2 text-right num text-muted">{pctLabel(row.player.kast_pct, 0)}</td>
                    <td className="px-1.5 py-2 text-right num text-muted">{pctLabel(row.player.hs_pct, 0)}</td>
                    <td className="px-1.5 py-2 text-right num text-ink">
                      {rating === null ? "–" : rating.toFixed(2)}
                    </td>
                    <td className="py-2 pl-1.5 pr-0 text-right num text-ink">
                      {row.player.impact === null ? "–" : row.player.impact.toFixed(1)}
                    </td>
                  </tr>
                );
              })}
              <tr aria-hidden>
                <td colSpan={headers.length} className="h-3" />
              </tr>
            </tbody>
          );
        })}
      </table>
    </div>
  );
}
