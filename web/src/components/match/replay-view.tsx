"use client";

import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, ApiError } from "@/lib/api";
import { API_URL } from "@/lib/env";
import {
  clock, firstTick, interpolate, interpolateAngle, lastTick, pixelsPerUnit, sampleAt, secondsAt,
  secondsFromTick, tickFromSeconds, toPixels, weaponLabel, weaponName, zoneOwnersAt, zoneSide,
} from "@/lib/replay";
import { alpha, token } from "@/lib/theme";
import type { ReplayResponse, ReplayPlayer, Round } from "@/lib/types";
import { useQueryParam } from "@/lib/use-query";

const STEP_SECONDS = 5;
const SPEEDS = [0.5, 1, 2, 4] as const;

/** A player's name as it fits on the map: the first word, cut to 10 characters. Redacted players
 * arrive as "Player N" (identical for everyone), so they keep their unmistakable label instead. */
export function shortName(player: Pick<ReplayPlayer, "name" | "label">): string {
  const name = player.name?.trim() ?? "";
  if (!name || /^Player(\s*\d+)?$/i.test(name)) return player.label ?? "";
  const first = name.split(/\s+/)[0] ?? name;
  const chars = [...first];
  return chars.length <= 10 ? first : `${chars.slice(0, 9).join("")}…`;
}

type Props = {
  matchId: string;
  rounds: Round[];
  yourTeam: "a" | "b" | null;
  tickrate: number;
};

type StageProps = {
  data: ReplayResponse;
  rounds: Round[];
  yourTeam: "a" | "b" | null;
  tickrate: number;
  /** `?t=` of the deep link, or null when the page arrived without one (then: play). */
  startSeconds: number | null;
  onTime: (seconds: number) => void;
  onRound: (roundNo: number) => void;
};

/** The name shown in the kill feed: a redacted player keeps the label, because the API names
 * them "Player N" where N is the order in the kills table, not their map label. */
export function feedName(player: Pick<ReplayPlayer, "name" | "label" | "redacted">): string {
  return player.redacted ? player.label ?? "" : player.name;
}

function sideColor(side: "CT" | "T" | null): string {
  return side === "CT" ? token("--color-ct") : token("--color-terror");
}

function sideOf(round: Round | undefined, team: "a" | "b" | null): "CT" | "T" | null {
  if (!round || !team) return null;
  return round.ct_team === team ? "CT" : "T";
}

