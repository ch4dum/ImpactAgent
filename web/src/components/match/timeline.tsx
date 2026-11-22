"use client";

import { useTeamLabel } from "@/components/team-names";
import { clock, secondsAt } from "@/lib/replay";
import type { Kill, Player, Round } from "@/lib/types";
import { deathNotices, weaponIcon, weaponName } from "@/lib/weapon-icons";

type Props = {
  rounds: Round[];
  kills: Kill[];
  players: Player[];
  tickrate: number;
  onReplay: (roundNo: number, seconds?: number) => void;
};

function sideColor(side: "CT" | "T" | null): string {
  return side === "CT" ? "var(--color-ct)" : side === "T" ? "var(--color-terror)" : "var(--color-dim)";
}

/**
 * Timeline (sitemap Match Details → Timeline): the rounds left to right, coloured by the side that
 * won each one, halves separated; under every round the kills in time order with their weapon icon
 * and the headshot / wallbang / through-smoke badges, then the plant / defuse. Clicking a round
 * opens the 2D replay there.
 */
export function Timeline({ rounds, kills, players, tickrate, onReplay }: Props) {
  const label = useTeamLabel();
  const bySteam = new Map(
    players.filter((player) => player.steam_id).map((player) => [player.steam_id, player]),
  );
  const nameOf = (value: string | null | undefined) => {
    if (!value) return "?";
    const player = bySteam.get(value);
    return player ? player.name : "?";
  };
  // the half-time divider: the first round whose ct_team differs from the first round's
  const firstCt = rounds[0]?.ct_team ?? null;
  const divider = rounds.findIndex((round) => round.ct_team !== firstCt && firstCt !== null);

  return (
    <div>
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line pb-3">
        <h3 className="text-title text-ink">Timeline</h3>
        <p className="text-caption text-dim">
          round by round · colour = winning side · click a round for the 2D replay
        </p>
      </div>
      <div className="mt-3 flex gap-2 overflow-x-auto pb-2" aria-label="Rounds and their kills">
        {rounds.map((round, index) => {
          const roundKills = kills
            .filter((kill) => Number(kill.round_no) === round.round_no && !kill.post_match)
            .sort((a, b) => a.tick - b.tick);
          const color = sideColor(round.winner_side);
          return (
            <div key={round.round_no} className="w-[196px] shrink-0">
              {index === divider ? <div className="mb-1 h-px w-full bg-line-strong" /> : null}
              <button type="button" onClick={() => onReplay(round.round_no)}
                className="flex w-full items-baseline justify-between gap-2 border-l-2 px-2 py-1 text-left transition-colors hover:bg-white/[0.04]"
                style={{ borderColor: color }}
                title={`Round ${round.round_no}: ${round.winner_side ?? "?"} won · open the replay`}>
                <span className="num text-caption text-ink">{round.round_no}</span>
                <span className="text-micro" style={{ color }}>
                  {round.winner_side ?? "–"}
                  {round.plant_site ? ` · ${round.plant_site}` : ""}
                </span>
              </button>
              <ul className="mt-1 space-y-1 px-2">
                {roundKills.length === 0 ? (
                  <li className="text-micro text-dim">no kills</li>
                ) : roundKills.map((kill) => {
                  const icon = weaponIcon(kill.weapon);
                  const notices = deathNotices(kill);
                  return (
                    <li key={`${kill.round_no}-${kill.tick}-${kill.victim_id}`}
                      className="flex items-center gap-1.5 text-micro leading-tight">
                      <span className="num w-7 shrink-0 text-dim">
                        {clock(secondsAt(round, kill.tick, tickrate))}
                      </span>
                      {icon ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={icon} alt={weaponName(kill.weapon)} className="h-3.5 w-6 shrink-0 object-contain" />
                      ) : (
                        <span className="w-6 shrink-0 text-dim">{kill.weapon ?? "?"}</span>
                      )}
                      <span className="min-w-0 flex-1 truncate">
                        <span className="text-ink">{nameOf(kill.attacker_id)}</span>
                        <span className="text-dim"> → </span>
                        <span className={kill.team_kill ? "text-bad" : "text-muted"}>
                          {nameOf(kill.victim_id)}
                        </span>
                      </span>
                      {notices.map((notice) => (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img key={notice} src={`/killicons/deathnotice/${notice}.svg`} alt={notice}
                          title={notice.replace(/_/g, " ")} className="h-3 w-3 shrink-0 opacity-80" />
                      ))}
                    </li>
                  );
                })}
                {round.plant_tick ? (
                  <li className="num text-micro text-warn">
                    plant {clock(secondsAt(round, round.plant_tick, tickrate))}
                  </li>
                ) : null}
                {round.defuse_tick ? (
                  <li className="num text-micro text-good">
                    defuse {clock(secondsAt(round, round.defuse_tick, tickrate))}
                  </li>
                ) : null}
              </ul>
            </div>
          );
        })}
      </div>
      <p className="mt-1 text-caption text-dim">
        Sides: <span style={{ color: "var(--color-ct)" }}>CT</span> and{" "}
        <span style={{ color: "var(--color-terror)" }}>T</span> · the armed side of this match is{" "}
        {label(rounds[0]?.ct_team ?? "a")} on CT at the start.
      </p>
    </div>
  );
}
