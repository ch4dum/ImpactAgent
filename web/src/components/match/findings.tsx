"use client";

import type { Finding } from "@/lib/types";

type Props = {
  findings: Finding[];
  onRound?: (round: number) => void;
  playerName?: string;
};

/**
 * The focal point of a match page: three numbered rows, one sentence and one number each.
 * Open space and 1px rules only; no cards.
 */
export function FindingsList({ findings, onRound, playerName }: Props) {
  return (
    <ol>
      {findings.map((finding, index) => {
        const round = finding.round_no;
        const body = (
          <>
            <span className="num w-6 shrink-0 pt-1 text-[12px] text-dim">
              {String(index + 1).padStart(2, "0")}
            </span>
            <span className="min-w-0 flex-1 text-[15px] leading-snug text-ink sm:text-[16px]">
              {finding.sentence}
            </span>
            <span className="flex shrink-0 flex-col items-end gap-0.5 pl-2 text-right">
              <span className="num text-[22px] font-medium leading-none text-ink sm:text-[26px]">
                {finding.value}
              </span>
              <span className="text-[11px] leading-tight text-dim">{finding.value_label}</span>
              {round ? (
                <span className="mt-1 text-[12px] text-signal">
                  Round {round} <span aria-hidden>→</span>
                </span>
              ) : null}
            </span>
          </>
        );
        return (
          <li key={finding.id} className="border-t border-line first:border-t-0">
            {round && onRound ? (
              <button
                type="button"
                onClick={() => onRound(round)}
                className="flex w-full items-start gap-3 py-4 text-left transition-colors hover:bg-white/[0.025] sm:gap-5 sm:py-5"
                aria-label={`${playerName ? `${playerName}: ` : ""}${finding.sentence} Open round ${round}`}
              >
                {body}
              </button>
            ) : (
              <div className="flex items-start gap-3 py-4 sm:gap-5 sm:py-5">{body}</div>
            )}
          </li>
        );
      })}
    </ol>
  );
}
