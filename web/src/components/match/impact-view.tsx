"use client";

import { useEffect, useMemo, useState } from "react";

import { api } from "@/lib/api";
import type { PlayerRow } from "@/lib/match";
import type { RatingBreakdown, Round } from "@/lib/types";

type Props = {
  matchId: string;
  rows: PlayerRow[];
  rounds: Round[];
  roundsPlayed: number;
  onReplay: (roundNo: number, seconds?: number) => void;
};

const CATEGORY_LABEL: Record<string, string> = {
  kill: "Kills", death: "Deaths", damage: "Damage", trade: "Trades", assist: "Assists",
  opening: "Opening", opening_duel: "Opening duels", mid_round_kd: "Mid-round fights",
  damage_assist: "Damage & assists", traded: "Trades", retake: "Retakes", rotate: "Rotations",
  afterplant: "After plant", clutch: "Clutches", clutches: "Clutches", plant: "Plant",
  explode: "Explode", defuse: "Defuse", time: "Time", disconnect: "Disconnect", other: "Other",
};

function pp(fraction: number | null | undefined, digits = 1): string {
  if (fraction === null || fraction === undefined || Number.isNaN(fraction)) return "–";
  const value = fraction * 100;
  return `${value > 0 ? "+" : ""}${value.toFixed(digits)}`;
}

/** A half-circle gauge: the needle is the player's mean, the tick is the reference mean. */
function Gauge({ label, value, reference, unit = "pp / round" }: {
  label: string;
  value: number | null;
  reference: number | null;
  unit?: string;
}) {
  const span = 40;               // the gauge covers -20 … +20 pp per round
  const position = (number: number) => Math.max(0, Math.min(1, (number + span / 2) / span));
  const needle = value === null ? null : position(value * 100);
  const tick = reference === null ? null : position(reference * 100);
  const angle = (fraction: number) => Math.PI * (1 - fraction);
  const point = (fraction: number, radius: number) => ({
    x: 60 + radius * Math.cos(angle(fraction)),
    y: 58 - radius * Math.sin(angle(fraction)),
  });
  const needlePoint = needle === null ? null : point(needle, 38);
  const tickPoint = tick === null ? null : point(tick, 46);
  const label2 = value === null ? "no rounds" : reference === null ? "no reference"
    : value - reference > 0.02 ? "OVERPERFORMING"
      : reference - value > 0.02 ? "UNDERPERFORMING" : "ON PAR";
  const tone = value === null ? "text-dim"
    : value - (reference ?? 0) > 0.02 ? "text-good"
      : (reference ?? 0) - value > 0.02 ? "text-bad" : "text-muted";
  return (
    <div>
      <p className="text-caption text-dim">{label}</p>
      <svg viewBox="0 0 120 66" className="mt-1 w-full max-w-[120px]" role="img"
        aria-label={`${label}: ${value === null ? "no value" : pp(value)} ${unit}`}>
        <path d="M 12 58 A 48 48 0 0 1 108 58" fill="none" stroke="rgba(243,239,230,0.14)"
          strokeWidth="5" />
        {tickPoint ? (
          <circle cx={tickPoint.x} cy={tickPoint.y} r="2.5" fill="var(--color-warn)" />
        ) : null}
        {needlePoint ? (
          <line x1="60" y1="58" x2={needlePoint.x} y2={needlePoint.y}
            stroke={value !== null && value >= (reference ?? 0) ? "var(--color-good)" : "var(--color-bad)"}
            strokeWidth="2.5" strokeLinecap="round" />
        ) : null}
        <circle cx="60" cy="58" r="3" fill="var(--color-ink)" />
      </svg>
      <p className={`num mt-1 text-title leading-none ${tone}`}>
        {value === null ? "–" : pp(value, 1)}
      </p>
      <p className="mt-1 text-micro text-dim">{label2}</p>
    </div>
  );
}

