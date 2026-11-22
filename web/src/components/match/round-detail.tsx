"use client";

import { WpChart } from "@/components/match/wp-chart";
import { useTeamLabel } from "@/components/team-names";
import { buyLabel, reasonLabel, secondInRound, siteLabel } from "@/lib/format";
import type { Kill, Player, Round, WpResponse } from "@/lib/types";

type Props = {
  round: Round | null;
  wp: WpResponse | null;
  kills: Kill[];
  players: Player[];
  yourTeam: "a" | "b";
  onAsk: (question: string) => void;
  onReplay?: (round: number) => void;
};

/**
 * One round, explained: your team's win-probability curve with the events on it, both buys in
 * words, and the site. No raw ids, no second chart.
 */
export function RoundDetail({ round, wp, kills, players, yourTeam, onAsk, onReplay }: Props) {
  const label = useTeamLabel();
  if (!round) {
    return (
      <p className="border-t border-line py-8 text-body-lg text-muted">
        Pick a round in the band above.
      </p>
    );
  }
  const names = new Map(
    players
      .filter((player) => player.steam_id)
      .map((player) => [String(player.steam_id), player.name]),
  );
  const tickrate = wp?.tickrate ?? null;
  const plantSecond = secondInRound(round.plant_tick, round.freeze_end_tick, tickrate);
  const defuseSecond = secondInRound(round.defuse_tick, round.freeze_end_tick, tickrate);
  const yourResult =
    round.winner_team === null ? null : round.winner_team === yourTeam ? "won" : "lost";

  const buyFor = (team: "a" | "b") => {
    const ct = (team === "a" && round.side_a === "CT") || (team === "b" && round.side_a === "T");
    return {
      buy: ct ? round.ct_buy_type : round.t_buy_type,
      equip: ct ? round.ct_equip_value : round.t_equip_value,
    };
  };

  return (
    <div>
      <div className="flex flex-wrap items-baseline justify-between gap-x-stack gap-y-1">
        <h2 className="display text-display-sm text-ink">Round {round.round_no}</h2>
        <p className="text-body text-muted">
          {round.winner_team ? `${label(round.winner_team)} won` : "Result unknown"}
          {yourResult ? (
            <>
              {" · "}
              <span className={yourResult === "won" ? "text-good" : "text-bad"}>
                your team {yourResult}
              </span>
            </>
          ) : null}
          {" · "}
          {reasonLabel(round.win_reason)}
          {round.plant_site ? (
            <>
              {" · "}
              {siteLabel(round.plant_site)}
            </>
          ) : null}
        </p>
      </div>

      <div className="mt-3">
        <WpChart
          points={wp?.points ?? []}
          round={round}
          yourTeam={yourTeam}
          kills={kills}
          names={names}
          tickrate={tickrate}
        />
      </div>

      <dl className="mt-2 grid grid-cols-2 gap-x-stack-lg gap-y-2 border-t border-line pt-3 sm:grid-cols-4">
        {(["a", "b"] as const).map((team) => {
          const { buy, equip } = buyFor(team);
          return (
            <div key={team}>
              <dt className="text-caption text-dim">{label(team)} buy</dt>
              <dd className="mt-0.5 text-body text-ink">
                {buyLabel(buy)}
                {equip ? <span className="num text-muted"> · ${equip.toLocaleString("en-US")}</span> : null}
              </dd>
            </div>
          );
        })}
        <div>
          <dt className="text-caption text-dim">Plant</dt>
          <dd className="mt-0.5 text-body text-ink">
            {round.plant_tick
              ? `${round.plant_site ? siteLabel(round.plant_site) : "Planted"}${
                  plantSecond !== null ? ` · second ${plantSecond}` : ""}`
              : "No plant"}
          </dd>
        </div>
        <div>
          <dt className="text-caption text-dim">Defuse</dt>
          <dd className="mt-0.5 text-body text-ink">
            {round.defuse_tick ? (defuseSecond !== null ? `second ${defuseSecond}` : "defused") : "No defuse"}
          </dd>
        </div>
      </dl>

      <div className="mt-4 flex flex-wrap gap-2">
        {onReplay ? (
          <button
            type="button"
            onClick={() => onReplay(round.round_no)}
            className="btn-primary !px-3 !py-1.5 text-body"
          >
            Watch in 2D replay
          </button>
        ) : null}
        <button
          type="button"
          onClick={() => onAsk(`What happened in round ${round.round_no}?`)}
          className="btn-line !px-3 !py-1.5 text-body"
        >
          Ask the coach about round {round.round_no}
        </button>
      </div>
    </div>
  );
}
