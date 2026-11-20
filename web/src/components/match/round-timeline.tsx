"use client";

import { useMemo } from "react";

import { RoundGrid } from "@/components/match/round-grid";
import { WpChart } from "@/components/match/wp-chart";
import { buyLabel, reasonLabel, sideLabel } from "@/lib/format";
import type { Round, WpResponse } from "@/lib/types";

type Props = {
  rounds: Round[];
  wp: WpResponse | null;
  selectedRound: number | null;
  onSelectRound: (round: number | null) => void;
};

export function RoundTimeline({ rounds, wp, selectedRound, onSelectRound }: Props) {
  const active = selectedRound ?? rounds[0]?.round_no ?? 1;
  const detail = useMemo(
    () => rounds.find((round) => round.round_no === active) ?? null,
    [rounds, active],
  );
  const wpDetail = useMemo(
    () => wp?.rounds.find((round) => round.round_no === active) ?? null,
    [wp, active],
  );
  const biggestSwing = useMemo(() => {
    if (!wp) return null;
    return wp.rounds.reduce(
      (worst, round) => {
        const swing = Math.abs(round.closing_wp - round.opening_wp);
        return swing > worst.swing ? { swing, round } : worst;
      },
      { swing: 0, round: wp.rounds[0] },
    );
  }, [wp]);

  return (
    <section className="card-surface rounded-3xl p-5 sm:p-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <span className="eyebrow">round timeline</span>
          <h2 className="mt-1 text-lg font-semibold text-ink">
            Win probability
            <span className="ml-2 text-sm font-normal text-dim">round {active}</span>
          </h2>
          <p className="mt-1 text-[11px] text-dim">
            P(T wins) before each round event, from the stored states; click a round below to switch.
          </p>
        </div>
        {biggestSwing && biggestSwing.round && (
          <span className="rounded-full border border-line bg-white/[0.02] px-3 py-1 text-[10px] text-dim">
            biggest swing · round {biggestSwing.round.round_no} (
            {Math.round(biggestSwing.swing * 100)} pp)
          </span>
        )}
      </div>

      <div className="mt-4">
        {wp && wp.points.length > 0 ? (
          <WpChart points={wp.points} tickrate={wp.tickrate} round={active} />
        ) : (
          <div className="flex h-40 items-center justify-center rounded-2xl border border-line bg-white/[0.015] text-xs text-dim">
            win-probability states are not available for this match
          </div>
        )}
      </div>

      {wp && wp.points.length > 0 && (
        <div className="mt-4">
          <RoundGrid rounds={rounds} points={wp.points} selected={active} onSelect={onSelectRound} />
        </div>
      )}

      {detail && (
        <div className="mt-4 rounded-2xl border border-line bg-white/[0.02] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm text-ink">
              Round {detail.round_no}
              <span className="text-dim"> · </span>
              <span className={detail.winner_side === "T" ? "text-t" : "text-ct"}>
                {sideLabel(detail.winner_side)} win
              </span>
              <span className="text-dim"> · {reasonLabel(detail.win_reason)}</span>
            </p>
            {wpDetail && (
              <p className="text-[11px] text-dim tabular">
                T win probability {Math.round(wpDetail.opening_wp * 100)}% →{" "}
                {Math.round(wpDetail.closing_wp * 100)}%
              </p>
            )}
          </div>
          <dl className="mt-3 grid grid-cols-2 gap-3 text-[11px] sm:grid-cols-4">
            <div>
              <dt className="text-dim">CT buy</dt>
              <dd className="mt-0.5 text-muted">
                {buyLabel(detail.ct_buy_type)}
                {detail.ct_equip_value !== null ? ` · $${detail.ct_equip_value.toLocaleString("en-US")}` : ""}
              </dd>
            </div>
            <div>
              <dt className="text-dim">T buy</dt>
              <dd className="mt-0.5 text-muted">
                {buyLabel(detail.t_buy_type)}
                {detail.t_equip_value !== null ? ` · $${detail.t_equip_value.toLocaleString("en-US")}` : ""}
              </dd>
            </div>
            <div>
              <dt className="text-dim">Bomb site</dt>
              <dd className="mt-0.5 text-muted">{detail.plant_site ?? "not planted"}</dd>
            </div>
            <div>
              <dt className="text-dim">CT team</dt>
              <dd className="mt-0.5 text-muted">{detail.ct_team ?? "–"}</dd>
            </div>
          </dl>
        </div>
      )}
    </section>
  );
}
