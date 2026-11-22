"use client";

import { ChevronLeft, ChevronRight, Copy, Pause, Play, Settings2, ZoomIn } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, ApiError } from "@/lib/api";
import { API_URL } from "@/lib/env";
import {
  clock, firstTick, interpolate, interpolateAngle, lastTick, pixelsPerUnit, sampleAt, secondsAt,
  secondsFromTick, tickFromSeconds, toPixels, weaponName, zoneOwnersAt, zoneSide,
} from "@/lib/replay";
import { alpha, token } from "@/lib/theme";
import { useTeamLabel } from "@/components/team-names";
import type { ReplayResponse, ReplayPlayer, Round, WpResponse } from "@/lib/types";
import { weaponIcon, weaponName as weaponText } from "@/lib/weapon-icons";
import { useQueryParam } from "@/lib/use-query";

const STEP_SECONDS = 5;
const SPEEDS = [0.25, 0.5, 1, 2, 4, 8] as const;
/** Maps whose radar has two levels: the level toggle dims the players on the other one. */
const LEVEL_MAPS = new Set(["de_nuke", "de_vertigo", "de_train"]);
const FLAG = { ducking: 1, scoped: 2, defusing: 4, blind: 8, bomb: 16, helmet: 32, defuser: 64,
  airborne: 128, spotted: 256 } as const;

/** A player's name as it fits on the map: the first word, cut to 10 characters. Redacted players
 * arrive as "Player N" (identical for everyone), so they keep their unmistakable label instead. */
export function shortName(player: Pick<ReplayPlayer, "name" | "label">): string {
  const name = player.name?.trim() ?? "";
  if (!name || /^Player(\s*\d+)?$/i.test(name)) return player.label ?? "";
  const first = name.split(/\s+/)[0] ?? name;
  const chars = [...first];
  return chars.length <= 10 ? first : `${chars.slice(0, 9).join("")}…`;
}

/** The name shown in the kill feed: a redacted player keeps the label, because the API names
 * them "Player N" where N is the order in the kills table, not their map label. */
export function feedName(player: Pick<ReplayPlayer, "name" | "label" | "redacted">): string {
  return player.redacted ? player.label ?? "" : player.name;
}

type Props = {
  matchId: string;
  rounds: Round[];
  yourTeam: "a" | "b" | null;
  tickrate: number;
  /** Opens the coach drawer with a question about the round (the tab bar owns the drawer). */
  onAsk?: (roundNo: number) => void;
  /**
   * Team voice comms (replay-standard §4 "Optional", not built yet): one audio file per map plus
   * the sync offset between the audio clock and the demo tick (e.g. round 1 freeze-time end). The
   * playback loop only needs to set `audio.currentTime = offsetS + seconds` on seek/speed changes;
   * nothing is fetched until a caller passes this in.
   */
  audio?: { url: string; offsetS: number };
};

type StageProps = {
  data: ReplayResponse;
  rounds: Round[];
  yourTeam: "a" | "b" | null;
  tickrate: number;
  /** `?t=` of the deep link, or null when the page arrived without one (then: play). */
  startSeconds: number | null;
  wp: WpResponse | null;
  onTime: (seconds: number) => void;
  onRound: (roundNo: number) => void;
  onAsk: (round: number) => void;
};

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

function money(value: number | null | undefined): string {
  return typeof value === "number" ? `$${value.toLocaleString("en-US")}` : "–";
}

/**
 * The 2D replay tab (replay-standard P1): the map is the hero, a team panel on each side, a round
 * clock over the map, the kill feed with our own kill icons, a round strip and a playback bar with
 * the event ticks. Hotkeys and the deep link (`?round=N&t=SS`) follow `docs/design/replay-standard.md`.
 * The loader stays here; the stage is keyed by round so its playback state resets without an
 * effect that writes state.
 */
