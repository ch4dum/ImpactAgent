"use client";

import type { ReactNode } from "react";

export type BandRound = {
  round_no: number;
  won: boolean | null;
  side: "CT" | "T" | null;
  site: "A" | "B" | null;
  plant: boolean;
  defuse: boolean;
  kills: number | null;
  deaths: number | null;
  delta: number | null; // round win-probability credit of the selected player (fraction)
};

type Props = {
  rounds: BandRound[];
  selected: number | null;
  onSelect: (round: number) => void;
};

/**
 * One horizontal band for the whole match. A cell is a round: your result, your side, your
 * K/D, the plant/defuse and a small ΔWP bar. The half break is a rule, not a second grid.
 */
export function RoundBand({ rounds, selected, onSelect }: Props) {
  // the half break follows the actual side swap (works for overtime too), not a fixed round 13
  const breakAt = rounds.findIndex((round, index) =>
    index > 0 && round.side !== null && rounds[index - 1].side !== null
    && round.side !== rounds[index - 1].side,
  );
  return (
    <div className="-mx-1 overflow-x-auto px-1 pb-1 no-scrollbar">
      <div className="flex min-w-[720px] items-stretch gap-[3px]" role="list" aria-label="Rounds">
        {rounds.map((round, index) => {
          const active = round.round_no === selected;
          const background = round.won === true
            ? "rgba(143,214,160,0.14)"
            : round.won === false
              ? "rgba(255,122,122,0.12)"
              : "rgba(243,239,230,0.04)";
          const bar = round.delta === null
            ? 0
            : Math.min(100, Math.abs(round.delta) * 320);
          return (
            <div
              key={round.round_no}
              role="listitem"
              className={index === breakAt ? "ml-2 border-l border-line-strong pl-2" : ""}
            >
              <button
                type="button"
                onClick={() => onSelect(round.round_no)}
                aria-pressed={active}
                aria-label={`Round ${round.round_no}${round.side ? `, ${round.side}` : ""}${
                  round.won === null ? "" : round.won ? ", won" : ", lost"}${
                  round.site ? `, site ${round.site}` : ""}`}
                title={`Round ${round.round_no}${round.site ? ` · site ${round.site}` : ""}${
                  round.won === null ? "" : round.won ? " · won" : " · lost"}`}
                className="group flex h-[74px] w-[30px] flex-col justify-between px-1 py-1.5 text-left transition-[outline-color,background] sm:h-[80px] sm:w-[31px]"
                style={{
                  background,
                  outline: active ? "1px solid var(--color-signal)" : "1px solid transparent",
                  outlineOffset: 0,
                }}
              >
                <span className="flex w-full items-baseline justify-between">
                  <span className={`num text-[11px] ${active ? "text-ink" : "text-muted"}`}>
                    {round.round_no}
                  </span>
                  <span className={`text-[9px] font-semibold ${round.side === "CT" ? "text-ct" : "text-terror"}`}>
                    {round.side ?? ""}
                  </span>
                </span>

                <span className="num block w-full text-[10px] leading-none text-muted">
                  {round.kills === null && round.deaths === null
                    ? ""
                    : `${round.kills ?? "–"}/${round.deaths ?? "–"}`}
                </span>

                <span className="flex h-2 w-full items-center gap-0.5">
                  {round.plant ? <Glyph label="plant" glyph="◆" /> : null}
                  {round.defuse ? <Glyph label="defuse" glyph="■" /> : null}
                  {round.site ? (
                    <span className="num ml-auto text-[8px] leading-none text-dim">{round.site}</span>
                  ) : null}
                </span>

                <span className="block h-[3px] w-full bg-white/[0.06]">
                  <span
                    className="block h-full"
                    style={{
                      width: `${bar}%`,
                      background: round.delta !== null && round.delta < 0
                        ? "var(--color-bad)"
                        : "var(--color-good)",
                      opacity: 0.85,
                    }}
                  />
                </span>
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Glyph({ label, glyph }: { label: string; glyph: ReactNode }) {
  return (
    <span className="text-[8px] leading-none text-ink/80" title={label} aria-label={label}>
      {glyph}
    </span>
  );
}
