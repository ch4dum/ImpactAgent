"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import { ReplayMap } from "@/components/match/replay-map";

import { useTeamLabel } from "@/components/team-names";
import { useQueryParam } from "@/lib/use-query";
import { api } from "@/lib/api";
import {
  clock, firstTick, interpolate, interpolateAngle, lastTick, sampleAt, secondsAt,
  secondsFromTick, tickFromSeconds, weaponName as weaponById,
} from "@/lib/replay";
import {
  drawRadar, isLowerLevel, levelImage, loadRadars, radarFor, radarView, viewRadius, viewWorld,
} from "@/lib/replay-map";
import type {
  RadarEntry, RadarIndex, RadarView,
} from "@/lib/replay-map";
import type {
  ReplayBombEvent, ReplayKill, ReplayResponse, ReplayRoundInfo, ReplayUtility, Round, WpResponse,
} from "@/lib/types";
import { deathNotices, weaponIcon, weaponName } from "@/lib/weapon-icons";

/**
 * 2D replay, visual spec v3 (docs/design/replay-standard.md §8).
 *
 * The HUD is one component for both modes: in the Replay tab it sits in the page, in fullscreen
 * (button / F, Esc leaves) the same markup fills the screen. State (round, time, speed, zoom)
 * lives in this component, so switching modes never resets playback.
 */

type Props = {
  matchId: string;
  map: string;
  rounds: Round[];
  yourTeam: "a" | "b" | null;
  tickrate: number;
  onAsk?: (roundNo: number, second: number | null) => void;
  /** Team voice comms hook (replay-standard §4): not rendered until a caller passes it. */
  audio?: { url: string; offsetS: number };
};

type Side = "T" | "CT";
type Level = "auto" | "upper" | "lower";

const SPEEDS = [0.25, 0.5, 1, 2, 4, 8];
const FLAG = { ducking: 1, scoped: 2, defusing: 4, blind: 8, has_bomb: 16, helmet: 32,
  defuser: 64, airborne: 128, spotted: 256 };
const C4_SECONDS = 40;
const ROUND_SECONDS = 115;
/** Kill-feed lifetime, measured on cs2lens: 30 s of replay time, then a 1.5 s fade, last 4 rows. */
const FEED_SECONDS = 30;
const FEED_FADE = 1.5;
const FEED_ROWS = 4;
/** Condensed label face (Saira Semi Condensed, OFL) - resolved from the next/font CSS variable. */
export const CONDENSED_STACK = "'Saira Semi Condensed','Barlow Condensed','Arial Narrow',system-ui";

const sideColor = (side: Side) => (side === "T" ? "var(--color-terror)" : "var(--color-ct)");
const SIDE_HEX: Record<Side, string> = { T: "#ff9a4d", CT: "#6f9cff" };
const sideHex = (side: Side) => SIDE_HEX[side];
/** Team-panel name bars: cs2lens' muted side colours (T brown / CT teal) with light text. */
const BAR: Record<Side, string> = { T: "#795322", CT: "#195066" };
/** Bomb carrier: deep red-orange dot and pill (8.5), no C4 icon on the map. */
/** Name pills: the side colour pulled darker with white text, like cs2lens (8.5). */
/** A tracer is a short screen-space streak from the muzzle (8.5). */

/** Win-chance badge: red below 40%, amber to 60%, green above (cs2lens scale, §8.2). */
export function winChanceTone(probability: number | null): "bad" | "even" | "good" | "none" {
  if (probability === null) return "none";
  if (probability < 40) return "bad";
  if (probability < 60) return "even";
  return "good";
}

const WIN_TONE = {
  bad: { background: "hsl(0, 70%, 20%)", color: "#ffffff" },
  even: { background: "hsl(60, 70%, 20%)", color: "#ffffff" },
  good: { background: "hsl(120, 70%, 20%)", color: "#ffffff" },
  none: { background: "transparent", color: "var(--color-muted)" },
} as const;

/**
 * The win-chance badge colour: `hsl(120 x p, 70%, 20%)` - cs2lens' continuous red -> amber ->
 * green ramp (§8.2), measured from 13 values between 1% and 99%.
 */
export function winChanceBackground(probability: number | null): string {
  if (probability === null) return "transparent";
  const p = Math.max(0, Math.min(100, probability)) / 100;
  return `hsl(${Math.round(120 * p)}, 70%, 20%)`;
}


// --------------------------------------------------------------------------- images
const imageCache = new Map<string, HTMLImageElement>();

function cachedImage(url: string | null): HTMLImageElement | null {
  if (!url) return null;
  let image = imageCache.get(url);
  if (!image) {
    image = new Image();
    image.src = url;
    imageCache.set(url, image);
  }
  return image.complete && image.naturalWidth > 0 ? image : null;
}

// --------------------------------------------------------------------------- condensed text
let familyCache: string | null = null;

/** The condensed label family resolved from the next/font variable (fallback stack otherwise). */
export function condensedFamily(): string {
  if (familyCache !== null) return familyCache;
  if (typeof window === "undefined") return CONDENSED_STACK;
  const raw = getComputedStyle(document.documentElement)
    .getPropertyValue("--font-condensed").trim();
  familyCache = raw || CONDENSED_STACK;
  return familyCache;
}

/** Canvas font string for a condensed label. */
export function condensedFont(size: number, weight = 600): string {
  return `${weight} ${size}px ${condensedFamily()}`;
}

let fontPromise: Promise<unknown> | null = null;

/** Make sure the condensed face is ready before the first canvas draw. */
export function ensureCondensedFont(): Promise<unknown> {
  if (typeof document === "undefined" || !("fonts" in document)) return Promise.resolve();
  if (!fontPromise) {
    const family = condensedFamily();
    fontPromise = Promise.all([
      document.fonts.load(`600 12px ${family}`),
      document.fonts.load(`500 12px ${family}`),
    ]).catch(() => null);
  }
  return fontPromise;
}