/** Impact (§B5): the player's credit, its categories, and one bar per round that opens the replay. */
export function ImpactView({ matchId, rows, rounds, roundsPlayed, onReplay }: Props) {
  const [selected, setSelected] = useState<string | null>(null);
  const [data, setData] = useState<RatingBreakdown | null>(null);
  // which player's request failed: `null` = no failure, so changing the player retries
  const [errorFor, setErrorFor] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  const pickable = useMemo(() => rows.filter((row) => row.player.steam_id), [rows]);
  const activeRow = useMemo(
    () => pickable.find((row) => row.key === selected) ?? pickable[0] ?? null,
    [pickable, selected],
  );
  const steamId = activeRow?.player.steam_id ?? null;

  useEffect(() => {
    if (!steamId) return;
    let cancelled = false;
    api<RatingBreakdown>(`/matches/${matchId}/rating-breakdown?steam_id=${steamId}&by_round=true`)
      .then((body) => {
        if (cancelled) return;
        setData(body);
        setErrorFor(null);
      })
      .catch(() => {
        if (!cancelled) setErrorFor(steamId);
      });
    return () => {
      cancelled = true;
    };
  }, [matchId, steamId, nonce]);

  if (!activeRow) {
    return <p className="border-t border-line py-6 text-body text-muted">No players in this match.</p>;
  }
  if (errorFor === steamId) {
    return (
      <div className="border-t border-line py-6">
        <p className="text-body text-muted">
          This player&apos;s impact is not stored for this match (or they are hidden).
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-caption text-dim">
            Player
            <select value={activeRow.key} onChange={(event) => setSelected(event.target.value)}
              className="h-8 border border-line bg-transparent px-2 text-caption text-ink outline-none">
              {pickable.map((row) => (
                <option key={row.key} value={row.key} className="bg-paper">{row.player.name}</option>
              ))}
            </select>
          </label>
          <button type="button" className="btn-line !px-3 !py-1.5 text-caption"
            onClick={() => setNonce((value) => value + 1)}>
            Try again
          </button>
        </div>
      </div>
    );
  }
  // a request for another player must not show stale bars
  if (!data || data.steam_id !== steamId) {
    return <div className="mt-4 h-64 animate-pulse bg-white/[0.03]" />;
  }

  // `rating_events.delta` is a fraction of the round's win probability (credit.py); pp() is the
  // only place that turns it into percentage points, so never pre-multiply here
  const perRound = roundsPlayed ? data.total / roundsPlayed : 0;
  const byCategory = new Map<string, number>();
  for (const part of data.parts) {
    byCategory.set(part.category, (byCategory.get(part.category) ?? 0) + part.sum);
  }
  const categories = [...byCategory.entries()].sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
  const maxCategory = Math.max(0.0001, ...categories.map(([, sum]) => Math.abs(sum)));
  const roundRows = data.rounds ?? [];
  // every round gets a slot, so the axis has no holes where there was no credit event
  const bars = Array.from({ length: Math.max(roundsPlayed, roundRows.length) }, (_, index) => {
    const roundNo = index + 1;
    return roundRows.find((row) => row.round_no === roundNo)
      ?? { round_no: roundNo, total: 0, parts: [] };
  });
  const maxRound = Math.max(0.0001, ...roundRows.map((row) => Math.abs(row.total)));
  const sideOf = (roundNo: number): "CT" | "T" | null => {
    const round = rounds.find((item) => item.round_no === roundNo);
    if (!round?.ct_team) return null;
    return round.ct_team === activeRow.player.team ? "CT" : "T";
  };
  // consistency: the mean of the per-round credit (same unit as the bars: a fraction of WP)
  const meanOf = (rowsIn: typeof roundRows) => (rowsIn.length
    ? rowsIn.reduce((sum, row) => sum + row.total, 0) / rowsIn.length : null);
  const overall = meanOf(roundRows);
  const sideMeans = {
    T: meanOf(roundRows.filter((row) => sideOf(row.round_no) === "T")),
    CT: meanOf(roundRows.filter((row) => sideOf(row.round_no) === "CT")),
  };

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-line pb-3">
        <div>
          <h2 className="display text-figure text-ink sm:text-display-sm">Rating Breakdown</h2>
          <p className="mt-1 text-caption text-dim">
            where this player&apos;s rating came from: the total, the categories and the rounds
          </p>
        </div>
        <label className="flex items-center gap-2 text-caption text-dim">
          Player
          <select value={activeRow.key}
            onChange={(event) => setSelected(event.target.value)}
            className="h-8 border border-line bg-transparent px-2 text-caption text-ink outline-none">
            {pickable.map((row) => (
              <option key={row.key} value={row.key} className="bg-paper">
                {row.player.name}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="mt-4 flex flex-wrap items-end gap-x-section gap-y-3">
        <div>
          <p className="text-caption text-dim">Impact / round</p>
          <p className="num text-display-sm leading-none text-ink">{pp(perRound, 2).replace("+", "")}</p>
        </div>
        <div>
          <p className="text-caption text-dim">Total this match</p>
          <p className={`num text-heading-lg leading-none ${data.total >= 0 ? "text-good" : "text-bad"}`}>{pp(data.total)}</p>
        </div>
        <div>
          <p className="text-caption text-dim">Rounds</p>
          <p className="num text-heading-lg leading-none text-ink">{roundsPlayed}</p>
        </div>
      </div>

      <section className="mt-stack border-t border-line pt-4">
        <h3 className="text-body text-ink">Consistency</h3>
        <p className="mt-1 text-caption text-dim">
          the mean credit per round on each side · the tick is the player&apos;s own match mean
        </p>
        <div className="mt-3 grid grid-cols-3 gap-x-stack">
          <Gauge label="Rating" value={overall} reference={overall} />
          <Gauge label="T side" value={sideMeans.T} reference={overall} />
          <Gauge label="CT side" value={sideMeans.CT} reference={overall} />
        </div>
      </section>

      <section className="mt-stack">
        <h3 className="text-body text-ink">Where it came from</h3>
        <ul className="mt-2 space-y-1.5">
          {categories.map(([category, sum]) => (
            <li key={category} className="grid grid-cols-[90px_minmax(0,1fr)_64px] items-center gap-3 text-caption">
              <span className="text-muted">{CATEGORY_LABEL[category] ?? category}</span>
              <span className="flex h-2 items-center">
                <span className="h-2 bg-white/[0.06]" style={{ width: "100%" }}>
                  <span className="block h-full"
                    style={{
                      width: `${(Math.abs(sum) / maxCategory) * 100}%`,
                      background: sum >= 0 ? "var(--color-good)" : "var(--color-bad)",
                      marginLeft: sum >= 0 ? 0 : "auto",
                    }} />
                </span>
              </span>
              <span className={`num text-right ${sum >= 0 ? "text-good" : "text-bad"}`}>{pp(sum)}</span>
            </li>
          ))}
        </ul>
      </section>

      <section className="mt-stack">
        <h3 className="text-body text-ink">Round by round</h3>
        {roundRows.length === 0 ? (
          <p className="mt-2 text-caption text-muted">No rating events for this player.</p>
        ) : (
          <>
            <div className="mt-2 flex h-32 items-center gap-1 overflow-x-auto">
              {bars.map((row) => {
                const side = sideOf(row.round_no);
                const height = Math.max(3, (Math.abs(row.total) / maxRound) * 100);
                const positive = row.total >= 0;
                return (
                  <button key={row.round_no} type="button"
                    onClick={() => onReplay(row.round_no)}
                    title={`Round ${row.round_no} · ${pp(row.total)} pp · ${side ?? ""} · open in the replay`}
                    className="group relative flex h-full w-6 shrink-0 flex-col justify-center"
                    aria-label={`Round ${row.round_no}, ${pp(row.total)} points, watch in replay`}>
                    <span className="w-full" style={{
                      height: `${height / 2}%`,
                      marginBottom: positive ? "50%" : 0,
                      marginTop: positive ? 0 : "50%",
                      background: positive ? "var(--color-good)" : "var(--color-bad)",
                      opacity: 0.85,
                    }} />
                    <span className={`num absolute -bottom-4 left-1/2 -translate-x-1/2 text-micro ${
                      side === "CT" ? "text-ct" : side === "T" ? "text-terror" : "text-dim"}`}>
                      {row.round_no}
                    </span>
                  </button>
                );
              })}
            </div>
            <p className="mt-5 text-micro text-dim">
              click a bar to open that round in the 2D replay · green adds win probability, red takes it
            </p>
          </>
        )}
      </section>
    </div>
  );
}
