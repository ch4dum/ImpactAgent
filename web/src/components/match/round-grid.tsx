"use client";

import type { Round, WpPoint } from "@/lib/types";

const W = 64;
const H = 30;

type Props = {
  rounds: Round[];
  points: WpPoint[];
  selected: number;
  onSelect: (round: number) => void;
};

export function RoundGrid({ rounds, points, selected, onSelect }: Props) {
  const byRound = new Map<number, WpPoint[]>();
  for (const point of points) {
    const list = byRound.get(point.round_no) ?? [];
    list.push(point);
    byRound.set(point.round_no, list);
  }

  return (
    <div className="grid grid-cols-6 gap-1.5 sm:grid-cols-10 lg:grid-cols-12">
      {rounds.map((round) => {
        const list = byRound.get(round.round_no) ?? [];
        const wonByT = round.winner_side === "T";
        const active = round.round_no === selected;
        const stroke = wonByT ? "#ff9a3c" : "#5e9bff";
        const t0 = list[0]?.tick ?? 0;
        const t1 = list[list.length - 1]?.tick ?? 1;
        const path = list
          .map((point, index) => {
            const x = 2 + ((point.tick - t0) / Math.max(1, t1 - t0)) * (W - 4);
            const y = 2 + (1 - point.wp) * (H - 4);
            return `${index === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`;
          })
          .join(" ");
        return (
          <button
            key={round.round_no}
            type="button"
            onClick={() => onSelect(round.round_no)}
            title={`round ${round.round_no} · ${wonByT ? "T" : "CT"} win`}
            className={`rounded-lg border p-1 transition-colors ${
              active
                ? "border-accent/70 bg-accent/[0.08]"
                : "border-line bg-white/[0.015] hover:border-line-strong hover:bg-white/[0.04]"
            }`}
          >
            <span className="flex items-center justify-between px-0.5">
              <span className={`text-[10px] tabular ${active ? "text-accent-2" : "text-muted"}`}>
                {round.round_no}
              </span>
              <span className={`h-1 w-1 rounded-full ${wonByT ? "bg-t" : "bg-ct"}`} />
            </span>
            <svg viewBox={`0 0 ${W} ${H}`} className="mt-0.5 h-6 w-full" aria-hidden>
              <line x1="0" y1={H / 2} x2={W} y2={H / 2} stroke="rgba(255,255,255,0.1)" strokeDasharray="2 3" />
              {path ? (
                <path d={path} fill="none" stroke={stroke} strokeWidth="1.4" strokeLinejoin="round" />
              ) : (
                <line x1="4" y1={H / 2} x2={W - 4} y2={H / 2} stroke={stroke} strokeOpacity="0.4" />
              )}
            </svg>
          </button>
        );
      })}
    </div>
  );
}