/** A name that fits the map label (first word, 10 chars) — `P7` for a redacted player. */
export function shortName(player: { name: string; label: string }): string {
  if (!player.name || /^Player( \d+)?$/.test(player.name)) return player.label;
  const first = player.name.trim().split(/\s+/)[0];
  const chars = [...first];
  return chars.length > 10 ? `${chars.slice(0, 9).join("")}…` : first;
}

/** Kill feed: the display name, or the in-match label when the player is redacted. */
export function feedName(player: { name: string; label: string; redacted: boolean }): string {
  return player.redacted || !player.name ? player.label : player.name;
}

// --------------------------------------------------------------------------- helpers

function sideOfTeam(round: ReplayRoundInfo | Round, team: "a" | "b" | null): Side | null {
  if (!team || !round.ct_team) return null;
  return round.ct_team === team ? "CT" : "T";
}

function abbrev(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length > 1) return parts.map((part) => part[0]).join("").slice(0, 3).toUpperCase();
  return name.slice(0, 3).toUpperCase();
}




/** "#rrggbb" + alpha -> an rgba() string (the canvas strokes use side colours). */

/** The grenade icons a player can hold in hand (frames carry the active weapon name). */



function blindAt(data: ReplayResponse, label: string, tick: number): boolean {  return data.blinds.some((blind) => blind.victim === label
    && tick >= blind.tick && tick <= blind.end);
}

/** The plant / defuse progress ring of a player, 0..1, or null when not planting / defusing. */
function progressAt(data: ReplayResponse, label: string, tick: number,
                    tickrate: number): { kind: "plant" | "defuse"; fraction: number } | null {
  const events: ReplayBombEvent[] = data.bomb_events ?? [];
  const round = data.round;
  const plantStart = [...events].reverse().find((event) => event.type === "plant_start"
    && event.label === label);
  if (plantStart && round.plant_tick && round.plant_tick > plantStart.tick
      && tick >= plantStart.tick && tick <= round.plant_tick) {
    return { kind: "plant",
      fraction: (tick - plantStart.tick) / (round.plant_tick - plantStart.tick) };
  }
  const defuseStart = [...events].reverse().find((event) => event.type === "defuse_start"
    && event.label === label);
  const abort = [...events].reverse().find((event) => event.type === "defuse_abort");
  if (defuseStart && tick >= defuseStart.tick
      && (!abort || abort.tick > defuseStart.tick)) {
    const seconds = defuseStart.has_kit ? 5 : 10;
    const end = round.defuse_tick ?? (defuseStart.tick + seconds * tickrate);
    if (tick <= end && end > defuseStart.tick) {
      return { kind: "defuse", fraction: (tick - defuseStart.tick) / (end - defuseStart.tick) };
    }
  }
  return null;
}

// --------------------------------------------------------------------------- stage
type StageProps = {
  data: ReplayResponse;
  tick: number;
  radars: RadarIndex | null;
  zoom: number;
  pan: { x: number; y: number };
  level: Level;
  focus: string | null;
  onFocus: (label: string | null) => void;
  onHover: (spot: { label: string; x: number; y: number } | null) => void;
  onToggleLevel: (next: "upper" | "lower") => void;
  hasLower: boolean;
  yourTeam: "a" | "b" | null;
  tickrate: number;
  iconRev: number;
  onZoom: (factor: number) => void;
  /** show the radar in its original colours instead of the greyscale default (§8.1) */
  colour: boolean;
  /** the precise playback tick, updated every frame outside React (§8.7) */
  tickRef: React.RefObject<number>;
  /** paint tool state: the SVG layer draws the strokes itself (§8.7) */
  paint: { active: boolean; colour: string; roundNo: number };
};