export function ReplayView({ matchId, rounds, yourTeam, tickrate, onAsk }: Props) {
  const [roundParam, setRoundParam] = useQueryParam("round", { push: true });
  const [timeParam, setTimeParam] = useQueryParam("t");
  const [data, setData] = useState<ReplayResponse | null>(null);
  const [wp, setWp] = useState<WpResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const cache = useRef(new Map<number, ReplayResponse>());

  const firstRound = rounds[0]?.round_no ?? 1;
  const roundNo = Math.min(
    rounds[rounds.length - 1]?.round_no ?? firstRound,
    Math.max(firstRound, Number(roundParam ?? firstRound) || firstRound),
  );

  useEffect(() => {
    api<WpResponse>(`/matches/${matchId}/wp`).then(setWp).catch(() => setWp(null));
  }, [matchId]);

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
    const clamped = Math.min(high, Math.max(low, next));
    setTimeParam(null);
    // re-selecting the round already on screen must not clear the payload: the fetch effect only
    // depends on roundNo, so clearing it would leave the skeleton forever (review R214)
    if (clamped === roundNo) return;
    setData(null);
    setRoundParam(String(clamped));
  }, [rounds, roundNo, setRoundParam, setTimeParam]);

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
      wp={wp}
      startSeconds={start !== null && Number.isFinite(start) ? Math.max(0, start) : null}
      onTime={(seconds) => setTimeParam(String(seconds))}
      onRound={goRound}
      onAsk={(roundNumber) => onAsk?.(roundNumber)}
      loading={loading} />
  );
}

type TeamLabel = (team: string | null | undefined) => string;