/** Index of the sample at or before `tick` (the HUD is not interpolated). */
function sampleIndex(ticks: number[], tick: number): number {
  if (!ticks.length) return 0;
  let lo = 0;
  let hi = ticks.length - 1;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    if (ticks[mid] <= tick) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

/**
 * The 2D replay tab: one round of the 8 Hz track, playable, linkable (`?round=N&t=SS`).
 * The loader stays in `ReplayView`; this stage is keyed by round so its playback state resets
 * without an effect that writes state.
 */
export function ReplayView({ matchId, rounds, yourTeam, tickrate }: Props) {
  const [roundParam, setRoundParam] = useQueryParam("round", { push: true });
  const [timeParam, setTimeParam] = useQueryParam("t");
  const [data, setData] = useState<ReplayResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const cache = useRef(new Map<number, ReplayResponse>());

  const firstRound = rounds[0]?.round_no ?? 1;
  const roundNo = Math.min(
    rounds[rounds.length - 1]?.round_no ?? firstRound,
    Math.max(firstRound, Number(roundParam ?? firstRound) || firstRound),
  );

  useEffect(() => {
    let cancelled = false;
    const cached = cache.current.get(roundNo);
    if (cached) {
      setData(cached);
      setError(null);
      return;
    }
    setLoading(true);
    api<ReplayResponse>(`/matches/${matchId}/replay/${roundNo}`)
      .then((body) => {
        if (cancelled) return;
        cache.current.set(roundNo, body);
        setData(body);
        setError(null);
      })
      .catch((exc: unknown) => {
        if (cancelled) return;
        setData(null);
        const status = exc instanceof ApiError ? exc.status : 0;
        setError(status === 404 ? "The replay of this round is not stored."
          : status === 0 ? "The API did not answer." : "The replay could not be loaded.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [matchId, roundNo]);

  const goRound = useCallback((next: number) => {
    const low = rounds[0]?.round_no ?? 1;
    const high = rounds[rounds.length - 1]?.round_no ?? low;
    setData(null);
    setTimeParam(null);
    setRoundParam(String(Math.min(high, Math.max(low, next))));
  }, [rounds, setRoundParam, setTimeParam]);

  if (error) {
    return <div className="border border-line bg-raise/40 px-5 py-8 text-body text-muted">{error}</div>;
  }
  if (!data) {
    return (
      <div className="space-y-3">
        <div className="h-8 w-40 animate-pulse bg-white/[0.04]" />
        <div className="aspect-square w-full max-w-[720px] animate-pulse bg-white/[0.03]" />
      </div>
    );
  }

  const start = timeParam === null ? null : Number(timeParam);
  return (
    <ReplayStage key={roundNo} data={data} rounds={rounds} yourTeam={yourTeam} tickrate={tickrate}
      startSeconds={start !== null && Number.isFinite(start) ? Math.max(0, start) : null}
      onTime={(seconds) => setTimeParam(String(seconds))}
      onRound={goRound} loading={loading} />
  );
}

function ReplayStage({ data, rounds, yourTeam, tickrate, startSeconds, onTime, onRound, loading }: StageProps & { loading: boolean }) {
  const [tick, setTick] = useState(() => (startSeconds === null
    ? data.round.freeze_end_tick ?? firstTick(data)
    : tickFromSeconds(data, startSeconds, tickrate)));
  const [playing, setPlaying] = useState(startSeconds === null);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const [follow, setFollow] = useState<string | null>(null);
  const [showZones, setShowZones] = useState(true);
  const [size, setSize] = useState(640);
  const boxRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const image = useRef<HTMLImageElement | null>(null);
  const drawRef = useRef<() => void>(() => {});
  const hits = useRef<{ label: string; x: number; y: number }[]>([]);
  const tickRef = useRef(tick);
  const mono = useRef("ui-monospace, monospace");

  useEffect(() => {
    tickRef.current = tick;
  }, [tick]);

  // ---------------------------------------------------------------- map image
  useEffect(() => {
    if (!data.map) return;
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.src = `${API_URL}${data.map.image}`;
    img.onload = () => {
      image.current = img;
      drawRef.current();
    };
    return () => {
      image.current = null;
    };
  }, [data.map]);

  // ---------------------------------------------------------------- canvas size
  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width ?? 0;
      if (width > 0) setSize(Math.round(width));
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  // ---------------------------------------------------------------- playback
  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    let previous = performance.now();
    const end = lastTick(data);
    const step = (now: number) => {
      const dt = Math.min(0.25, (now - previous) / 1000);
      previous = now;
      const next = tickRef.current + dt * speed * tickrate;
      if (next >= end) {
        tickRef.current = end;
        setTick(end);
        setPlaying(false);
        return;
      }
      tickRef.current = next;
      setTick(next);
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [playing, speed, tickrate, data]);

  const seek = useCallback((value: number) => {
    const clamped = Math.min(lastTick(data), Math.max(firstTick(data), value));
    tickRef.current = clamped;
    setTick(clamped);
    setPlaying(false);
    onTime(secondsFromTick(data, clamped, tickrate));
  }, [data, onTime, tickrate]);

  // keyboard: space / arrows
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(target.tagName)) return;
      if (event.code === "Space") {
        event.preventDefault();
        setPlaying((value) => !value);
      } else if (event.code === "ArrowLeft") {
        event.preventDefault();
        seek(tickRef.current - STEP_SECONDS * tickrate);
      } else if (event.code === "ArrowRight") {
        event.preventDefault();
        seek(tickRef.current + STEP_SECONDS * tickrate);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [seek, tickrate]);

  // ---------------------------------------------------------------- drawing
  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const payload = data;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    // canvas font strings cannot resolve CSS variables: read the real family once from the element
    const family = getComputedStyle(canvas).fontFamily;
    if (family) mono.current = family;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const pixels = Math.max(240, size);
    if (canvas.width !== Math.round(pixels * dpr)) {
      canvas.width = Math.round(pixels * dpr);
      canvas.height = Math.round(pixels * dpr);
    }
    canvas.style.width = `${pixels}px`;
    canvas.style.height = `${pixels}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, pixels, pixels);
    ctx.fillStyle = token("--color-paper-deep");
    ctx.fillRect(0, 0, pixels, pixels);
    const plan = payload.map;
    if (!plan) {
      ctx.fillStyle = token("--color-muted");
      ctx.font = `12px ${mono.current}`;
      ctx.fillText("No map plan for this map", 16, 24);
      hits.current = [];
      return;
    }
    if (image.current) {
      // the plan is a thin line drawing: lift it off the black floor and push its contrast, or
      // walls and site names disappear on a laptop screen at a glance
      ctx.save();
      ctx.filter = "contrast(1.25) brightness(1.15)";
      ctx.globalAlpha = 0.94;
      ctx.drawImage(image.current, 0, 0, pixels, pixels);
      ctx.restore();
    }
    const aliveHits: { label: string; x: number; y: number }[] = [];
    const at = (x: number, y: number) => toPixels(plan, { x, y }, pixels);
    const unit = pixelsPerUnit(plan, pixels);
    const tNow = tick;
    const names = new Map(payload.players.map((player) => [player.label, player]));

    // §C zone overlay: which team held each callout in the current 5 s bucket. The dots are
    // coloured by side, so the zones are too (the team is a/b, the side swaps at the half).
    if (showZones && payload.zones) {
      const owners = zoneOwnersAt(payload.zones, secondsAt(payload.round, tNow, tickrate));
      const radius = Math.max(14, unit * 520);
      ctx.font = `9px ${mono.current}`;
      ctx.textAlign = "center";
      for (const zone of payload.zones.zones) {
        const owner = owners[zone.name];
        if (!owner) continue;
        const side = zoneSide(owner, payload.round.ct_team);
        if (!side) continue;
        const tint = side === "CT" ? "--color-ct" : "--color-terror";
        const p = at(zone.x, zone.y);
        ctx.fillStyle = alpha(tint, 0.1);
        ctx.beginPath();
        ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = alpha(tint, 0.5);
        ctx.setLineDash([5, 5]);
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = alpha(tint, 0.95);
        ctx.fillText(zone.name, p.x, p.y + radius + 11);
      }
      ctx.textAlign = "start";
    }

    // fire: the real damage positions inside the burn
    for (const fire of payload.fires) {
      if (tNow < fire.start || tNow > fire.end) continue;
      ctx.fillStyle = alpha("--color-terror", 0.24);
      for (const [x, y] of fire.points) {
        const p = at(x, y);
        ctx.beginPath();
        ctx.arc(p.x, p.y, Math.max(3, unit * 90), 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // smokes: the sphere the visibility model uses (r = 144 units)
    for (const smoke of payload.smokes) {
      if (tNow < smoke.start || tNow > smoke.end) continue;
      const p = at(smoke.x, smoke.y);
      const radius = Math.max(6, smoke.r * unit);
      const gradient = ctx.createRadialGradient(p.x, p.y, radius * 0.15, p.x, p.y, radius);
      gradient.addColorStop(0, alpha("--color-ink", 0.46));
      gradient.addColorStop(1, alpha("--color-ink", 0.07));
      ctx.fillStyle = gradient;
      ctx.beginPath();
      ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
      ctx.fill();
    }

    // throw lines (approximate: thrower at the throw tick -> detonation)
    for (const thrown of payload.throws) {
      if (tNow < thrown.tick || tNow > thrown.tick + tickrate * 1.2) continue;
      const from = at(thrown.from[0], thrown.from[1]);
      const to = at(thrown.to[0], thrown.to[1]);
      ctx.strokeStyle = alpha("--color-ink", 0.3);
      ctx.setLineDash([3, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // flash / HE pops
    for (const pop of payload.pops) {
      const age = (tNow - pop.tick) / tickrate;
      if (age < -0.05 || age > 0.45) continue;
      const p = at(pop.x, pop.y);
      const radius = Math.max(4, unit * (pop.kind === "flash" ? 160 : 120) * (0.4 + age * 2));
      ctx.fillStyle = pop.kind === "flash"
        ? alpha("--color-ink", 0.5 * (1 - age / 0.45))
        : alpha("--color-terror", 0.5 * (1 - age / 0.45));
      ctx.beginPath();
      ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
      ctx.fill();
    }

    // bomb: the last state at or before now
    const bomb = [...payload.bomb].reverse().find((row) => row[0] <= tNow);
    if (bomb) {
      const p = at(bomb[1], bomb[2]);
      const planted = bomb[3] === 2;
      ctx.fillStyle = planted ? token("--color-warn") : token("--color-ink");
      ctx.strokeStyle = token("--color-paper");
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(p.x, p.y, planted ? 5 : 3.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      if (planted) {
        ctx.strokeStyle = alpha("--color-warn", 0.5);
        ctx.beginPath();
        ctx.arc(p.x, p.y, 9 + 3 * Math.sin(tNow / 6), 0, Math.PI * 2);
        ctx.stroke();
      }
    }

    // kill marks: a neutral X, the accent only for a recent kill and red only for a team kill
    for (const kill of payload.kills) {
      if (kill.x === null || kill.y === null || kill.tick > tNow) continue;
      const p = at(kill.x, kill.y);
      const recent = tNow - kill.tick < tickrate * 1.5;
      ctx.strokeStyle = kill.team_kill
        ? alpha("--color-bad", 0.95)
        : recent ? alpha("--color-ink", 0.9) : alpha("--color-ink", 0.42);
      ctx.lineWidth = recent ? 2 : 1.3;
      ctx.beginPath();
      ctx.moveTo(p.x - 4, p.y - 4);
      ctx.lineTo(p.x + 4, p.y + 4);
      ctx.moveTo(p.x + 4, p.y - 4);
      ctx.lineTo(p.x - 4, p.y + 4);
      ctx.stroke();
    }

    // players
    const ticks = payload.frames.ticks;
    for (const player of payload.frames.players) {
      if (!player.label) continue;
      const x = interpolate(sampleAt(ticks, player.x, tNow));
      const y = interpolate(sampleAt(ticks, player.y, tNow));
      if (x === null || y === null) continue;
      const yaw = sampleAt(ticks, player.yaw, tNow);
      const angle = interpolateAngle(yaw.value, yaw.next, yaw.fraction) ?? 0;
      const p = at(x, y);
      const isAlive = (interpolate(sampleAt(ticks, player.alive, tNow)) ?? 0) > 0.5;
      const isYou = follow === player.label;
      if (!isAlive) {
        ctx.strokeStyle = alpha("--color-ink", 0.4);
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(p.x - 5, p.y - 5);
        ctx.lineTo(p.x + 5, p.y + 5);
        ctx.moveTo(p.x + 5, p.y - 5);
        ctx.lineTo(p.x - 5, p.y + 5);
        ctx.stroke();
        continue;
      }
      const color = sideColor(player.team === payload.round.ct_team ? "CT" : "T");
      const radians = (angle * Math.PI) / 180;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.lineTo(p.x + Math.cos(radians) * 16, p.y - Math.sin(radians) * 16);
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(p.x, p.y, isYou ? 6.5 : 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = token("--color-paper");
      ctx.lineWidth = 1.5;
      ctx.stroke();
      if (isYou) {
        ctx.strokeStyle = alpha("--color-ink", 0.9);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 11, 0, Math.PI * 2);
        ctx.stroke();
      }
      if ((player.flags[sampleIndex(ticks, tNow)] ?? 0) & 8) {
        ctx.strokeStyle = alpha("--color-ink", 0.75);
        ctx.beginPath();
        ctx.arc(p.x, p.y, 9, 0, Math.PI * 2);
        ctx.stroke();
      }
      // the name, not the internal label: P1–P10 mean nothing to a player reading the map
      const shown = shortName(names.get(player.label) ?? { name: "", label: player.label });
      ctx.font = `600 10px ${mono.current}`;
      ctx.lineWidth = 3;
      ctx.strokeStyle = alpha("--color-paper-deep", 0.9);
      ctx.strokeText(shown, p.x + 7, p.y - 6);
      ctx.fillStyle = token("--color-ink");
      ctx.fillText(shown, p.x + 7, p.y - 6);
      aliveHits.push({ label: player.label, x: p.x, y: p.y });
    }
    hits.current = aliveHits;
  }, [data, follow, showZones, size, tick, tickrate]);

  useEffect(() => {
    drawRef.current = draw;
    draw();
  }, [draw]);

  const { round } = data;
  const from = firstTick(data);
  const to = lastTick(data);
  const progress = to > from ? ((tick - from) / (to - from)) * 100 : 0;
  const seconds = secondsAt(round, tick, tickrate);
  const teamNameOf = (team: "a" | "b" | null) => (team === "a" ? "Team A" : team === "b" ? "Team B" : "–");
  const firstRound = rounds[0]?.round_no ?? round.round_no;
  const lastRound = rounds[rounds.length - 1]?.round_no ?? round.round_no;
  const feed = [...data.kills].reverse();
  const playersByLabel = new Map(data.players.map((player) => [player.label, player]));
  const nameOf = (label: string | null) => {
    if (!label) return "?";
    const player = playersByLabel.get(label);
    return player ? feedName(player) : label;
  };
  const markerPercent = (marker: number) => (to > from ? ((marker - from) / (to - from)) * 100 : 0);
  const roundMeta = rounds.find((row) => row.round_no === round.round_no);

  return (
    <div className="grid gap-stack lg:grid-cols-[minmax(0,1fr)_260px]">
      <div className="min-w-0">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-baseline gap-3">
              <span className="num text-display-sm leading-none text-ink">{round.round_no}</span>
              <span className="text-body text-muted">
                {round.winner_side ? `${round.winner_side} won` : "round"}
                {round.plant_site ? ` · site ${round.plant_site}` : ""}
                {round.winner_team ? ` · ${teamNameOf(round.winner_team)}` : ""}
              </span>
            </div>
            <p className="mt-1 text-caption text-dim">
              {yourTeam ? `${sideOf(roundMeta, yourTeam) ?? "–"} side for your team` : "sides: Team A / Team B"}
              {" · "}
              <span className="num text-muted">{clock(seconds)}</span> into the round
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button type="button" className="btn-line !px-2.5 !py-1.5 text-caption"
              onClick={() => onRound(round.round_no - 1)} disabled={round.round_no <= firstRound}
              aria-label="Previous round">
              <ChevronLeft size={14} />
            </button>
            <button type="button" className="btn-primary !px-3 !py-1.5 !text-caption"
              onClick={() => setPlaying((value) => !value)}
              aria-label={playing ? "Pause" : "Play"}>
              {playing ? <Pause size={13} /> : <Play size={13} />}
            </button>
            <button type="button" className="btn-line !px-2.5 !py-1.5 text-caption"
              onClick={() => onRound(round.round_no + 1)}
              disabled={round.round_no >= lastRound}
              aria-label="Next round">
              <ChevronRight size={14} />
            </button>
            <div className="flex items-center border border-line">
              {SPEEDS.map((value) => (
                <button key={value} type="button" onClick={() => setSpeed(value)}
                  aria-pressed={speed === value}
                  className={`num px-2 py-1 text-caption ${speed === value ? "bg-white/[0.08] text-ink" : "text-dim hover:text-ink"}`}>
                  {value}×
                </button>
              ))}
            </div>
            <button type="button" onClick={() => setShowZones((value) => !value)}
              aria-pressed={showZones}
              className={`btn-line !px-2.5 !py-1.5 text-caption ${showZones ? "!border-line-strong !text-ink" : "!text-dim"}`}>
              Zones
            </button>
          </div>
        </div>

        <div ref={boxRef} className="relative mt-3 w-full max-w-[900px]">
          <canvas ref={canvasRef} className="num block w-full max-w-full cursor-crosshair border border-line"
            aria-label={`Top-down replay of round ${round.round_no}`}
            onClick={(event) => {
              const rect = event.currentTarget.getBoundingClientRect();
              const scale = rect.width > 0 ? size / rect.width : 1;
              const x = (event.clientX - rect.left) * scale;
              const y = (event.clientY - rect.top) * scale;
              const hit = hits.current.find((row) => Math.hypot(row.x - x, row.y - y) < 14);
              setFollow(hit ? (follow === hit.label ? null : hit.label) : null);
            }} />
          {loading ? (
            <div className="absolute inset-0 flex items-center justify-center bg-paper/60 text-caption text-muted">
              loading round…
            </div>
          ) : null}
        </div>

        <div className="mt-3 max-w-[900px]">
          <div className="relative h-8">
            <div className="absolute inset-x-0 top-3 h-[2px] bg-white/[0.08]" />
            <div className="absolute top-3 h-[2px] bg-signal" style={{ width: `${progress}%` }} />
            {data.kills.map((kill) => (
              <span key={`k${kill.tick}`} className="absolute top-[7px] h-3 w-px bg-ink/55"
                style={{ left: `${markerPercent(kill.tick)}%` }} title="kill" />
            ))}
            {round.plant_tick ? (
              <span className="absolute top-[5px] h-4 w-[2px] bg-warn"
                style={{ left: `${markerPercent(round.plant_tick)}%` }} title="plant" />
            ) : null}
            {round.defuse_tick ? (
              <span className="absolute top-[5px] h-4 w-[2px] bg-good"
                style={{ left: `${markerPercent(round.defuse_tick)}%` }} title="defuse" />
            ) : null}
            <input type="range" min={from} max={to} step={1} value={Math.round(tick)}
              onChange={(event) => seek(Number(event.target.value))}
              aria-label="Round timeline"
              className="absolute inset-x-0 top-0 h-8 w-full cursor-pointer appearance-none bg-transparent" />
          </div>
          <div className="flex justify-between text-micro text-dim">
            <span>freeze</span>
            <span className="num">{clock(seconds)}</span>
            <span className="num">{clock(secondsAt(round, to, tickrate))}</span>
          </div>
        </div>

        <div className="mt-5 max-w-[900px]">
          <div className="flex gap-[3px] overflow-x-auto pb-1 no-scrollbar" aria-label="Rounds">
            {rounds.map((item) => {
              const itemSide = sideOf(item, yourTeam);
              const won = yourTeam ? item.winner_team === yourTeam : null;
              const active = item.round_no === round.round_no;
              return (
                <button key={item.round_no} type="button"
                  onClick={() => onRound(item.round_no)}
                  aria-pressed={active}
                  title={`Round ${item.round_no}${won === null ? "" : won ? " · won" : " · lost"}`}
                  className="num flex h-9 w-9 shrink-0 flex-col items-center justify-center text-micro"
                  style={{
                    background: won === true ? alpha("--color-good", 0.14)
                      : won === false ? alpha("--color-bad", 0.12) : alpha("--color-ink", 0.04),
                    outline: active ? "1px solid var(--color-signal)" : "1px solid transparent",
                    color: active ? "var(--color-ink)" : "var(--color-muted)",
                  }}>
                  {item.round_no}
                  {itemSide ? <span className="text-micro" style={{ color: sideColor(itemSide) }}>{itemSide}</span> : null}
                </button>
              );
            })}
          </div>
        </div>

        <p className="mt-3 max-w-[900px] text-caption text-dim">
          space play/pause · ← → {STEP_SECONDS} s · click a player to follow · utility and throw lines
          are our own reconstruction from the demo, not the game&apos;s overlay.
        </p>
        {showZones ? (
          <p className="mt-1 max-w-[900px] text-caption text-dim">
            Zone control in 5 s buckets, shown from the end of each bucket:{" "}
            <span style={{ color: token("--color-ct") }}>CT</span> and{" "}
            <span style={{ color: token("--color-terror") }}>T</span> in the round&apos;s sides — a
            callout belongs to the team with more alive players in it; a tie is left blank.
          </p>
        ) : null}
      </div>

      <aside className="min-w-0">
        <div className="border-t border-line pt-3">
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-body text-ink">
              Players
              {round.ct_team ? (
                <span className="ml-2 text-micro font-normal text-dim">{teamNameOf(round.ct_team)} CT</span>
              ) : null}
            </h3>
            <span className="text-micro text-dim">HP / armor</span>
          </div>
          <ul className="mt-2 space-y-1">
            {[...data.players]
              // same order as the scoreboard: team, then the player number, so P10 stays last
              .sort((a, b) => (a.team === b.team
                ? Number(a.label.replace(/\D/g, "")) - Number(b.label.replace(/\D/g, ""))
                : a.team === "a" ? -1 : 1))
              .map((player) => {
              const frame = data.frames.players.find((row) => row.label === player.label);
              if (!frame) return null;
              const index = sampleIndex(data.frames.ticks, tick);
              const isAlive = (frame.alive[index] ?? 0) > 0;
              const hp = frame.hp[index] ?? 0;
              const armor = frame.armor[index] ?? 0;
              const weapon = weaponLabel(weaponName(data.weapons, frame.weapon[index] ?? 0));
              const side = player.team === round.ct_team ? "CT" : "T";
              const flags = frame.flags[index] ?? 0;
              return (
                <li key={player.label}>
                  <button type="button" onClick={() => setFollow(follow === player.label ? null : player.label)}
                    aria-pressed={follow === player.label}
                    aria-label={`${player.name}, ${isAlive ? `${hp} health, ${armor} armor` : "dead"}`}
                    className={`grid w-full grid-cols-[26px_minmax(0,1fr)_auto] items-center gap-2 px-1 py-1 text-left transition-colors hover:bg-white/[0.05] ${follow === player.label ? "bg-white/[0.05]" : ""}`}>
                    <span className="num text-micro" style={{ color: sideColor(side) }}>{player.label}</span>
                    <span className={`truncate text-caption ${isAlive ? "text-ink" : "text-dim line-through"}`}>
                      {player.name}
                      {flags & 8 ? <span className="ml-1 text-micro text-muted">blind</span> : null}
                      {flags & 16 ? <span className="ml-1 text-micro text-warn">C4</span> : null}
                      {flags & 4 ? <span className="ml-1 text-micro text-good">defusing</span> : null}
                    </span>
                    {/* every row uses the same HP/armor shape, dead or alive */}
                    <span className={`num text-right text-micro ${isAlive ? "text-muted" : "text-dim"}`}>
                      {hp}/{armor}
                    </span>
                    {weapon && isAlive ? (
                      <span className="col-start-2 col-end-4 truncate text-micro text-dim">{weapon}</span>
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

        <div className="mt-5 border-t border-line pt-3">
          <h3 className="text-body text-ink">Kill feed</h3>
          {feed.length === 0 ? (
            <p className="mt-2 text-caption text-dim">No kills in this round.</p>
          ) : (
            <ul className="mt-2 space-y-1.5">
              {feed.map((kill) => (
                <li key={`${kill.tick}-${kill.victim}`}>
                  <button type="button" onClick={() => seek(kill.tick)}
                    className={`grid w-full grid-cols-[34px_minmax(0,1fr)] items-baseline gap-2 text-left text-caption transition-colors hover:text-ink ${kill.tick > tick ? "text-dim" : "text-muted"}`}>
                    <span className="num text-micro text-dim">{clock(secondsAt(round, kill.tick, tickrate))}</span>
                    <span className="truncate">
                      <span className="text-ink">{nameOf(kill.attacker)}</span>
                      <span className="text-dim"> {weaponLabel(kill.weapon ?? "")} </span>
                      <span className={kill.team_kill ? "text-bad" : "text-ink"}>{nameOf(kill.victim)}</span>
                      {kill.headshot ? <span className="text-dim"> · hs</span> : null}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>
    </div>
  );
}