function ReplayStage(props: StageProps) {
  const { data, tick, radars, zoom, pan, level, focus, onFocus, onHover, onToggleLevel,
    hasLower, yourTeam, tickrate, iconRev, onZoom,
    colour, tickRef, paint } = props;
  const wrapRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const hits = useRef<{ label: string; x: number; y: number }[]>([]);

  const entry = radarFor(radars, data.map_name);
  const lowerMap = Boolean(entry?.lower_image) && hasLower;

  // auto = the level most alive players are on; a manual toggle wins
  const levelNow = useMemo<"upper" | "lower">(() => {
    if (level === "lower") return "lower";
    if (level === "upper") return "upper";
    if (!entry?.lower_z) return "upper";
    let lower = 0;
    let upper = 0;
    for (const player of data.frames.players) {
      const index = data.frames.ticks.findIndex((value) => value >= tick);
      const at = Math.max(0, index);
      if (!player.alive[at]) continue;
      const z = player.z?.[at] ?? 0;
      if (isLowerLevel(entry, z)) lower += 1;
      else upper += 1;
    }
    return lower > upper ? "lower" : "upper";
  }, [data.frames, entry, level, tick]);
  const shownLevel = lowerMap ? levelNow : ("upper" as const);

  const radarSrc = entry ? `/${levelImage(entry, shownLevel === "lower")}` : null;
  const radarImage = cachedImage(radarSrc);
  const [assetRev, setAssetRev] = useState(0);
  useEffect(() => {
    if (!radarSrc) return;
    const image = new Image();
    image.src = radarSrc;
    image.onload = () => setAssetRev((value) => value + 1);
  }, [radarSrc]);

  useEffect(() => {
    const node = wrapRef.current;
    if (!node) return;
    const observer = new ResizeObserver(() => {
      const rect = node.getBoundingClientRect();
      setBox({ w: Math.max(120, Math.floor(rect.width)),
        h: Math.max(120, Math.floor(rect.height)) });
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  // wheel zoom without scrolling the page (native non-passive listener)
  useEffect(() => {
    const canvas = wrapRef.current;
    if (!canvas) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      onZoom(event.deltaY < 0 ? 1.15 : 0.87);
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [onZoom]);


  return (
    <div className="relative flex min-h-0 flex-1 items-stretch justify-center gap-2">
      <div ref={wrapRef} className="relative flex min-h-0 min-w-0 flex-1 items-center justify-center">
        <ReplayMap data={data} entry={entry} radarSrc={radarSrc} lower={shownLevel === "lower"}
          box={box} zoom={zoom} pan={pan} colour={colour} focus={focus} tickRef={tickRef}
          hits={hits} paint={paint} onFocus={onFocus} onHover={onHover} />
        {/* clock, top-centre over the map */}
        <div className="pointer-events-none absolute left-1/2 top-1 -translate-x-1/2 rounded border border-line bg-paper/85 px-2.5 py-1">
          <span className={`num text-body-lg font-semibold ${data.round.plant_tick !== null && tick >= data.round.plant_tick ? "text-bad" : "text-ink"}`}>
            {clock(data.round.plant_tick !== null && tick >= data.round.plant_tick
              ? Math.max(0, C4_SECONDS - (tick - data.round.plant_tick) / tickrate)
              : (tick >= (data.round.end_tick ?? Infinity) ? 0
                : Math.max(0, ROUND_SECONDS - (tick - (data.round.freeze_end_tick ?? tick)) / tickrate)))}
          </span>
        </div>
        {/* kill feed, top-right over the map (no background) */}
        <KillFeed data={data} tick={tick} />
        {lowerMap ? (
          <button type="button" onClick={() => onToggleLevel(shownLevel === "upper" ? "lower" : "upper")}
            className="absolute left-1 top-1 border border-line bg-paper/85 px-2 py-1 text-micro text-muted hover:text-ink"
            title="Toggle upper / lower level (L)">
            {shownLevel === "lower" ? "Lower" : "Upper"}
          </button>
        ) : null}
        <span className="pointer-events-none absolute bottom-1 left-1 text-micro text-faint">
          {data.map_name}
          {yourTeam ? " · your team's replay" : ""}
        </span>
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- kill feed
function KillFeed({ data, tick }: { data: ReplayResponse; tick: number }) {
  const teams = new Map(data.players.map((player) => [player.label, player.team]));
  const named = new Map(data.players.map((player) => [player.label, player]));
  const display = (label: string | null) => {
    const player = label ? named.get(label) : undefined;
    return player ? feedName(player) : (label ?? "?");
  };
  const rate = data.round.tickrate || 64;
  const rows = data.kills
    .filter((kill) => kill.tick <= tick && tick - kill.tick <= FEED_SECONDS * rate)
    .slice(-FEED_ROWS);
  if (!rows.length) return null;
  return (
    <ul className="pointer-events-none absolute right-1.5 top-9 w-[260px] space-y-0.5 text-right">
      {rows.map((kill) => {
        const age = (tick - kill.tick) / rate;
        return (
          <li key={`${kill.tick}-${kill.victim}`}
            className="flex items-center justify-end gap-1.5 text-body [text-shadow:0_1px_2px_rgba(0,0,0,0.9)]"
            style={{ opacity: Math.max(0, 1 - Math.max(0, age - FEED_SECONDS + FEED_FADE) / FEED_FADE) }}>
            <span style={{ color: sideColor(sideOfTeam(data.round, teams.get(kill.attacker ?? "") ?? null) ?? "T") }}>
              {display(kill.attacker)}
            </span>
            {weaponIcon(kill.weapon) ? (
              <img src={weaponIcon(kill.weapon)!} alt={weaponName(kill.weapon)}
                className="h-4 w-auto max-w-8 opacity-95" />
            ) : null}
            {deathNotices(kill).map((flag) => (
              <img key={flag} src={`/killicons/deathnotice/${flag}.svg`} alt={flag}
                className="h-4 w-4" />
            ))}
            <span style={{ color: sideColor(sideOfTeam(data.round, teams.get(kill.victim ?? "") ?? null) ?? "CT") }}>
              {display(kill.victim)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

// --------------------------------------------------------------------------- team panel
type PanelPlayer = {
  label: string; name: string; side: Side; alive: boolean; money: number | null;
  hp: number | null; armor: number | null; helmet: boolean; kit: boolean; bomb: boolean;
  weapon: string | null; flash: number | null; smoke: number | null; he: number | null;
  molly: number | null; killerWeapon: string | null;
};

function TeamPanel({ title, side, score, winProbability, players, focus, onFocus }:
  { title: string; side: Side; score: number; winProbability: number | null;
    players: PanelPlayer[]; focus: string | null; onFocus: (label: string | null) => void }) {
  const tone = { background: winChanceBackground(winProbability), color: "#ffffff" };
  return (
    <aside className="flex w-full shrink-0 flex-col justify-center gap-2 lg:w-[var(--replay-panel)]">
      <header className="flex h-7 items-center gap-2">
        <span className="grid h-7 w-7 shrink-0 place-items-center text-micro font-bold text-paper"
          style={{ background: sideColor(side) }}>{side === "T" ? "T" : "CT"}</span>
        <span className="min-w-0 flex-1 truncate text-body-lg font-bold uppercase tracking-wide text-ink">
          {title}
        </span>
        <span className="num rounded px-1.5 py-1 text-caption font-bold"
          style={tone} title="live win chance">
          {winProbability === null ? "–" : `${winProbability}%`}
        </span>
        <span className="num text-body-lg font-bold leading-none text-ink">{score}</span>
      </header>
      <ul className="space-y-1">
        {players.map((player) => (
          <li key={player.label}>
            <button type="button" onClick={() => onFocus(focus === player.label ? null : player.label)}
              className={`w-full text-left transition-opacity ${player.alive ? "opacity-100" : "opacity-55"} ${focus === player.label ? "outline outline-1 outline-signal" : ""}`}>
              <div className="flex h-[26px] items-center gap-1 rounded-sm px-1.5"
                style={{ background: player.alive ? BAR[side] : "rgba(255,255,255,0.06)" }}>
                <span className={`truncate text-body font-medium ${player.alive ? "text-ink" : "text-muted line-through"}`}>
                  {player.name}
                </span>
                <span className={`num ml-auto text-body ${player.alive ? "text-ink" : "text-muted line-through"}`}>
                  {player.alive ? (player.money === null ? "–" : `$${player.money}`) : ""}
                </span>
              </div>
              <div className="mt-0.5 flex h-[22px] items-center gap-1.5 px-0.5 text-caption text-muted">
                {player.alive ? (
                  <>
                    <ArmorIcon helmet={player.helmet} value={player.armor} />
                    {player.weapon && weaponIcon(player.weapon) ? (
                      <img src={weaponIcon(player.weapon)!} alt={weaponName(player.weapon)}
                        className="h-4 w-auto max-w-9" />
                    ) : null}
                    <span className="ml-auto flex items-center gap-1">
                      <UtilIcon kind="smoke" count={player.smoke} />
                      <UtilIcon kind="flash" count={player.flash} />
                      <UtilIcon kind="he" count={player.he} />
                      <UtilIcon kind="molly" count={player.molly} />
                      {player.kit ? <span className="text-caption text-ct">kit</span> : null}
                      {player.bomb ? <img src="/killicons/c4.svg" alt="C4" className="h-3.5 w-3.5" /> : null}
                    </span>
                  </>
                ) : (
                  <span className="flex items-center gap-1.5">
                    <span className="text-faint">killed by</span>
                    {player.killerWeapon && weaponIcon(player.killerWeapon) ? (
                      <img src={weaponIcon(player.killerWeapon)!} alt={weaponName(player.killerWeapon)}
                        className="h-4 w-auto max-w-9 opacity-80" />
                    ) : null}
                  </span>
                )}
              </div>
            </button>
          </li>
        ))}
      </ul>
    </aside>
  );
}

function ArmorIcon({ helmet, value }: { helmet: boolean; value: number | null }) {
  return (
    <span className="flex items-center gap-0.5" title={`armor ${value ?? 0}${helmet ? " + helmet" : ""}`}>
      <svg viewBox="0 0 12 14" className="h-4 w-3.5" aria-hidden>
        <path d="M6 1 11 3v4c0 3-2.2 5.2-5 6-2.8-.8-5-3-5-6V3z"
          fill={value ? "var(--color-muted)" : "none"} stroke="var(--color-muted)" />
        {helmet ? <path d="M3 4h6" stroke="var(--color-paper)" strokeWidth="1.5" /> : null}
      </svg>
      {value ? <span className="num text-caption">{value}</span> : null}
    </span>
  );
}

const UTILITY_STEM: Record<string, string> = {
  smoke: "smokegrenade", flash: "flashbang", he: "hegrenade", molotov: "molotov",
  decoy: "decoy", incendiary: "incgrenade",
};

function UtilIcon({ kind, count }: { kind: string; count: number | null }) {
  if (!count) return null;
  return (
    <span className="flex items-center" title={`${count} ${kind}`}>
      <img src={weaponIcon(UTILITY_STEM[kind] ?? kind) ?? ""} alt={kind}
        className="h-3.5 w-auto max-w-5" />
      <span className="num text-caption">{count}</span>
    </span>
  );
}

/** Freehand paint over the map (replay-standard §3 P; Ctrl-Z / clear in the toolbar). */
// --------------------------------------------------------------------------- playback
function RoundStrip({ rounds, current, onPick, compact = false }: {
  rounds: Round[]; current: number; compact?: boolean; onPick: (round: number) => void }) {
  return (
    <div className="flex items-center gap-1 overflow-x-auto pb-1">
      {rounds.map((round, index) => {
        const winningSide = round.winner_side;
        const colour = winningSide === "CT" ? "var(--color-ct)" : winningSide === "T" ? "var(--color-terror)" : "var(--color-line)";
        const halfBreak = index > 0 && rounds[index - 1].ct_team !== round.ct_team;
        return (
          <span key={round.round_no} className="flex shrink-0 items-center">
            {halfBreak ? <span className="mx-1 h-4 w-px bg-line" aria-hidden /> : null}
            <button type="button" onClick={() => onPick(round.round_no)}
              title={`Round ${round.round_no}${winningSide ? ` · ${winningSide} won` : ""}`}
              className={`num border py-0.5 text-caption ${compact ? "h-4 w-3 px-0" : "h-6 min-w-6 px-1"} ${round.round_no === current ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
              style={round.round_no === current ? {} : { background: `color-mix(in srgb, ${colour} 28%, transparent)` }}>
              {compact ? "" : String(round.round_no).padStart(2, "0")}
            </button>
          </span>
        );
      })}
    </div>
  );
}

function PlaybackBar({ tick, from, to, tickrate, freezeEnd, playing, speed, kills, plant, defuse,
  onSeek, onPlay, onSpeed, onStep, onAsk, roundNo, tools }: {
  tick: number; from: number; to: number; tickrate: number; freezeEnd: number | null;
  playing: boolean; speed: number;
  kills: ReplayKill[]; plant: number | null; defuse: number | null;
  onSeek: (tick: number) => void; onPlay: () => void; onSpeed: (speed: number) => void;
  onStep: (rounds: -1 | 1) => void;
  onAsk?: () => void; roundNo: number; tools?: React.ReactNode }) {
  const marks = [
    ...kills.map((kill) => ({ tick: kill.tick, kind: "kill" as const })),
    ...(plant ? [{ tick: plant, kind: "plant" as const }] : []),
    ...(defuse ? [{ tick: defuse, kind: "defuse" as const }] : []),
  ];
  const span = Math.max(1, to - from);
  return (
    <div className="mt-1 space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={() => onStep(-1)} className="border border-line px-1.5 text-micro text-muted hover:text-ink" title="Previous round (↑)">↑</button>
        <button type="button" onClick={onPlay} className="border border-line px-2 text-caption text-ink" title="Play / pause (Space)">
          {playing ? "❚❚" : "▶"}
        </button>
        <button type="button" onClick={() => onStep(1)} className="border border-line px-1.5 text-micro text-muted hover:text-ink" title="Next round (↓)">↓</button>
        <div className="relative min-w-0 flex-1">
          <input type="range" min={from} max={to} step={1} value={Math.round(tick)}
            onChange={(event) => onSeek(Number(event.target.value))}
            aria-label="Replay time" className="w-full accent-[var(--color-signal)]" />
          <div className="pointer-events-none absolute inset-x-0 top-0 h-2">
            {marks.map((mark) => (
              <span key={`${mark.kind}-${mark.tick}`}
                className="absolute top-0 h-2 w-px"
                style={{ left: `${((mark.tick - from) / span) * 100}%`,
                  background: mark.kind === "kill" ? "var(--color-faint)" : mark.kind === "plant" ? "var(--color-bad)" : "var(--color-ct)" }} />
            ))}
          </div>
        </div>
        <span className="num w-14 text-right text-body text-ink">
          {secondsFromTick({ round: { freeze_end_tick: freezeEnd } }, tick, tickrate)}s
        </span>
        <div className="flex flex-wrap items-center gap-0.5">
          {SPEEDS.map((value) => (
            <button key={value} type="button" onClick={() => onSpeed(value)}
              className={`border px-1 text-micro ${value === speed ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}>
              {value}x
            </button>
          ))}
        </div>
        {onAsk ? (
          <button type="button" onClick={onAsk} className="btn-line !px-2 !py-0.5 text-micro" title="Ask the coach about this moment">
            Ask
          </button>
        ) : null}
        <span className="num text-micro text-faint">R{roundNo}</span>
        {/* tools sit at the far right of the bar, cs2lens style (§8.3) */}
        <span className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-1">{tools}</span>
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- main
export function ReplayView({ matchId, map, rounds, yourTeam, tickrate, onAsk }: Props) {
  const [roundParam, setRoundParam] = useQueryParam("round");
  const [timeParam, setTimeParam] = useQueryParam("t");
  const roundNo = useMemo(() => {
    const wanted = Number(roundParam);
    const list = rounds.map((round) => round.round_no);
    return list.includes(wanted) ? wanted : (list[0] ?? 1);
  }, [roundParam, rounds]);
  const [data, setData] = useState<ReplayResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [wp, setWp] = useState<WpResponse | null>(null);
  const [radars, setRadars] = useState<RadarIndex | null>(null);
  const [tick, setTick] = useState(0);
  /** the precise tick for the SVG overlay: the playback loop writes it every frame (8.7) */
  const tickRef = useRef(0);
  const applyTick = useCallback((value: number) => {
    tickRef.current = value;
    setTick(value);
  }, []);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [level, setLevel] = useState<Level>("auto");
  const [focus, setFocus] = useState<string | null>(null);
  const [hover, setHover] = useState<{ label: string; x: number; y: number } | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const shellRef = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null);
  const dragged = useRef(0);
  const teamLabel = useTeamLabel();
  const [iconRev, setIconRev] = useState(0);
  const [tool, setTool] = useState<"none" | "paint" | "settings" | "filter">("none");
  const [paintColor, setPaintColor] = useState("#f5d76e");
  const [autoPlay, setAutoPlay] = useState(false);
  const autoPlayRef = useRef(false);
  const [roundFilter, setRoundFilter] = useState<"all" | "CT" | "T">("all");
  const [compactRounds, setCompactRounds] = useState(false);
  const [radarColour, setRadarColour] = useState(false);
  // the HUD fills the rest of the viewport on desktop (the map stays the biggest element, §8.2);
  // on a phone the panels stack under the map and the page scrolls like cs2lens' mobile layout
  const [hudHeight, setHudHeight] = useState<number | null>(null);
  const [wide, setWide] = useState(true);

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const query = window.matchMedia("(min-width: 1024px)");
    const update = () => setWide(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);

  useEffect(() => {
    if (fullscreen || !wide) return;
    let frame = 0;
    let left = 120;                     // the shell only exists once the round has loaded
    const tick = () => {
      const node = shellRef.current;
      if (node) {
        const next = Math.max(430, Math.round(window.innerHeight - node.getBoundingClientRect().top - 56));
        setHudHeight((current) => (current === next ? current : next));
      }
      left -= 1;
      if (left > 0) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    window.addEventListener("resize", tick);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", tick);
    };
  }, [fullscreen, data, wide]);
  useEffect(() => {
    loadRadars().then(setRadars).catch(() => setRadars(null));
  }, []);

  // the condensed label face is a webfont: draw again once it is ready (§8.3)
  useEffect(() => {
    let alive = true;
    void ensureCondensedFont().then(() => {
      if (alive) setIconRev((value) => value + 1);
    });
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    api<WpResponse>(`/matches/${matchId}/wp`).then(setWp).catch(() => setWp(null));
  }, [matchId]);

  // fetch one round
  useEffect(() => {
    let cancelled = false;
    api<ReplayResponse>(`/matches/${matchId}/replay/${roundNo}`)
      .then((body) => {
        if (cancelled) return;
        setData(body);
        const from = firstTick(body);
        const start = timeParam !== null ? tickFromSeconds(body, Number(timeParam), tickrate) : from;
        applyTick(start);
        setPlaying(autoPlayRef.current);
      })
      .catch((exc: unknown) => {
        if (!cancelled) setError(exc instanceof Error ? exc.message : "the replay could not be loaded");
      });
    return () => {
      cancelled = true;
    };
    // timeParam is read once per round: seeking must not refetch the round
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [matchId, roundNo, tickrate]);

  // playback loop: the exact tick goes to the SVG ref every frame, the HUD at ~10 Hz (8.7)
  useEffect(() => {
    if (!playing || !data) return;
    let frame = 0;
    let last = performance.now();
    let hud = 0;
    const loop = (now: number) => {
      const delta = (now - last) / 1000;
      last = now;
      let next = tickRef.current + delta * tickrate * speed;
      if (next >= lastTick(data)) {
        next = lastTick(data);
        setPlaying(false);
      }
      tickRef.current = next;
      if (now - hud >= 100) {
        hud = now;
        setTick(next);
      }
      frame = requestAnimationFrame(loop);
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [playing, data, speed, tickrate]);


  const from = data ? firstTick(data) : 0;
  const to = data ? lastTick(data) : 0;
  const seconds = data ? secondsAt(data.round, tick, tickrate) : 0;

  // keep `?t=` in the link (replace, no history flood); only when the whole second changes
  const wholeSecond = Math.max(0, Math.round(seconds));
  const secondRef = useRef<number | null>(null);
  useEffect(() => {
    if (!data || secondRef.current === wholeSecond) return;
    secondRef.current = wholeSecond;
    setTimeParam(String(wholeSecond));
  }, [wholeSecond, data, setTimeParam]);

  const goRound = useCallback((next: number) => {
    const low = rounds[0]?.round_no ?? 1;
    const high = rounds[rounds.length - 1]?.round_no ?? low;
    const clamped = Math.min(high, Math.max(low, next));
    setTimeParam(null);
    if (clamped === roundNo) return;
    setRoundParam(String(clamped));
  }, [rounds, roundNo, setRoundParam, setTimeParam]);

  const seek = useCallback((next: number) => {
    if (!data) return;
    applyTick(Math.min(lastTick(data), Math.max(from, next)));
    setPlaying(false);
  }, [applyTick, data, from]);

  const toggleFullscreen = useCallback(() => {
    const node = shellRef.current;
    if (!node) return;
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => undefined);
    } else {
      void node.requestFullscreen().catch(() => undefined);
    }
  }, []);

  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === shellRef.current);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  const copySetpos = useCallback(() => {
    if (!data || !hover) return;
    const index = data.frames.ticks.reduce((best, value, at) => (value <= tick ? at : best), 0);
    const player = data.frames.players.find((row) => row.label === hover.label);
    if (!player) return;
    const x = player.x[index];
    const y = player.y[index];
    const z = player.z?.[index] ?? 0;
    const pitch = player.pitch?.[index] ?? 0;
    const yaw = player.yaw[index] ?? 0;
    if (x === null || y === null) return;
    const text = `setpos ${x.toFixed(2)} ${y.toFixed(2)} ${z.toFixed(2)}; setang ${pitch} ${yaw} 0`;
    navigator.clipboard?.writeText(text).catch(() => undefined);
  }, [data, hover, tick]);

  // hotkeys (replay-standard §3)
  useEffect(() => {
    if (!data) return;
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const key = event.key;
      if (key === "Escape") {
        if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
        return;
      }
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (target?.closest("input, textarea, select, button, a, [contenteditable=true]")) return;
      if (key === " ") {
        event.preventDefault();
        setPlaying((value) => !value);
      } else if (key === "ArrowLeft") {
        seek(tick - 5 * tickrate);
      } else if (key === "ArrowRight") {
        seek(tick + 5 * tickrate);
      } else if (key === "ArrowUp" || key === "[") {
        goRound(roundNo - 1);
      } else if (key === "ArrowDown" || key === "]") {
        goRound(roundNo + 1);
      } else if (key === "-") {
        setSpeed((value) => SPEEDS[Math.max(0, SPEEDS.indexOf(value) - 1)] ?? value);
      } else if (key === "+" || key === "=") {
        setSpeed((value) => SPEEDS[Math.min(SPEEDS.length - 1, SPEEDS.indexOf(value) + 1)] ?? value);
      } else if (key.toLowerCase() === "l") {
        setLevel((value) => (value === "lower" ? "upper" : "lower"));
      } else if (key.toLowerCase() === "c") {
        copySetpos();
      } else if (key.toLowerCase() === "z") {
        setZoom(1);
        setPan({ x: 0, y: 0 });
      } else if (key.toLowerCase() === "p") {
        setTool((value) => (value === "paint" ? "none" : "paint"));
      } else if (key.toLowerCase() === "f") {
        toggleFullscreen();
      } else if (key === "Escape") {
        if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [data, roundNo, tick, tickrate, goRound, seek, copySetpos, toggleFullscreen]);

  // preload weapon / notice icons so the first draw has them
  useEffect(() => {
    if (!data) return;
    const urls = new Set<string>(["/killicons/c4.svg"]);
    for (const player of data.frames.players) {
      for (const id of player.weapon) {
        const url = weaponIcon(weaponById(data.weapons, id));
        if (url) urls.add(url);
      }
    }
    for (const kill of data.kills) {
      const url = weaponIcon(kill.weapon);
      if (url) urls.add(url);
    }
    let alive = true;
    for (const url of urls) {
      const image = new Image();
      image.src = url;
      image.onload = () => {
        if (alive) setIconRev((value) => value + 1);
      };
    }
    return () => {
      alive = false;
    };
  }, [data]);

  if (error) {
    return <div className="border border-line bg-raise/40 px-5 py-8 text-body text-muted">{error}</div>;
  }
  if (!data) {
    return (
      <div className="space-y-3">
        <div className="h-8 w-40 animate-pulse bg-white/[0.04]" />
        <div className="h-[420px] animate-pulse bg-white/[0.03]" />
      </div>
    );
  }

  const ctTeam = data.round.ct_team;
  const tTeam = data.round.t_team;
  const latest = (label: string, key: "hp" | "armor" | "money" | "flash" | "smoke" | "he" | "molly",
                  fallback: number | null = null): number | null => {
    const player = data.frames.players.find((row) => row.label === label);
    if (!player) return fallback;
    const values = (player[key] ?? []) as (number | null)[];
    if (!values.length) return fallback;
    const index = data.frames.ticks.reduce((best, value, at) => (value <= tick ? at : best), 0);
    return values[index] ?? fallback;
  };
  const panelPlayers = (team: "a" | "b"): PanelPlayer[] => {
    const side = sideOfTeam(data.round, team);
    if (!side) return [];
    return data.players.filter((player) => player.team === team).map((player) => {
      const frame = data.frames.players.find((row) => row.label === player.label);
      const index = data.frames.ticks.reduce((best, value, at) => (value <= tick ? at : best), 0);
      const alive = Boolean(frame?.alive[index]);
      const kill = [...data.kills].reverse().find((row) => row.victim === player.label
        && row.tick <= tick);
      return {
        label: player.label, name: player.name, side, alive,
        money: latest(player.label, "money"), hp: latest(player.label, "hp"),
        armor: latest(player.label, "armor"),
        helmet: Boolean((frame?.flags[index] ?? 0) & FLAG.helmet),
        kit: Boolean((frame?.flags[index] ?? 0) & FLAG.defuser),
        bomb: Boolean((frame?.flags[index] ?? 0) & FLAG.has_bomb),
        weapon: weaponById(data.weapons, frame?.weapon[index] ?? 0) || null,
        flash: latest(player.label, "flash"), smoke: latest(player.label, "smoke"),
        he: latest(player.label, "he"), molly: latest(player.label, "molly"),
        killerWeapon: kill?.weapon ?? null,
      };
    });
  };
  const scores = rounds.reduce((total, round) => {
    const decided = round.round_no < roundNo
      || (round.round_no === roundNo && tick >= (round.end_tick ?? to));
    if (!decided || !round.winner_team) return total;
    return { ...total, [round.winner_team]: total[round.winner_team] + 1 };
  }, { a: 0, b: 0 });
  // /wp is the T-side win probability (wp_model: `t_won`), so the CT side is 1 - wp
  const wpAt = (team: "a" | "b"): number | null => {
    if (!wp?.points?.length) return null;
    let value: number | null = null;
    for (const point of wp.points) {
      if (point.round_no < roundNo || (point.round_no === roundNo && point.tick <= tick)) value = point.wp;
    }
    if (value === null) return null;
    const raw = team === data.round.t_team ? value : 1 - value;
    return Math.round(raw * 100);
  };
  const hoverPlayer = hover ? data.players.find((player) => player.label === hover.label) : null;
  const frameAt = (label: string) => {
    const frame = data.frames.players.find((row) => row.label === label);
    if (!frame) return null;
    const index = data.frames.ticks.reduce((best, value, at) => (value <= tick ? at : best), 0);
    return {
      hp: frame.hp[index] ?? 0, armor: frame.armor[index] ?? 0,
      weapon: weaponById(data.weapons, frame.weapon[index] ?? 0),
      money: frame.money?.[index] ?? 0, place: frame.place?.[index] ?? null,
    };
  };
  const layer = "flex min-h-0 flex-col";

  return (
    <div ref={shellRef}
      style={fullscreen || !wide || hudHeight === null ? undefined : { height: hudHeight }}
      className={fullscreen
        ? "fixed inset-0 z-50 flex flex-col bg-paper p-2"
        : "flex flex-col rounded border border-line bg-paper/40 p-2"}>
      <div className={fullscreen
        ? "flex min-h-0 flex-1 flex-col"
        : "flex min-h-0 flex-1 flex-col"}>
        <div className="mb-1 flex items-center justify-between gap-2 text-micro text-faint">
          <span>Round {roundNo} · {data.round.plant_site ? `site ${data.round.plant_site}` : "no plant"} · {Math.round(seconds)}s</span>
          <span className="hidden sm:inline">space play · ←→ 5 s · ↑↓ rounds · −+ speed · L level · C setpos · Z reset · F fullscreen</span>
        </div>
        <div className={fullscreen
          ? "grid min-h-0 flex-1 grid-cols-[var(--replay-panel)_minmax(0,1fr)_var(--replay-panel)] gap-2.5 max-lg:grid-cols-1 max-lg:overflow-y-auto"
          : "grid min-h-0 flex-1 grid-cols-[var(--replay-panel)_minmax(0,1fr)_var(--replay-panel)] gap-2.5 max-lg:grid-cols-1"}>
          <div className="order-2 flex min-h-0 flex-col justify-center lg:order-1">
            <TeamPanel title={teamLabel(tTeam ?? "a")} side="T" score={tTeam ? scores[tTeam] : 0}
              winProbability={wpAt(tTeam ?? "a")} players={panelPlayers(tTeam ?? "a")}
              focus={focus} onFocus={setFocus} />
          </div>
          <div className={`${layer} order-1 min-h-0 lg:order-2`}>
            <div className={fullscreen
              ? "relative flex min-h-0 flex-1"
              : "relative flex h-[46vh] min-h-[300px] flex-1 lg:h-auto"}>
              <ReplayStage data={data} tick={tick} radars={radars} zoom={zoom} pan={pan}
                level={level} focus={focus} onFocus={setFocus} onHover={setHover}
                onToggleLevel={(next) => setLevel(next)}
                hasLower={Boolean(radarFor(radars, data.map_name)?.lower_image)}
                yourTeam={yourTeam} tickrate={tickrate} iconRev={iconRev}
                colour={radarColour} tickRef={tickRef}
                paint={{ active: tool === "paint", colour: paintColor, roundNo }}
                onZoom={(factor) => setZoom((current) => {
                  const next = Math.max(1, Math.min(4, current * factor));
                  if (next === 1) setPan({ x: 0, y: 0 });
                  return next;
                })} />
              {hover && hoverPlayer && frameAt(hover.label) ? (() => {
                const spot = frameAt(hover.label)!;
                return (
                  <div className="pointer-events-none absolute z-10 w-44 border border-line bg-paper/95 p-2 text-micro"
                    style={{ left: Math.min(hover.x + 12, 220), top: hover.y + 12 }}>
                    <div className="flex items-center justify-between">
                      <span className="text-ink">{hoverPlayer.name}</span>
                      <span className="num text-muted">{spot.hp} hp</span>
                    </div>
                    <div className="mt-0.5 flex items-center justify-between text-dim">
                      <span>{spot.weapon}</span>
                      <span className="num">{spot.armor} armor</span>
                    </div>
                    <div className="mt-0.5 flex items-center justify-between text-dim">
                      <span>{spot.place ?? "–"}</span>
                      <span className="num">${spot.money}</span>
                    </div>
                  </div>
                );
              })() : null}
            </div>
          </div>
          <div className="order-3 flex h-full min-h-0 flex-col justify-center">
            <TeamPanel title={teamLabel(ctTeam ?? "b")} side="CT" score={ctTeam ? scores[ctTeam] : 0}
              winProbability={wpAt(ctTeam ?? "b")} players={panelPlayers(ctTeam ?? "b")}
              focus={focus} onFocus={setFocus} />
          </div>
        </div>
        {/* bottom bar, full width like cs2lens: round strip, then playback + tools at the right */}
        <div className="relative mt-1.5 shrink-0 border-t border-line pt-1.5">
          <RoundStrip rounds={rounds.filter((round) => roundFilter === "all" || round.winner_side === roundFilter)} current={roundNo} compact={compactRounds} onPick={goRound} />
          <PlaybackBar tick={tick} from={from} to={to} tickrate={tickrate} freezeEnd={data.round.freeze_end_tick} playing={playing}
            speed={speed} kills={data.kills} plant={data.round.plant_tick}
            defuse={data.round.defuse_tick} onSeek={seek} onPlay={() => setPlaying((value) => !value)}
            onSpeed={setSpeed} onStep={(step) => goRound(roundNo + step)}
            onAsk={onAsk ? () => onAsk(roundNo, Math.round(seconds)) : undefined}
            roundNo={roundNo}
            tools={(
              <>
                {tool === "paint" ? (
                  <span className="flex items-center gap-1 border border-line bg-paper/90 px-1 py-0.5">
                    {["#f5d76e", "#e05a5a", "#5b8def", "#d9d9de"].map((colour) => (
                      <button key={colour} type="button" aria-label={`paint ${colour}`}
                        onClick={() => setPaintColor(colour)}
                        className={`h-3.5 w-3.5 border ${paintColor === colour ? "border-ink" : "border-line"}`}
                        style={{ background: colour }} />
                    ))}
                    <button type="button" className="px-0.5 text-micro text-muted hover:text-ink"
                      onClick={() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "z", ctrlKey: true }))}>undo</button>
                    <button type="button" className="px-0.5 text-micro text-muted hover:text-ink"
                      onClick={() => window.dispatchEvent(new CustomEvent("ia-paint-clear"))}>clear</button>
                  </span>
                ) : null}
                <button type="button" onClick={() => setRadarColour(!radarColour)}
                  className={`border px-1.5 py-0.5 text-micro ${radarColour ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title={radarColour ? "Radar: original colours (click for grey)" : "Radar: grey like cs2lens (click for colours)"}>
                  {radarColour ? "colour" : "grey"}
                </button>
                <button type="button" onClick={() => setTool(tool === "paint" ? "none" : "paint")}
                  className={`border px-1.5 py-0.5 text-micro ${tool === "paint" ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title="Paint (P)">✎</button>
                <button type="button" onClick={() => setTool(tool === "settings" ? "none" : "settings")}
                  className={`border px-1.5 py-0.5 text-micro ${tool === "settings" ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title="Replay settings">⚙</button>
                <button type="button" onClick={() => setTool(tool === "filter" ? "none" : "filter")}
                  className={`border px-1.5 py-0.5 text-micro ${tool === "filter" ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title="Round filter">⌁</button>
                {/* the only fullscreen control: it becomes the exit button inside fullscreen (§8.3) */}
                <button type="button" onClick={toggleFullscreen}
                  className={`border px-1.5 py-0.5 text-micro ${fullscreen ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title={fullscreen ? "Exit fullscreen (Esc)" : "Fullscreen (F)"}>
                  {fullscreen ? "Exit" : "⛶"}
                </button>
              </>
            )} />
          {tool === "settings" ? (
            <div className="absolute bottom-full right-0 z-30 mb-1 w-56 border border-line bg-paper/95 p-2 text-micro">
              <label className="flex items-center justify-between gap-2">
                <span className="text-muted">auto-play on round load</span>
                <input type="checkbox" checked={autoPlay} onChange={(event) => { setAutoPlay(event.target.checked); autoPlayRef.current = event.target.checked; }} />
              </label>
              <label className="mt-1 flex items-center justify-between gap-2">
                <span className="text-muted">default speed</span>
                <select value={speed} onChange={(event) => setSpeed(Number(event.target.value))}
                  className="border border-line bg-paper px-1 text-ink">
                  {SPEEDS.map((value) => <option key={value} value={value}>{value}x</option>)}
                </select>
              </label>
              <label className="mt-1 flex items-center justify-between gap-2">
                <span className="text-muted">compact round strip</span>
                <input type="checkbox" checked={compactRounds} onChange={(event) => setCompactRounds(event.target.checked)} />
              </label>
              <p className="mt-1 text-faint">space play · ←→ seek · ↑↓ rounds · L level · C setpos · Z reset · P paint · F fullscreen</p>
            </div>
          ) : null}
          {tool === "filter" ? (
            <div className="absolute bottom-full right-0 z-30 mb-1 w-44 border border-line bg-paper/95 p-2 text-micro">
              <p className="mb-1 text-muted">show rounds</p>
              {(["all", "CT", "T"] as const).map((value) => (
                <button key={value} type="button" onClick={() => setRoundFilter(value)}
                  className={`mr-1 border px-1.5 py-0.5 ${roundFilter === value ? "border-signal text-ink" : "border-line text-muted"}`}>
                  {value === "all" ? "all" : `${value} won`}
                </button>
              ))}
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
