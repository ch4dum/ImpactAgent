"use client";

import { useMemo, useRef, useState } from "react";

import { matchClock } from "@/lib/match";
import type { WpPoint } from "@/lib/types";

const W = 900;
const H = 240;
const PAD = { left: 40, right: 14, top: 18, bottom: 28 };

type Props = {
  points: WpPoint[];
  tickrate: number | null;
  round: number;
};

/** The win-probability curve of ONE round (state before each round event). */
export function WpChart({ points, tickrate, round }: Props) {
  const visible = useMemo(() => points.filter((point) => point.round_no === round), [points, round]);
  const [hover, setHover] = useState<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  if (visible.length === 0) {
    return (
      <div className="flex h-48 items-center justify-center rounded-2xl border border-line bg-white/[0.015] text-xs text-dim">
        no win-probability points for round {round}
      </div>
    );
  }

  const chartW = W - PAD.left - PAD.right;
  const chartH = H - PAD.top - PAD.bottom;
  const t0 = visible[0].tick;
  const t1 = visible[visible.length - 1].tick;
  const x = (tick: number) => PAD.left + ((tick - t0) / Math.max(1, t1 - t0)) * chartW;
  const y = (wp: number) => PAD.top + (1 - wp) * chartH;
  const line = visible
    .map((point, index) => `${index === 0 ? "M" : "L"}${x(point.tick).toFixed(1)} ${y(point.wp).toFixed(1)}`)
    .join(" ");
  const area = `${line} L${x(t1).toFixed(1)} ${H - PAD.bottom} L${x(t0).toFixed(1)} ${H - PAD.bottom} Z`;
  const hovered = hover === null ? null : visible[hover];

  const move = (event: React.MouseEvent<SVGSVGElement>) => {
    const rect = svg.current?.getBoundingClientRect();
    if (!rect) return;
    const fraction = Math.max(0, Math.min(1, (event.clientX - rect.left - (PAD.left / W) * rect.width) / (rect.width * (chartW / W))));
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
        aria-label={`Win probability in round ${round}`}
        onMouseMove={move}
        onMouseLeave={() => setHover(null)}
      >
        <defs>
          <linearGradient id="wp-area" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#ff7a1a" stopOpacity="0.3" />
            <stop offset="100%" stopColor="#ff7a1a" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[0.25, 0.5, 0.75].map((value) => (
          <g key={value}>
            <line
              x1={PAD.left}
              x2={W - PAD.right}
              y1={y(value)}
              y2={y(value)}
              stroke={value === 0.5 ? "rgba(255,255,255,0.14)" : "rgba(255,255,255,0.06)"}
              strokeDasharray={value === 0.5 ? "4 5" : undefined}
            />
            <text x={PAD.left - 8} y={y(value) + 3} textAnchor="end" fontSize="9" fill="#6d6d76">
              {Math.round(value * 100)}
            </text>
          </g>
        ))}
        {visible.map((point, index) => (
          <circle
            key={index}
            cx={x(point.tick)}
            cy={y(point.wp)}
            r="1.8"
            fill="rgba(255,193,77,0.55)"
          />
        ))}
        <path d={area} fill="url(#wp-area)" />
        <path d={line} fill="none" stroke="#ffb020" strokeWidth="2" strokeLinejoin="round" />
        {hovered && hover !== null && (
          <g>
            <line
              x1={x(hovered.tick)}
              x2={x(hovered.tick)}
              y1={PAD.top}
              y2={H - PAD.bottom}
              stroke="rgba(255,193,77,0.45)"
            />
            <circle cx={x(hovered.tick)} cy={y(hovered.wp)} r="4" fill="#ffc14d" stroke="#0b0b0d" strokeWidth="2" />
          </g>
        )}
        <text x={PAD.left} y={H - 8} fontSize="9" fill="#6d6d76">
          {matchClock(t0, tickrate)}
        </text>
        <text x={W - PAD.right} y={H - 8} textAnchor="end" fontSize="9" fill="#6d6d76">
          T win probability · round {round}
        </text>
      </svg>
      {hovered && (
        <div
          className="pointer-events-none absolute top-0 -translate-x-1/2 rounded-lg border border-line bg-[#0b0b0d]/95 px-2.5 py-1.5 text-[10px] text-muted shadow-lg"
          style={{ left: `${(x(hovered.tick) / W) * 100}%` }}
        >
          {matchClock(hovered.tick, tickrate)} · <span className="text-t">T {Math.round(hovered.wp * 100)}%</span> /{" "}
          <span className="text-ct">CT {Math.round((1 - hovered.wp) * 100)}%</span>
        </div>
      )}
    </div>
  );
}
