"use client";

import Link from "next/link";

import { FindingsList } from "@/components/match/findings";
import { RoundBand, type BandRound } from "@/components/match/round-band";
import { SAMPLE_FINDINGS, SAMPLE_MATCH, SAMPLE_PLAYERS, SAMPLE_ROUNDS } from "@/lib/sample";

function sampleBand(): BandRound[] {
  return SAMPLE_ROUNDS.map((round, index) => {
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
}

const BAND = sampleBand();

export function Hero() {
  const jumpToRounds = () => {
    document.getElementById("rounds")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  return (
    <section className="pt-6 sm:pt-10">
      <h1 className="display max-w-[15ch] text-[clamp(3.4rem,9.2vw,7rem)] text-ink">
        Every round has a reason.
      </h1>

      <div className="mt-7 flex flex-col gap-6 border-b border-line pb-8 sm:flex-row sm:items-end sm:justify-between">
        <p className="max-w-[46ch] text-[18px] leading-relaxed text-muted sm:text-[19px]">
          Upload one demo. See the three things that decided your match, then ask why.
        </p>
        <Link href="/upload" className="btn-primary shrink-0">
          Upload a demo
        </Link>
      </div>

      <div className="relative mt-10">
        <div
          aria-hidden
          className="pointer-events-none absolute inset-x-8 -top-px h-px bg-gradient-to-r from-transparent via-white/40 to-transparent"
        />
        <div className="border border-line bg-raise p-1.5 sm:p-2">
          <div className="relative overflow-hidden bg-paper px-4 pb-4 pt-3 sm:px-6 sm:pb-5 sm:pt-4">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-line pb-3">
              <div className="flex items-baseline gap-3">
                <span className="display text-[22px] capitalize text-ink">Mirage</span>
                <span className="num text-[13px] text-dim">13 : 11</span>
              </div>
              <span className="text-[11px] text-dim">Team A won · sample match</span>
            </div>

            <div className="grid gap-x-8 gap-y-4 pt-4 sm:grid-cols-[minmax(0,1fr)_210px]">
              <div>
                <p className="text-[12px] text-dim">Three things that decided it</p>
                <div className="mt-1">
                  <FindingsList
                    findings={SAMPLE_FINDINGS.slice(0, 2)}
                    onRound={jumpToRounds}
                    playerName="ch4dum"
                  />
                </div>
              </div>
              <div className="hidden border-t border-line pt-3 sm:block sm:border-l sm:border-t-0 sm:pl-6 sm:pt-0">
                <p className="text-[12px] text-dim">ch4dum · you</p>
                <p className="num mt-1 text-[30px] leading-none text-ink">
                  {SAMPLE_MATCH.score_a}
                  <span className="text-[18px] text-dim"> : </span>
                  {SAMPLE_MATCH.score_b}
                </p>
                <p className="mt-1 text-[11px] text-muted">rating 1.42 · impact +4.8</p>
                <p className="mt-4 text-[11px] leading-relaxed text-dim">
                  {SAMPLE_PLAYERS[1].name} on Team A · {SAMPLE_MATCH.rounds_played} rounds
                </p>
              </div>
            </div>

            <div className="mt-4 hidden border-t border-line pt-3 sm:block">
              <RoundBand rounds={BAND} selected={9} onSelect={jumpToRounds} />
            </div>
          </div>
        </div>
        <p className="mt-3 text-[11px] text-dim">
          This is the real match view with sample data, not a mock-up chart.
        </p>
      </div>
    </section>
  );
}