function TeamPanel({ team, side, data, tick, kills, follow, onFollow, label, scores, winProbability }: {
  team: "a" | "b";
  side: "CT" | "T";
  data: ReplayResponse;
  tick: number;
  kills: ReplayResponse["kills"];
  follow: string | null;
  onFollow: (label: string | null) => void;
  label: TeamLabel;
  scores: { a: number; b: number };
  winProbability: number | null;
}) {
  const index = sampleIndex(data.frames.ticks, tick);
  const players = data.players
    .filter((player) => player.team === team)
    .sort((left, right) => Number(left.label.replace(/\D/g, "")) - Number(right.label.replace(/\D/g, "")));
  const color = sideColor(side);
  return (
    <aside className="min-w-0">
      <div className="flex items-baseline justify-between gap-2 border-b border-line pb-1.5">
        <p className="flex items-baseline gap-1.5 text-caption">
          <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: color }} aria-hidden />
          <span className="text-ink">{label(team)}</span>
          <span className="text-micro text-dim">{side}</span>
        </p>
        <p className="flex items-baseline gap-1.5">
          <span className="tag" title="live win probability from our WP model">
            {winProbability === null ? "–" : `${winProbability}%`}
          </span>
          <span className="num text-caption text-ink">{team === "a" ? scores.a : scores.b}</span>
        </p>
      </div>
      <ul className="mt-1.5 space-y-1">
        {players.map((player) => {
          const frame = data.frames.players.find((row) => row.label === player.label);
          if (!frame) return null;
          const alive = (frame.alive[index] ?? 0) > 0;
          const hp = frame.hp[index] ?? 0;
          const armor = frame.armor[index] ?? 0;
          const flags = frame.flags[index] ?? 0;
          const weapon = weaponName(data.weapons, frame.weapon[index] ?? 0);
          const icon = weaponIcon(weapon);
          const killer = [...kills].reverse().find((kill) => kill.victim === player.label
            && kill.tick <= tick);
          const killerIcon = killer?.weapon ? weaponIcon(killer.weapon) : null;
          const active = follow === player.label;
          return (
            <li key={player.label}>
              <button type="button" onClick={() => onFollow(active ? null : player.label)}
                aria-pressed={active}
                aria-label={`${player.name}, ${alive ? `${hp} health, ${armor} armor` : "dead"}`}
                title={`${player.name} · ${alive ? `${hp} HP` : "dead"} · ${weaponText(weapon)} · ${money(frame.money?.[index])}`}
                className={`w-full px-1 py-0.5 text-left transition-colors hover:bg-white/[0.05] ${active ? "bg-white/[0.05]" : ""} ${alive ? "" : "opacity-45"}`}>
                <span className="flex items-baseline justify-between gap-1.5">
                  <span className="flex min-w-0 items-baseline gap-1.5">
                    <span className="inline-block h-2 w-2 shrink-0 rounded-full"
                      style={{ background: color }} aria-hidden />
                    <span className={`truncate text-caption ${alive ? "text-ink" : "text-dim line-through"}`}>
                      {player.name}
                    </span>
                  </span>
                  <span className="num shrink-0 text-micro text-muted">
                    {alive ? money(frame.money?.[index]) : ""}
                  </span>
                </span>
                <span className="mt-0.5 flex items-center gap-1.5 pl-3.5 text-micro text-dim">
                  {alive ? (
                    <>
                      <span className="num">{hp}</span>
                      <span className="num">+{armor}</span>
                      {flags & FLAG.helmet ? <span title="helmet">◈</span> : null}
                      {icon ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={icon} alt={weaponText(weapon)} className="h-3.5 w-6 object-contain opacity-90" />
                      ) : <span>{weaponText(weapon)}</span>}
                      {[["flash", "flashbang"], ["smoke", "smokegrenade"], ["he", "hegrenade"],
                        ["molly", "molotov"]].map(([key, file]) => {
                        const count = Number((frame[key as "flash" | "smoke" | "he" | "molly"] ?? [])[index] ?? 0);
                        return count > 0 ? (
                          <span key={key} className="flex items-center gap-0.5">
                            {/* eslint-disable-next-line @next/next/no-img-element */}
                            <img src={`/killicons/${file}.svg`} alt={key} className="h-3 w-3 opacity-80" />
                            <span className="num">{count}</span>
                          </span>
                        ) : null;
                      })}
                      {flags & FLAG.defuser ? <span title="defuse kit">kit</span> : null}
                      {flags & FLAG.bomb ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src="/killicons/c4.svg" alt="C4" className="h-3 w-3" />
                      ) : null}
                      {flags & FLAG.blind ? <span className="text-ink" title="blind">◉</span> : null}
                    </>
                  ) : (
                    <>
                      {killerIcon ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={killerIcon} alt={weaponText(killer?.weapon)} className="h-3.5 w-6 object-contain opacity-80" />
                      ) : null}
                      {killer ? <span className="truncate">by {killer.attacker ?? "?"}</span> : null}
                    </>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </aside>
  );
}

function ReplayStage({ data, rounds, yourTeam, tickrate, startSeconds, wp, onTime, onRound, onAsk, loading }: StageProps & { loading: boolean }) {
  const [tick, setTick] = useState(() => (startSeconds === null
    ? data.round.freeze_end_tick ?? firstTick(data)
    : tickFromSeconds(data, startSeconds, tickrate)));
  const [playing, setPlaying] = useState(startSeconds === null);
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1);
  const [follow, setFollow] = useState<string | null>(null);
  const [showZones, setShowZones] = useState(true);
  const [level, setLevel] = useState<"all" | "upper" | "lower">("all");
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [hover, setHover] = useState<{ label: string; x: number; y: number } | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [size, setSize] = useState(640);
  const boxRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  // zoom with the wheel without scrolling the page: React's onWheel is passive in Chrome, so the
  // listener has to be attached natively with { passive: false } (review R217)
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      setZoom((current) => {
        const next = Math.max(1, Math.min(4, current * (event.deltaY < 0 ? 1.15 : 0.87)));
        if (next === 1) setPan({ x: 0, y: 0 });
        return next;
      });
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, []);
  const image = useRef<HTMLImageElement | null>(null);
  const icons = useRef(new Map<string, HTMLImageElement>());
  const drawRef = useRef<() => void>(() => {});
  const hits = useRef<{ label: string; x: number; y: number }[]>([]);
  const tickRef = useRef(tick);
  const mono = useRef("ui-monospace, monospace");
  const drag = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null);
  const dragged = useRef(0);
  const teamLabel = useTeamLabel();

  useEffect(() => {
    tickRef.current = tick;
  }, [tick]);

  // ---------------------------------------------------------------- map image + weapon icons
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

  useEffect(() => {
    if (!data.map) return;
    const wanted = new Set<string>();
    for (const range of [data.frames.players]) {
      for (const player of range) for (const id of player.weapon) {
        const name = weaponName(data.weapons, id);
        const url = weaponIcon(name);
        if (url) wanted.add(url);
      }
    }
    for (const url of wanted) {
      if (icons.current.has(url)) continue;
      const img = new Image();
      // the kill icons are served by the web app itself (`public/killicons/`), not by the API
      img.src = url;
      img.onload = () => drawRef.current();
      icons.current.set(url, img);
    }
  }, [data]);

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

  const copySetpos = useCallback(() => {
    const hovered = hover?.label ?? follow;
    if (!hovered) return;
    const index = sampleIndex(data.frames.ticks, tickRef.current);
    const frame = data.frames.players.find((row) => row.label === hovered);
    if (!frame?.x[index]) return;
    const text = `setpos ${frame.x[index]?.toFixed(2)} ${frame.y[index]?.toFixed(2)} ${(frame.z?.[index] ?? 0).toFixed(2)}; setang ${frame.pitch?.[index] ?? 0} ${frame.yaw[index] ?? 0} 0`;
    navigator.clipboard?.writeText(text).then(() => {
      setCopied(hovered);
      window.setTimeout(() => setCopied(null), 1500);
    }).catch(() => undefined);
  }, [data, follow, hover]);

  // keyboard: replay-standard §3
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      // never steal a key from a form field, a button/link (Space activates it) or a modifier
      // shortcut of the browser (review R215)
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (target && (target.closest("input, textarea, select, button, a, [contenteditable=true]"))) return;
      switch (event.code) {
        case "Space":
          event.preventDefault();
          setPlaying((value) => !value);
          break;
        case "ArrowLeft":
          event.preventDefault();
          seek(tickRef.current - STEP_SECONDS * tickrate);
          break;
        case "ArrowRight":
          event.preventDefault();
          seek(tickRef.current + STEP_SECONDS * tickrate);
          break;
        case "ArrowUp":
        case "BracketLeft":
          event.preventDefault();
          onRound(data.round.round_no - 1);
          break;
        case "ArrowDown":
        case "BracketRight":
          event.preventDefault();
          onRound(data.round.round_no + 1);
          break;
        case "Equal":
        case "NumpadAdd":
          event.preventDefault();
          setSpeed((value) => SPEEDS[Math.min(SPEEDS.length - 1, SPEEDS.indexOf(value) + 1)]);
          break;
        case "Minus":
        case "NumpadSubtract":
          event.preventDefault();
          setSpeed((value) => SPEEDS[Math.max(0, SPEEDS.indexOf(value) - 1)]);
          break;
        case "KeyL":
          if (LEVEL_MAPS.has(data.map?.map ?? "")) {
            setLevel((value) => (value === "upper" ? "lower" : value === "lower" ? "all" : "upper"));
          }
          break;
        case "KeyC":
          event.preventDefault();
          copySetpos();
          break;
        case "KeyZ":
          setZoom(1);
          setPan({ x: 0, y: 0 });
          break;
        default:
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [copySetpos, data, onRound, seek, tickrate]);

  // level split: two Z clusters (1D k-means) separate the two floors. A median would put players
  // on ramps / stairs on the wrong side (review R218); when the clusters are closer than 120
  // units there is no real second floor and the toggle does nothing.
  const levelSplit = useMemo(() => {
    const values: number[] = [];
    for (const player of data.frames.players) {
      for (const value of player.z ?? []) if (typeof value === "number") values.push(value);
    }
    if (values.length < 2) return null;
    let low = Math.min(...values);
    let high = Math.max(...values);
    for (let step = 0; step < 20; step += 1) {
      const lowGroup = values.filter((value) => Math.abs(value - low) <= Math.abs(value - high));
      const highGroup = values.filter((value) => Math.abs(value - low) > Math.abs(value - high));
      if (!lowGroup.length || !highGroup.length) break;
      const lowMean = lowGroup.reduce((sum, value) => sum + value, 0) / lowGroup.length;
      const highMean = highGroup.reduce((sum, value) => sum + value, 0) / highGroup.length;
      if (Math.abs(lowMean - low) < 0.5 && Math.abs(highMean - high) < 0.5) break;
      low = lowMean;
      high = highMean;
    }
    return high - low >= 120 ? (low + high) / 2 : null;
  }, [data.frames]);

  // ---------------------------------------------------------------- drawing
  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const payload = data;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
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
    const centre = pixels / 2;
    const view = (point: { x: number; y: number }) => {
      const base = toPixels(plan, point, pixels);
      return {
        x: (base.x - centre) * zoom + centre + pan.x,
        y: (base.y - centre) * zoom + centre + pan.y,
      };
    };
    if (image.current) {
      ctx.save();
      ctx.filter = "contrast(1.25) brightness(1.15)";
      ctx.globalAlpha = 0.94;
      ctx.translate(centre + pan.x, centre + pan.y);
      ctx.scale(zoom, zoom);
      ctx.translate(-centre, -centre);
      ctx.drawImage(image.current, 0, 0, pixels, pixels);
      ctx.restore();
    }
    const aliveHits: { label: string; x: number; y: number }[] = [];
    const unit = pixelsPerUnit(plan, pixels) * zoom;
    const tNow = tick;
    const names = new Map(payload.players.map((player) => [player.label, player]));
    const sideOfTeam = (team: string | null) => (team === payload.round.ct_team ? "CT" : "T");

    // §C zone overlay: which team held each callout in the current 5 s bucket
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
        const p = view({ x: zone.x, y: zone.y });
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
        const p = view({ x, y });
        ctx.beginPath();
        ctx.arc(p.x, p.y, Math.max(3, unit * 90), 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // smokes: the sphere the visibility model uses (r = 144 units)
    for (const smoke of payload.smokes) {
      if (tNow < smoke.start || tNow > smoke.end) continue;
      const p = view({ x: smoke.x, y: smoke.y });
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
      const from = view({ x: thrown.from[0], y: thrown.from[1] });
      const to = view({ x: thrown.to[0], y: thrown.to[1] });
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
      const p = view({ x: pop.x, y: pop.y });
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
      const p = view({ x: bomb[1], y: bomb[2] });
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
      const p = view({ x: kill.x, y: kill.y });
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

    // a shot line attacker -> victim for about a second after the kill
    for (const kill of payload.kills) {
      const age = (tNow - kill.tick) / tickrate;
      if (age < 0 || age > 1) continue;
      const attacker = payload.frames.players.find((row) => row.label === kill.attacker);
      if (!attacker) continue;
      const ticks = payload.frames.ticks;
      const x = interpolate(sampleAt(ticks, attacker.x, tNow));
      const y = interpolate(sampleAt(ticks, attacker.y, tNow));
      if (x === null || y === null || kill.x === null || kill.y === null) continue;
      const from = view({ x, y });
      const to = view({ x: kill.x, y: kill.y });
      ctx.strokeStyle = alpha("--color-ink", 0.5 * (1 - age));
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
    }

    // players
    const ticks = payload.frames.ticks;
    for (const player of payload.frames.players) {
      if (!player.label) continue;
      const x = interpolate(sampleAt(ticks, player.x, tNow));
      const y = interpolate(sampleAt(ticks, player.y, tNow));
      if (x === null || y === null) continue;
      const z = interpolate(sampleAt(ticks, player.z ?? [], tNow));
      const yaw = sampleAt(ticks, player.yaw, tNow);
      const angle = interpolateAngle(yaw.value, yaw.next, yaw.fraction) ?? 0;
      const p = view({ x, y });
      const index = sampleIndex(ticks, tNow);
      const isAlive = (interpolate(sampleAt(ticks, player.alive, tNow)) ?? 0) > 0.5;
      const isYou = follow === player.label;
      const flags = player.flags[index] ?? 0;
      // level dimming for the two-storey maps
      const otherLevel = level !== "all" && levelSplit !== null && typeof z === "number"
        && ((level === "upper" && z < levelSplit) || (level === "lower" && z >= levelSplit));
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
      ctx.save();
      if (otherLevel) ctx.globalAlpha = 0.25;
      const color = sideColor(sideOfTeam(player.team));
      // view cone
      const radians = (angle * Math.PI) / 180;
      const spread = 0.42;
      const reach = 26;
      ctx.fillStyle = alpha(player.team === payload.round.ct_team ? "--color-ct" : "--color-terror", 0.18);
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.arc(p.x, p.y, reach, -radians - spread, -radians + spread);
      ctx.closePath();
      ctx.fill();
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
      // the active weapon icon next to the dot (replay-standard §2)
      const iconUrl = weaponIcon(weaponName(payload.weapons, player.weapon[index] ?? 0));
      const img = iconUrl ? icons.current.get(iconUrl) : null;
      if (img?.complete && img.naturalWidth) {
        ctx.drawImage(img, p.x + 7, p.y - 14, 18, 9);
      }
      if (isYou) {
        ctx.strokeStyle = alpha("--color-ink", 0.9);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 11, 0, Math.PI * 2);
        ctx.stroke();
      }
      if (flags & FLAG.blind) {
        ctx.strokeStyle = alpha("--color-ink", 0.8);
        ctx.beginPath();
        ctx.arc(p.x, p.y, 9, 0, Math.PI * 2);
        ctx.stroke();
      }
      if (flags & FLAG.defusing) {
        ctx.strokeStyle = alpha("--color-good", 0.9);
        ctx.beginPath();
        ctx.arc(p.x, p.y, 12, -Math.PI / 2, Math.PI / 2);
        ctx.stroke();
      }
      if (flags & FLAG.bomb) {
        ctx.fillStyle = token("--color-warn");
        ctx.beginPath();
        ctx.arc(p.x - 9, p.y - 9, 2.5, 0, Math.PI * 2);
        ctx.fill();
      }
      // the name, not the internal label: P1–P10 mean nothing to a player reading the map
      const shown = shortName(names.get(player.label) ?? { name: "", label: player.label });
      ctx.font = `600 10px ${mono.current}`;
      ctx.lineWidth = 3;
      ctx.strokeStyle = alpha("--color-paper-deep", 0.9);
      ctx.strokeText(shown, p.x + 7, p.y - 6);
      ctx.fillStyle = token("--color-ink");
      ctx.fillText(shown, p.x + 7, p.y - 6);
      ctx.restore();
      aliveHits.push({ label: player.label, x: p.x, y: p.y });
    }
    hits.current = aliveHits;
  }, [data, follow, level, levelSplit, pan, showZones, size, tick, tickrate, zoom]);

  useEffect(() => {
    drawRef.current = draw;
    draw();
  }, [draw]);

  const { round } = data;
  const from = firstTick(data);
  const to = lastTick(data);
  const progress = to > from ? ((tick - from) / (to - from)) * 100 : 0;
  const seconds = secondsAt(round, tick, tickrate);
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
  const scores: { a: number; b: number } = rounds.reduce((total, item) => {
    const decided = item.round_no < round.round_no
      || (item.round_no === round.round_no && tick >= (round.end_tick ?? to));
    if (!decided || !item.winner_team) return total;
    return { ...total, [item.winner_team]: total[item.winner_team] + 1 };
  }, { a: 0, b: 0 });
  // round clock: the time left in a 1:55 competitive round, or the C4 countdown once planted
  const roundEnd = round.end_tick ?? to;
  const roundLength = Math.round(115 * tickrate);
  const planted = round.plant_tick !== null && tick >= round.plant_tick;
  const clockSeconds = planted
    ? Math.max(0, Math.min(roundEnd, (round.plant_tick ?? 0) + 40 * tickrate) - tick) / tickrate
    : Math.max(0, Math.min(roundEnd, (round.freeze_end_tick ?? from) + roundLength) - tick)
      / tickrate;
  const ctTeam: "a" | "b" = round.ct_team === "a" ? "a" : "b";
  const tTeam: "a" | "b" = ctTeam === "a" ? "b" : "a";
  // the WP of the team on T at this moment: the wp payload stores P(T wins)
  const wpPoint = wp?.points.filter((point) => point.round_no === round.round_no && point.tick <= tick)
    .at(-1) ?? null;
  const wpFor = (team: "a" | "b") => {
    if (!wpPoint) return null;
    const value = tTeam === team ? wpPoint.wp : 1 - wpPoint.wp;
    return Math.round(value * 100);
  };
  const halfSplit = rounds.findIndex((item, index) => index > 0
    && item.ct_team !== rounds[0]?.ct_team);

  return (
    <div>
      <div className="grid gap-3 lg:grid-cols-[190px_minmax(0,1fr)_190px] lg:items-start">
        <div className="order-2 lg:order-1">
          <TeamPanel team={tTeam} side="T" data={data} tick={tick}
            kills={data.kills} follow={follow} onFollow={setFollow}
            label={teamLabel} scores={scores} winProbability={wpFor(tTeam)} />
        </div>

        <div className="order-1 min-w-0 lg:order-2">
          <div ref={boxRef} className="relative mx-auto w-full" style={{ maxWidth: "min(100%, 62vh)" }}>
            <canvas ref={canvasRef} className="num block w-full cursor-crosshair border border-line"
              aria-label={`Top-down replay of round ${round.round_no}`}
              onMouseMove={(event) => {
                const rect = event.currentTarget.getBoundingClientRect();
                const scale = rect.width > 0 ? size / rect.width : 1;
                const x = (event.clientX - rect.left) * scale;
                const y = (event.clientY - rect.top) * scale;
                const hit = hits.current.find((row) => Math.hypot(row.x - x, row.y - y) < 14);
                setHover(hit ? { label: hit.label, x: event.clientX - rect.left, y: event.clientY - rect.top } : null);
                if (drag.current) {
                  const dx = event.clientX - drag.current.x;
                  const dy = event.clientY - drag.current.y;
                  dragged.current = Math.max(dragged.current, Math.hypot(dx, dy));
                  setPan({ x: drag.current.panX + dx, y: drag.current.panY + dy });
                }
              }}
              onMouseDown={(event) => {
                drag.current = { x: event.clientX, y: event.clientY, panX: pan.x, panY: pan.y };
                dragged.current = 0;
              }}
              onMouseUp={() => {
                drag.current = null;
              }}
              onMouseLeave={() => {
                drag.current = null;
                setHover(null);
              }}
              onClick={(event) => {
                // a click that moved the map is a pan, not a selection; after a pan a fresh click
                // must still select a player (review R216)
                if (dragged.current > 3) {
                  dragged.current = 0;
                  return;
                }
                const rect = event.currentTarget.getBoundingClientRect();
                const scale = rect.width > 0 ? size / rect.width : 1;
                const x = (event.clientX - rect.left) * scale;
                const y = (event.clientY - rect.top) * scale;
                const hit = hits.current.find((row) => Math.hypot(row.x - x, row.y - y) < 14);
                setFollow(hit ? (follow === hit.label ? null : hit.label) : null);
              }} />

            {/* round clock, top-centre over the map */}
            <div className="pointer-events-none absolute left-1/2 top-2 -translate-x-1/2 border border-line bg-paper/85 px-2 py-0.5">
              <span className={`num text-caption ${planted ? "text-warn" : "text-ink"}`}>
                {clock(clockSeconds)}
              </span>
              {planted ? <span className="ml-1 text-micro text-warn">C4</span> : null}
            </div>

            {/* kill feed, top-right */}
            <ul className="pointer-events-none absolute right-1 top-1 w-[172px] space-y-0.5">
              {feed.filter((kill) => kill.tick <= tick).slice(0, 4).reverse().map((kill) => {
                const icon = weaponIcon(kill.weapon);
                return (
                  <li key={`feed-${kill.tick}-${kill.victim}`}
                    className="flex items-center gap-1 border border-line bg-paper/80 px-1 py-0.5 text-micro">
                    <span className="min-w-0 flex-1 truncate text-ink">{nameOf(kill.attacker)}</span>
                    {icon ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={icon} alt={weaponText(kill.weapon)} className="h-3 w-4.5 object-contain" />
                    ) : null}
                    {kill.headshot ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src="/killicons/deathnotice/headshot.svg" alt="headshot" className="h-3 w-3" />
                    ) : null}
                    <span className={kill.team_kill ? "text-bad" : "text-muted"}>{nameOf(kill.victim)}</span>
                  </li>
                );
              })}
            </ul>

            {hover ? (
              <div className="pointer-events-none absolute z-10 max-w-[190px] border border-line bg-paper/95 px-2 py-1 text-micro"
                style={{ left: Math.min(size - 190, hover.x + 12), top: hover.y + 12 }}>
                {(() => {
                  const player = playersByLabel.get(hover.label);
                  const frame = data.frames.players.find((row) => row.label === hover.label);
                  const index = sampleIndex(data.frames.ticks, tick);
                  if (!player || !frame) return null;
                  return (
                    <>
                      <p className="text-ink">{player.name}</p>
                      <p className="text-muted">
                        {frame.hp[index] ?? 0} HP · {frame.armor[index] ?? 0} armor
                        {frame.flags[index] & FLAG.helmet ? " + helmet" : ""}
                      </p>
                      <p className="text-muted">{weaponText(weaponName(data.weapons, frame.weapon[index] ?? 0))}</p>
                      <p className="num text-muted">{money(frame.money?.[index])}</p>
                    </>
                  );
                })()}
              </div>
            ) : null}

            {loading ? (
              <div className="absolute inset-0 flex items-center justify-center bg-paper/60 text-caption text-muted">
                loading round…
              </div>
            ) : null}
          </div>

          {/* playback: scrubber with the event ticks, time, speed and tools */}
          <div className="mx-auto mt-2 w-full" style={{ maxWidth: "min(100%, 62vh)" }}>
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
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <button type="button" className="btn-line !px-2 !py-1 text-caption"
                  onClick={() => onRound(round.round_no - 1)} disabled={round.round_no <= firstRound}
                  aria-label="Previous round">
                  <ChevronLeft size={13} />
                </button>
                <button type="button" className="btn-primary !px-2.5 !py-1 !text-caption"
                  onClick={() => setPlaying((value) => !value)}
                  aria-label={playing ? "Pause" : "Play"}>
                  {playing ? <Pause size={12} /> : <Play size={12} />}
                </button>
                <button type="button" className="btn-line !px-2 !py-1 text-caption"
                  onClick={() => onRound(round.round_no + 1)} disabled={round.round_no >= lastRound}
                  aria-label="Next round">
                  <ChevronRight size={13} />
                </button>
                <div className="flex items-center border border-line">
                  {SPEEDS.map((value) => (
                    <button key={value} type="button" onClick={() => setSpeed(value)}
                      aria-pressed={speed === value}
                      className={`num px-1.5 py-0.5 text-micro ${speed === value ? "bg-white/[0.08] text-ink" : "text-dim hover:text-ink"}`}>
                      {value}×
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="num text-micro text-dim">{clock(seconds)} / {clock(secondsAt(round, to, tickrate))}</span>
                {LEVEL_MAPS.has(data.map?.map ?? "") ? (
                  <button type="button" onClick={() => setLevel((value) => (value === "upper" ? "lower" : value === "lower" ? "all" : "upper"))}
                    aria-pressed={level !== "all"}
                    className={`btn-line !px-2 !py-0.5 text-micro ${level !== "all" ? "!border-line-strong !text-ink" : ""}`}
                    title="Toggle upper / lower level (L)">
                    {level === "all" ? "level" : level}
                  </button>
                ) : null}
                <button type="button" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }}
                  className="btn-line !px-2 !py-0.5 text-micro" title="Reset zoom (Z)">
                  <ZoomIn size={12} /> fit
                </button>
                <button type="button" onClick={() => setShowZones((value) => !value)}
                  aria-pressed={showZones}
                  className={`btn-line !px-2 !py-0.5 text-micro ${showZones ? "!border-line-strong !text-ink" : "!text-dim"}`}>
                  zones
                </button>
                <button type="button" onClick={copySetpos} className="btn-line !px-2 !py-0.5 text-micro"
                  title="Copy setpos of the hovered / followed player (C)">
                  <Copy size={12} /> pos
                </button>
                <button type="button" onClick={() => onAsk(round.round_no)} className="btn-line !px-2 !py-0.5 text-micro"
                  title="Ask the coach about this round">
                  <Settings2 size={12} /> ask
                </button>
              </div>
            </div>
            {copied ? <p className="mt-1 text-micro text-good">copied setpos for {copied}</p> : null}
          </div>

          {/* round strip: winning side colour, halves separated, the current round highlighted */}
          <div className="mx-auto mt-2 flex w-full gap-[3px] overflow-x-auto pb-1 no-scrollbar"
            style={{ maxWidth: "min(100%, 62vh)" }} aria-label="Rounds">
            {rounds.map((item, index) => {
              const side = item.winner_side;
              const active = item.round_no === round.round_no;
              return (
                <span key={item.round_no} className="flex shrink-0 items-center">
                  {index === halfSplit ? <span className="mx-1 h-6 w-px bg-line-strong" aria-hidden /> : null}
                  <button type="button" onClick={() => onRound(item.round_no)}
                    aria-pressed={active}
                    title={`Round ${item.round_no}${side ? ` · ${side} won` : ""}`}
                    className="num flex h-8 w-8 flex-col items-center justify-center text-micro"
                    style={{
                      background: side === "CT" ? alpha("--color-ct", 0.16)
                        : side === "T" ? alpha("--color-terror", 0.16) : alpha("--color-ink", 0.04),
                      outline: active ? "1px solid var(--color-signal)" : "1px solid transparent",
                      color: active ? "var(--color-ink)" : "var(--color-muted)",
                    }}>
                    {item.round_no}
                    {side ? (
                      <span className="text-micro" style={{ color: sideColor(side) }}>{side}</span>
                    ) : null}
                  </button>
                </span>
              );
            })}
          </div>
        </div>

        <div className="order-3">
          <TeamPanel team={ctTeam} side="CT" data={data} tick={tick}
            kills={data.kills} follow={follow} onFollow={setFollow}
            label={teamLabel} scores={scores} winProbability={wpFor(ctTeam)} />
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-micro text-dim">
        <p>
          space play/pause · ← → 5 s · ↑ ↓ [ ] rounds · − + speed · L level · C copy setpos · Z reset
          zoom · wheel zoom, drag pan, click a player to follow
        </p>
        <p>
          {tick >= (round.end_tick ?? to) && round.winner_side
            ? `${round.winner_side} won`
            : `round ${round.round_no}`}
          {round.plant_site ? ` · site ${round.plant_site}` : ""}
          {" · "}WP {wpFor(tTeam) === null ? "–" : `${wpFor(tTeam)}%`} for{" "}
          {yourTeam === tTeam ? "your team" : "the T side"}
        </p>
      </div>
    </div>
  );
}
