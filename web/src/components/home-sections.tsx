"use client";

import { useState } from "react";

import { RichText } from "@/components/coach/rich-text";
import { FindingsList } from "@/components/match/findings";
import { RoundBand, type BandRound } from "@/components/match/round-band";
import { RoundDetail } from "@/components/match/round-detail";
import {
  SAMPLE_COACH_ANSWER,
  SAMPLE_FINDINGS,
  SAMPLE_KILLS,
  SAMPLE_PLAYERS,
  SAMPLE_POINTS,
  SAMPLE_ROUNDS,
} from "@/lib/sample";
import type { WpResponse } from "@/lib/types";

const BAND: BandRound[] = SAMPLE_ROUNDS.map((round, index) => {
  const kills = [1, 0, 2, 1, 0, 1, 3, 1, 1, 0, 2, 1, 0, 2, 1, 1, 0, 2, 1, 1, 0, 1, 2, 1][index];
  const deaths = [1, 1, 0, 1, 1, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1, 0, 1, 0, 1, 1, 0, 1][index];
  return {
    round_no: round.round_no,
    won: round.winner_team === "a",
    side: round.side_a,
    site: round.plant_site,
    plant: Boolean(round.plant_tick),
    defuse: Boolean(round.defuse_tick),
    kills,
    deaths,
    delta: ((kills - deaths) / 8) * 0.2,
  };
});

const SAMPLE_WP: WpResponse = {
  points: SAMPLE_POINTS,
  rounds: SAMPLE_ROUNDS.map((round) => {
    const points = SAMPLE_POINTS.filter((point) => point.round_no === round.round_no);
    return {
      round_no: round.round_no,
      winner_side: round.winner_side ?? "CT",
      t_team: round.t_team,
      winner_team: round.winner_team,
      opening_wp: points[0]?.wp ?? 0.5,
      closing_wp: points[points.length - 1]?.wp ?? 0.5,
    };
  }),
  tickrate: 64,
};

export function HomeSections() {
  const [round, setRound] = useState(9);

  const openRound = (roundNo: number) => {
    setRound(roundNo);
    document.getElementById("rounds")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const selected = SAMPLE_ROUNDS.find((item) => item.round_no === round) ?? SAMPLE_ROUNDS[8];

  return (
    <>
      <section id="how" className="mt-28 scroll-mt-24 border-t border-line pt-12 sm:mt-36">
        <div className="grid gap-x-16 gap-y-8 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
          <div>
            <h2 className="display text-[40px] leading-[1.02] text-ink sm:text-[52px]">
              It starts with three findings.
            </h2>
            <p className="mt-4 max-w-[38ch] text-[16px] leading-relaxed text-muted">
              Every round is priced in win probability. The three biggest losses become three
              sentences, each with the number and the round behind it.
            </p>
            <p className="mt-4 max-w-[38ch] text-[13px] leading-relaxed text-dim">
              No LLM writes these. The same function feeds the page and the coach, so both say the
              same thing.
            </p>
          </div>
          <div>
            <FindingsList findings={SAMPLE_FINDINGS} onRound={openRound} playerName="Vex" />
          </div>
        </div>
      </section>

      <section id="rounds" className="mt-28 scroll-mt-24 border-t border-line pt-12 sm:mt-36">
        <div className="flex flex-wrap items-end justify-between gap-x-12 gap-y-4">
          <h2 className="display max-w-[20ch] text-[40px] leading-[1.02] text-ink sm:text-[52px]">
            Then the round, second by second.
          </h2>
          <p className="max-w-[42ch] text-[16px] leading-relaxed text-muted">
            One band for 24 rounds: your result, your side, your kills and deaths, and the win
            probability you moved. Pick a round to see the curve and the events on it.
          </p>
        </div>

        <div className="mt-8">
          <RoundBand rounds={BAND} selected={round} onSelect={setRound} />
        </div>

        <div className="mt-8 border-t border-line pt-6">
          <RoundDetail
            round={selected}
            wp={SAMPLE_WP}
            kills={SAMPLE_KILLS}
            players={SAMPLE_PLAYERS}
            yourTeam="a"
            onAsk={() => document.getElementById("coach")?.scrollIntoView({ behavior: "smooth" })}
          />
        </div>
      </section>

      <section id="coach" className="mt-28 scroll-mt-24 border-t border-line pt-12 sm:mt-36">
        <div className="grid gap-x-16 gap-y-8 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
          <div>
            <h2 className="display max-w-[16ch] text-[40px] leading-[1.02] text-ink sm:text-[52px]">
              And a coach that cites the round.
            </h2>
            <p className="mt-4 max-w-[36ch] text-[16px] leading-relaxed text-muted">
              Short answer, then the rounds it used. Every round in an answer opens the round
              above.
            </p>
            <p className="mt-4 max-w-[36ch] text-[13px] leading-relaxed text-dim">
              The coach reads this match only, never your other games, never the internet.
            </p>
          </div>

          <div className="border-l border-line pl-6 sm:pl-8">
            <p className="text-[12px] text-dim">You asked</p>
            <p className="mt-1 text-[15px] text-ink">How did my T half go?</p>
            <div className="mt-5 text-[14px] leading-relaxed text-ink/90">
              <div className="answer">
                <RichText text={SAMPLE_COACH_ANSWER} onRound={openRound} maxRound={24} />
              </div>
              <p className="mt-2 text-[11px] text-dim">from rounds 6, 9, 19</p>
            </div>
          </div>
        </div>
      </section>
    </>
  );
}
