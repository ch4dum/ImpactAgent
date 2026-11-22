"use client";

import { useMemo, useRef, useState } from "react";

import { wpForTeam } from "@/lib/format";
import type { Kill, Round, WpPoint } from "@/lib/types";

const W = 680;
const H = 220;
const PAD = { left: 34, right: 12, top: 16, bottom: 26 };

type Props = {
  points: WpPoint[];         // all rounds; filtered here
  round: Round;
  yourTeam: "a" | "b";
  kills: Kill[];
  names: Map<string, string>;
  tickrate: number | null;
};

type Marker = {
  tick: number;
  kind: "kill" | "plant" | "defuse";
  label: string;
};

/**
 * One round's win probability from *your team's* side, with kill / plant / defuse markers.
 * The API stores P(T wins); the curve is flipped per round, so it stays correct after the half.
 */
export function WpChart({ points, round, yourTeam, kills, names, tickrate }: Props) {
  const visible = useMemo(() => points.filter((p) => p.round_no === round.round_no), [points, round]);
  const [hover, setHover] = useState<number | null>(null);
  const [marker, setMarker] = useState<Marker | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  const rate = tickrate || 64;
  const t0 = round.freeze_end_tick ?? visible[0]?.tick ?? 0;
  const t1 = round.end_tick ?? visible[visible.length - 1]?.tick ?? t0 + 115 * rate;
  const chartW = W - PAD.left - PAD.right;
  const chartH = H - PAD.top - PAD.bottom;
  const x = (tick: number) => PAD.left + ((tick - t0) / Math.max(1, t1 - t0)) * chartW;
  const y = (value: number) => PAD.top + (1 - value) * chartH;
  const ourWp = (point: WpPoint) => wpForTeam(point.wp, round.t_team, yourTeam);

  const markers: Marker[] = useMemo(() => {
    const out: Marker[] = [];
    for (const kill of kills) {
      if (kill.round_no !== round.round_no) continue;
      const attacker = kill.attacker_id ? names.get(String(kill.attacker_id)) : null;
      const victim = kill.victim_id ? names.get(String(kill.victim_id)) : null;
      if (!attacker || !victim) continue;
      out.push({
        tick: Number(kill.tick),
        kind: "kill",
        label: `${attacker} → ${victim}${kill.weapon ? ` (${String(kill.weapon)})` : ""}`,
      });
    }
    if (round.plant_tick) {
      out.push({ tick: round.plant_tick, kind: "plant", label: `Bomb planted${round.plant_site ? ` on ${round.plant_site}` : ""}` });
    }
    if (round.defuse_tick) {
      out.push({ tick: round.defuse_tick, kind: "defuse", label: "Bomb defused" });
    }
    return out;
  }, [kills, names, round]);

  if (visible.length === 0) {
    return (
      <div className="flex h-[180px] items-center justify-center border border-dashed border-line text-body text-dim">
        Win probability is not stored for this round.
      </div>
    );
  }

  const line = visible.map((point, index) =>
    `${index === 0 ? "M" : "L"}${x(point.tick).toFixed(1)} ${y(ourWp(point)).toFixed(1)}`,
  ).join(" ");
  const area = `${line} L${x(visible[visible.length - 1].tick).toFixed(1)} ${H - PAD.bottom} L${x(visible[0].tick).toFixed(1)} ${H - PAD.bottom} Z`;
  const hovered = hover === null ? null : visible[hover];
  const markersAt = markers.map((entry) => {
    const nearest = visible.reduce((best, point) =>
      Math.abs(point.tick - entry.tick) < Math.abs(best.tick - entry.tick) ? point : best,
    );
    return { ...entry, value: ourWp(nearest) };
  });

  const move = (event: React.MouseEvent<SVGSVGElement>) => {
    const rect = svg.current?.getBoundingClientRect();
    if (!rect) return;
    const fraction = Math.max(
      0,
      Math.min(1, (event.clientX - rect.left - (PAD.left / W) * rect.width) / (rect.width * (chartW / W))),
    );
    const tick = t0 + fraction * (t1 - t0);
    let best = 0;
    let bestDistance = Number.POSITIVE_INFINITY;
    visible.forEach((point, index) => {
      const distance = Math.abs(point.tick - tick);
      if (distance < bestDistance) {
        bestDistance = distance;
        best = index;
      }
    });
    setHover(best);
  };

  return (
    <div className="relative">
      <svg
        ref={svg}
        viewBox={`0 0 ${W} ${H}`}
        className="h-auto w-full cursor-crosshair"
        role="img"
        aria-label={`Win probability for your team in round ${round.round_no}`}
        onMouseMove={move}
        onMouseLeave={() => { setHover(null); setMarker(null); }}
      >
        <defs>
          <linearGradient id="wp-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--color-ink)" stopOpacity="0.1" />
            <stop offset="100%" stopColor="var(--color-ink)" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[0, 0.25, 0.5, 0.75, 1].map((value) => (
          <g key={value}>
            <line
              x1={PAD.left}
              x2={W - PAD.right}
              y1={y(value)}
              y2={y(value)}
              stroke={value === 0.5 ? "var(--color-line-strong)" : "var(--color-line)"}
              strokeDasharray={value === 0.5 ? "3 4" : undefined}
            />
            <text x={PAD.left - 7} y={y(value) + 3} textAnchor="end" fontSize="10" fill="var(--color-dim)" fontFamily="var(--font-mono)">
              {Math.round(value * 100)}
            </text>
          </g>
        ))}
        {[0, 30, 60, 90, 115].map((seconds) => {
          const tick = t0 + seconds * rate;
          if (tick > t1) return null;
          return (
            <text key={seconds} x={x(tick)} y={H - 8} textAnchor="middle" fontSize="10" fill="var(--color-dim)" fontFamily="var(--font-mono)">
              {seconds}s
            </text>
          );
        })}
        <path d={area} fill="url(#wp-fill)" />
        <path d={line} fill="none" stroke="var(--color-ink)" strokeWidth="1.7" strokeLinejoin="round" />
        {markersAt.map((entry, index) => (
          <g
            key={`${entry.kind}-${index}`}
            onMouseEnter={() => setMarker(entry)}
            onMouseLeave={() => setMarker(null)}
            style={{ cursor: "pointer" }}
          >
            <circle cx={x(entry.tick)} cy={y(entry.value)} r="9" fill="transparent" />
            {entry.kind === "kill" ? (
              <circle cx={x(entry.tick)} cy={y(entry.value)} r="2.8" fill="var(--color-ink)" />
            ) : entry.kind === "plant" ? (
              <rect x={x(entry.tick) - 3.4} y={y(entry.value) - 3.4} width="6.8" height="6.8" fill="var(--color-warn)" transform={`rotate(45 ${x(entry.tick)} ${y(entry.value)})`} />
            ) : (
              <rect x={x(entry.tick) - 3} y={y(entry.value) - 3} width="6" height="6" fill="var(--color-good)" />
            )}
          </g>
        ))}
        {hovered && hover !== null && (
          <line
            x1={x(hovered.tick)}
            x2={x(hovered.tick)}
            y1={PAD.top}
            y2={H - PAD.bottom}
            stroke="var(--color-signal)" strokeOpacity="0.5"
          />
        )}
        <text x={W - PAD.right} y={H - 8} textAnchor="end" fontSize="10" fill="var(--color-dim)">
          your team
        </text>
      </svg>

      {hovered && hover !== null && (
        <div
          className="pointer-events-none absolute top-0 -translate-x-1/2 border border-line bg-paper px-2.5 py-1.5 text-caption text-muted"
          style={{ left: `${(x(hovered.tick) / W) * 100}%` }}
        >
          <span className="num text-ink">
            {Math.max(0, Math.round((hovered.tick - t0) / rate))}s
          </span>
          {" · "}
          <span className="num text-ink">{Math.round(ourWp(hovered) * 100)}%</span> yours
          <span className="text-dim"> / </span>
          <span className="num">{Math.round((1 - ourWp(hovered)) * 100)}%</span> theirs
        </div>
      )}
      {marker && (
        <div className="pointer-events-none absolute bottom-7 left-0 border border-line bg-paper px-2.5 py-1.5 text-caption text-ink">
          <span className="text-dim">{marker.kind === "kill" ? "kill" : marker.kind}</span> · {marker.label}
        </div>
      )}
    </div>
  );
}
