"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";

import { useTeamLabel } from "@/components/team-names";
import { useQueryParam } from "@/lib/use-query";
import { api } from "@/lib/api";
import { API_URL } from "@/lib/env";
import {
  clock, firstTick, interpolate, interpolateAngle, lastTick, sampleAt, secondsAt,
  secondsFromTick, tickFromSeconds, weaponName as weaponById,
} from "@/lib/replay";
import {
  isLowerLevel, levelImage, loadRadars, meshUnit, radarBounds, radarFor, radarUnit,
} from "@/lib/replay-map";
import type {
  RadarEntry, RadarIndex,
} from "@/lib/replay-map";
import type {
  ReplayBombEvent, ReplayKill, ReplayResponse, ReplayRoundInfo, ReplayUtility, Round, WpResponse,
} from "@/lib/types";
import { deathNotices, weaponIcon, weaponName } from "@/lib/weapon-icons";

/**
 * 2D replay, visual spec v2 (docs/design/replay-standard.md §7).
 *
 * The HUD is one component for both modes: in the Replay tab it sits in the page, in fullscreen
 * (button / F, Esc leaves) the same markup fills the screen. State (round, time, speed, zoom)
 * lives in this component, so switching modes never resets playback.
 */

type Props = {
  matchId: string;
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

const sideColor = (side: Side) => (side === "T" ? "var(--color-terror)" : "var(--color-ct)");
const SIDE_HEX: Record<Side, string> = { T: "#ff9a4d", CT: "#6f9cff" };
const sideHex = (side: Side) => SIDE_HEX[side];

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
function grenadeIcon(kind: string): string | null {
  return weaponIcon({ smoke: "smokegrenade", molotov: "molotov", molly: "molotov",
    flash: "flashbang", he: "hegrenade", decoy: "decoy" }[kind] ?? kind);
}

function sideOfTeam(round: ReplayRoundInfo | Round, team: "a" | "b" | null): Side | null {
  if (!team || !round.ct_team) return null;
  return round.ct_team === team ? "CT" : "T";
}

function abbrev(name: string): string {
  const parts = name.trim().split(/\s+/);
  if (parts.length > 1) return parts.map((part) => part[0]).join("").slice(0, 3).toUpperCase();
  return name.slice(0, 3).toUpperCase();
}

/** Interpolate one column and convert to degrees; the caller keeps the last value on nulls. */
function columnAt(frames: ReplayResponse["frames"], label: string,
                  key: "x" | "y" | "z" | "yaw", tick: number): number | null {
  const player = frames.players.find((row) => row.label === label);
  if (!player) return null;
  const values = player[key] ?? [];
  return values.some((value) => value !== null)
    ? interpolate(sampleAt(frames.ticks, values as (number | null)[], tick))
    : null;
}

function pointOnPath(item: ReplayUtility, tick: number): [number, number, number] | null {
  const path = item.path;
  if (!path.length) return null;
  if (tick <= path[0][0]) return [path[0][1], path[0][2], path[0][3]];
  if (tick >= path[path.length - 1][0]) {
    const last = path[path.length - 1];
    return [last[1], last[2], last[3]];
  }
  for (let i = 1; i < path.length; i += 1) {
    if (tick <= path[i][0]) {
      const a = path[i - 1];
      const b = path[i];
      const f = b[0] === a[0] ? 0 : (tick - a[0]) / (b[0] - a[0]);
      return [a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f, a[3] + (b[3] - a[3]) * f];
    }
  }
  return null;
}

function blindAt(data: ReplayResponse, label: string, tick: number): boolean {
  return data.blinds.some((blind) => blind.victim === label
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
  onToggleFullscreen: () => void;
  fullscreen: boolean;
  hasLower: boolean;
  yourTeam: "a" | "b" | null;
  tickrate: number;
  iconRev: number;
  onZoom: (factor: number) => void;
};

function ReplayStage(props: StageProps) {
  const { data, tick, radars, zoom, pan, level, focus, onFocus, onHover, onToggleLevel,
    onToggleFullscreen, fullscreen, hasLower, yourTeam, tickrate, iconRev, onZoom } = props;
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const hits = useRef<{ label: string; x: number; y: number }[]>([]);

  const entry = radarFor(radars, data.map?.map);
  const plan = data.map;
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
  const meshUrl = !entry && plan ? `${API_URL}/maps/${plan.map}` : null;
  const meshImage = cachedImage(meshUrl);
  const [assetRev, setAssetRev] = useState(0);
  useEffect(() => {
    const url = radarSrc ?? meshUrl;
    if (!url) return;
    const image = new Image();
    image.src = url;
    image.onload = () => setAssetRev((value) => value + 1);
  }, [radarSrc, meshUrl]);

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
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      onZoom(event.deltaY < 0 ? 1.15 : 0.87);
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [onZoom]);

  // canvas draw
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !box.w || !box.h) return;
    const ratio = window.devicePixelRatio || 1;
    const size = Math.min(box.w, box.h);
    canvas.width = Math.floor(box.w * ratio);
    canvas.height = Math.floor(box.h * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, box.w, box.h);

    let drawW = box.w;
    let drawH = box.h;
    if (entry) {
      const [bx, by, bw, bh] = radarBounds(entry, shownLevel === "lower");
      const fit = Math.min(box.w / bw, box.h / bh);
      drawW = bw * fit;
      drawH = bh * fit;
    }
    const toScreen = (x: number, y: number) => {
      let unitX: number;
      let unitY: number;
      if (entry) {
        const unit = radarUnit(entry, x, y, shownLevel === "lower");
        unitX = unit.x;
        unitY = unit.y;
      } else if (plan) {
        const unit = meshUnit(plan, x, y);
        unitX = unit.x;
        unitY = unit.y;
      } else {
        return { x: 0, y: 0 };
      }
      return {
        x: (unitX - 0.5) * drawW * zoom + box.w / 2 + pan.x,
        y: (unitY - 0.5) * drawH * zoom + box.h / 2 + pan.y,
      };
    };
    const radiusPx = (world: number) => {
      if (entry) {
        const bounds = radarBounds(entry, shownLevel === "lower");
        return (world / entry.scale) * (drawW / bounds[2]) * zoom;
      }
      return (world / (plan?.span ?? 1)) * drawW * zoom;
    };

    const background = entry ? radarImage : meshImage;
    if (background && background.complete) {
      ctx.save();
      ctx.translate(box.w / 2 + pan.x, box.h / 2 + pan.y);
      ctx.scale(zoom, zoom);
      ctx.filter = "brightness(1.35) contrast(1.08)";
      ctx.drawImage(background, -size / 2, -size / 2, size, size);
      ctx.filter = "none";
      ctx.restore();
    } else {
      ctx.fillStyle = "#101014";
      ctx.fillRect(0, 0, box.w, box.h);
    }

    const seconds = secondsAt(data.round, tick, tickrate);
    const rate = tickrate;

    // ---- utility (real flight path, then the effect with its real lifetime)
    for (const item of data.utility) {
      const side = item.side === "a" ? sideOfTeam(data.round, "a") : sideOfTeam(data.round, "b");
      const colour = side ? sideHex(side) : "#c9c9d1";
      const inFlight = tick >= item.throw_tick && tick < item.detonate_tick;
      if (inFlight) {
        const point = pointOnPath(item, tick);
        if (!point) continue;
        const screen = toScreen(point[0], point[1]);
        const trail: { x: number; y: number }[] = [];
        for (const step of item.path) {
          if (step[0] <= tick && tick - step[0] <= rate * 1.6) {
            trail.push(toScreen(step[1], step[2]));
          }
        }
        if (trail.length > 1) {
          ctx.beginPath();
          ctx.strokeStyle = item.kind === "decoy" ? "rgba(120,230,150,0.5)" : "rgba(255,255,255,0.3)";
          ctx.lineWidth = 1.5;
          ctx.moveTo(trail[0].x, trail[0].y);
          for (const spot of trail.slice(1)) ctx.lineTo(spot.x, spot.y);
          ctx.stroke();
        }
        const icon = cachedImage(grenadeIcon(item.kind));
        if (icon) ctx.drawImage(icon, screen.x - 10, screen.y - 10, 20, 20);
        else {
          ctx.beginPath();
          ctx.fillStyle = "#fff";
          ctx.arc(screen.x, screen.y, 3, 0, Math.PI * 2);
          ctx.fill();
        }
        continue;
      }
      const burst = item.detonate_tick;
      if (item.kind === "flash" || item.kind === "he") {
        if (tick >= burst && tick <= burst + rate * 0.7) {
          const point = toScreen(item.x, item.y);
          const fraction = (tick - burst) / (rate * 0.7);
          const radius = radiusPx(item.kind === "flash" ? 170 : 120) * (0.4 + fraction);
          ctx.beginPath();
          ctx.fillStyle = item.kind === "flash"
            ? `rgba(255,255,255,${0.5 * (1 - fraction)})`
            : `rgba(255,150,60,${0.45 * (1 - fraction)})`;
          ctx.arc(point.x, point.y, radius, 0, Math.PI * 2);
          ctx.fill();
        }
        continue;
      }
      if (tick < item.start || tick > item.end) continue;
      const centre = toScreen(item.x, item.y);
      if (item.kind === "smoke") {
        const radius = radiusPx(item.r ?? 144);
        ctx.beginPath();
        ctx.fillStyle = "rgba(218,222,230,0.55)";
        ctx.arc(centre.x, centre.y, radius, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = colour;
        ctx.lineWidth = 1.5;
        ctx.stroke();
        const fraction = (item.end - tick) / Math.max(1, item.end - item.start);
        ctx.beginPath();
        ctx.strokeStyle = "rgba(255,255,255,0.85)";
        ctx.lineWidth = 3;
        ctx.arc(centre.x, centre.y, Math.max(6, radius * 0.42), -Math.PI / 2,
          -Math.PI / 2 + Math.PI * 2 * fraction);
        ctx.stroke();
        ctx.fillStyle = "#0b0b0c";
        ctx.font = "600 12px ui-sans-serif, system-ui";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(Math.ceil((item.end - tick) / rate)), centre.x, centre.y);
      } else if (item.kind === "molotov") {
        for (const [x, y] of item.points ?? []) {
          const point = toScreen(x, y);
          const radius = Math.max(8, radiusPx(item.points && item.points.length === 1
            ? (item.r ?? 150) : 55));
          const gradient = ctx.createRadialGradient(point.x, point.y, 0, point.x, point.y, radius);
          gradient.addColorStop(0, "rgba(255,120,40,0.55)");
          gradient.addColorStop(1, "rgba(255,60,20,0.08)");
          ctx.fillStyle = gradient;
          ctx.beginPath();
          ctx.arc(point.x, point.y, radius, 0, Math.PI * 2);
          ctx.fill();
        }
        const fraction = (item.end - tick) / Math.max(1, item.end - item.start);
        ctx.beginPath();
        ctx.strokeStyle = "rgba(255,190,120,0.9)";
        ctx.lineWidth = 3;
        ctx.arc(centre.x, centre.y, 16, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * fraction);
        ctx.stroke();
        ctx.fillStyle = "#fff3e6";
        ctx.font = "600 12px ui-sans-serif, system-ui";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(Math.ceil((item.end - tick) / rate)), centre.x, centre.y - 22);
        if (item.approx) {
          ctx.fillStyle = "rgba(255,220,180,0.7)";
          ctx.font = "10px ui-sans-serif, system-ui";
          ctx.fillText("~", centre.x + 12, centre.y + 18);
        }
      } else if (item.kind === "decoy") {
        const blink = Math.floor(seconds * 2) % 2 === 0;
        ctx.beginPath();
        ctx.fillStyle = blink ? "rgba(110,235,150,0.9)" : "rgba(110,235,150,0.25)";
        ctx.arc(centre.x, centre.y, 4, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    // ---- bomb
    if (data.bomb.length) {
      const path = data.bomb;
      let point = path[0];
      for (const row of path) if (row[0] <= tick) point = row;
      const planted = point[3] === 2 || (data.round.plant_tick !== null && tick >= data.round.plant_tick);
      const spot = toScreen(point[1], point[2]);
      const bombIcon = cachedImage("/killicons/c4.svg");
      if (bombIcon) ctx.drawImage(bombIcon, spot.x - 8, spot.y - 8, 16, 16);
      if (planted) {
        const elapsed = data.round.plant_tick ? (tick - data.round.plant_tick) / rate : 0;
        const left = Math.max(0, C4_SECONDS - elapsed);
        ctx.beginPath();
        ctx.strokeStyle = "rgba(255,90,70,0.9)";
        ctx.lineWidth = 3;
        ctx.arc(spot.x, spot.y, 16, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * (left / C4_SECONDS));
        ctx.stroke();
        ctx.fillStyle = "#ff6b5a";
        ctx.font = "600 11px ui-sans-serif, system-ui";
        ctx.textAlign = "center";
        ctx.fillText(clock(left), spot.x, spot.y + 26);
      }
    }

    // ---- kill lines for the last second
    for (const kill of data.kills) {
      const age = tick - kill.tick;
      if (age < 0 || age > rate) continue;
      if (kill.x === null || kill.y === null) continue;
      const attackerX = kill.attacker ? columnAt(data.frames, kill.attacker, "x", kill.tick) : null;
      const attackerY = kill.attacker ? columnAt(data.frames, kill.attacker, "y", kill.tick) : null;
      if (attackerX === null || attackerY === null) continue;
      const from = toScreen(attackerX, attackerY);
      const to = toScreen(kill.x, kill.y);
      ctx.beginPath();
      ctx.strokeStyle = `rgba(255,236,200,${0.85 * (1 - age / rate)})`;
      ctx.lineWidth = 1.6;
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
    }

    // ---- players
    const labels: { label: string; text: string; x: number; y: number; side: Side;
      dead: boolean; dim: boolean; hp: number; armor: number; money: number; weapon: string;
      place: string | null; blind: boolean; defusing: boolean; progress: number | null;
      bomb: boolean; scoped: boolean; weaponUrl: string | null }[] = [];
    hits.current = [];
    for (const player of data.frames.players) {
      if (!player.label || !player.team) continue;
      const side = sideOfTeam(data.round, player.team);
      if (!side) continue;
      const index = data.frames.ticks.reduce((best, value, at) => (value <= tick ? at : best), 0);
      const x = player.x[index];
      const y = player.y[index];
      if (x === null || y === null) continue;
      const alive = Boolean(player.alive[index]);
      const z = player.z?.[index] ?? 0;
      const isLower = isLowerLevel(entry, z);
      const otherLevel = lowerMap && entry?.lower_z !== null && isLower !== (shownLevel === "lower");
      const weapon = weaponById(data.weapons, player.weapon[index] ?? 0);
      labels.push({
        label: player.label, text: player.label, x, y, side, dead: !alive,
        dim: Boolean(otherLevel), hp: player.hp[index] ?? 0, armor: player.armor[index] ?? 0,
        money: player.money?.[index] ?? 0, weapon,
        place: player.place?.[index] ?? null,
        blind: blindAt(data, player.label, tick),
        defusing: Boolean((player.flags[index] ?? 0) & FLAG.defusing),
        progress: progressAt(data, player.label, tick, tickrate)?.fraction ?? null,
        bomb: Boolean((player.flags[index] ?? 0) & FLAG.has_bomb),
        scoped: Boolean((player.flags[index] ?? 0) & FLAG.scoped),
        weaponUrl: weaponIcon(weapon),
      });
      const screen = toScreen(x, y);
      hits.current.push({ label: player.label, x: screen.x, y: screen.y });
    }

    // label layout: dead players first, then alive, pushed up so pills do not overlap
    const sorted = [...labels].sort((a, b) => (a.dead === b.dead ? a.y - b.y : a.dead ? -1 : 1));
    const boxes: { left: number; right: number; top: number; bottom: number }[] = [];
    const zoomedOut = zoom < 1.08 || size < 520;
    for (const player of sorted) {
      const screen = toScreen(player.x, player.y);
      const alpha = player.dim ? 0.28 : 1;
      ctx.globalAlpha = alpha;
      if (player.dead) {
        ctx.strokeStyle = sideHex(player.side);
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(screen.x - 4, screen.y - 4);
        ctx.lineTo(screen.x + 4, screen.y + 4);
        ctx.moveTo(screen.x + 4, screen.y - 4);
        ctx.lineTo(screen.x - 4, screen.y + 4);
        ctx.stroke();
        ctx.globalAlpha = 1;
        continue;
      }
      // the frames carry the label; the display name comes from the round payload
      const full = data.players.find((row) => row.label === player.label)?.name ?? player.label;
      const text = zoomedOut ? shortName({ name: full, label: player.label }) : full;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const font = "600 11px ui-sans-serif, system-ui";
      ctx.font = font;
      const width = ctx.measureText(text).width + 12;
      const height = 16;
      const labelY = screen.y - 34;
      let top = labelY - height / 2;
      for (let guard = 0; guard < 8; guard += 1) {
        const collision = boxes.find((box) => Math.abs((box.top + box.bottom) / 2 - (top + height / 2)) < height + 2
          && screen.x + width / 2 > box.left && screen.x - width / 2 < box.right);
        if (!collision) break;
        top = collision.top - height - 2;
      }
      boxes.push({ left: screen.x - width / 2, right: screen.x + width / 2, top,
        bottom: top + height });
      // weapon icon above the pill
      const icon = cachedImage(player.weaponUrl);
      if (icon) ctx.drawImage(icon, screen.x - 11, top - 16, 22, 14);
      // name pill: side colour with dark text
      ctx.fillStyle = sideHex(player.side);
      ctx.beginPath();
      ctx.roundRect(screen.x - width / 2, top, width, height, 4);
      ctx.fill();
      ctx.fillStyle = "#0b0b0c";
      ctx.font = font;
      ctx.fillText(text, screen.x, top + height / 2 + 0.5);
      // bomb icon next to the pill
      if (player.bomb) {
        const bombIcon = cachedImage("/killicons/c4.svg");
        if (bombIcon) ctx.drawImage(bombIcon, screen.x + width / 2 + 2, top - 1, 14, 14);
      }
      // view cone / direction tick
      const yaw = columnAt(data.frames, player.label, "yaw", tick) ?? 0;
      const radians = (yaw * Math.PI) / 180;
      const dx = Math.cos(radians);
      const dy = -Math.sin(radians);
      const cone = ctx.createLinearGradient(screen.x, screen.y, screen.x + dx * 22,
        screen.y + dy * 22);
      cone.addColorStop(0, sideHex(player.side));
      cone.addColorStop(1, "rgba(0,0,0,0)");
      ctx.beginPath();
      ctx.moveTo(screen.x + dx * 6, screen.y + dy * 6);
      ctx.lineTo(screen.x + dx * 22 - dy * 5, screen.y + dy * 22 + dx * 5);
      ctx.lineTo(screen.x + dx * 22 + dy * 5, screen.y + dy * 22 - dx * 5);
      ctx.closePath();
      ctx.fillStyle = cone;
      ctx.fill();
      // dot
      ctx.beginPath();
      ctx.fillStyle = sideHex(player.side);
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.5;
      ctx.arc(screen.x, screen.y, player.label === focus ? 6.5 : 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      // blind ring
      if (player.blind) {
        ctx.beginPath();
        ctx.strokeStyle = "rgba(255,255,255,0.9)";
        ctx.lineWidth = 2;
        ctx.arc(screen.x, screen.y, 10, 0, Math.PI * 2);
        ctx.stroke();
      }
      // plant / defuse progress
      if (player.progress !== null) {
        ctx.beginPath();
        ctx.strokeStyle = player.defusing ? SIDE_HEX.CT : SIDE_HEX.T;
        ctx.lineWidth = 3;
        ctx.arc(screen.x, screen.y, 9, -Math.PI / 2,
          -Math.PI / 2 + Math.PI * 2 * Math.max(0, Math.min(1, player.progress)));
        ctx.stroke();
      }
      if (player.scoped) {
        ctx.beginPath();
        ctx.fillStyle = "rgba(255,255,255,0.6)";
        ctx.arc(screen.x + 7, screen.y - 7, 2, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
    }
    ctx.globalAlpha = 1;
  }, [data, tick, box, zoom, pan, level, focus, entry, plan, radarImage, meshImage, radars,
    shownLevel, lowerMap, tickrate, iconRev, assetRev]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onClick = (event: MouseEvent) => {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const hit = hits.current.find((row) => Math.hypot(row.x - x, row.y - y) < 14);
      onFocus(hit ? (focus === hit.label ? null : hit.label) : null);
    };
    const onMove = (event: MouseEvent) => {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const hit = hits.current.find((row) => Math.hypot(row.x - x, row.y - y) < 14);
      onHover(hit ? { label: hit.label, x, y } : null);
    };
    canvas.addEventListener("click", onClick);
    canvas.addEventListener("mousemove", onMove);
    return () => {
      canvas.removeEventListener("click", onClick);
      canvas.removeEventListener("mousemove", onMove);
    };
  }, [focus, onFocus, onHover]);

  return (
    <div className="relative flex min-h-0 flex-1 items-stretch justify-center gap-2">
      <div ref={wrapRef} className="relative flex min-h-0 min-w-0 flex-1 items-center justify-center">
        <canvas ref={canvasRef} className="block h-full w-full border border-line bg-paper-deep"
          aria-label={`Top-down replay of round ${data.round.round_no}`} />
        {/* clock, top-centre over the map */}
        <div className="pointer-events-none absolute left-1/2 top-1 -translate-x-1/2 border border-line bg-paper/85 px-2 py-0.5">
          <span className={`num text-caption ${data.round.plant_tick !== null && tick >= data.round.plant_tick ? "text-bad" : "text-ink"}`}>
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
        <button type="button" onClick={onToggleFullscreen}
          className="absolute right-1 top-1 border border-line bg-paper/85 px-2 py-1 text-micro text-muted hover:text-ink"
          title="Fullscreen (F) · Esc leaves">
          {fullscreen ? "Exit" : "Fullscreen"}
        </button>
        <span className="pointer-events-none absolute bottom-1 left-1 text-micro text-faint">
          {data.map?.map}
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
    .filter((kill) => kill.tick <= tick && tick - kill.tick <= 5 * rate)
    .slice(-5);
  if (!rows.length) return null;
  return (
    <ul className="pointer-events-none absolute right-1 top-8 w-[250px] space-y-0.5 text-right">
      {rows.map((kill) => {
        const age = (tick - kill.tick) / rate;
        return (
          <li key={`${kill.tick}-${kill.victim}`}
            className="flex items-center justify-end gap-1.5 text-caption [text-shadow:0_1px_2px_rgba(0,0,0,0.9)]"
            style={{ opacity: Math.max(0.15, 1 - age / 5) }}>
            <span style={{ color: sideColor(sideOfTeam(data.round, teams.get(kill.attacker ?? "") ?? null) ?? "T") }}>
              {display(kill.attacker)}
            </span>
            {weaponIcon(kill.weapon) ? (
              <img src={weaponIcon(kill.weapon)!} alt={weaponName(kill.weapon)} className="h-4 w-7 opacity-95" />
            ) : null}
            {deathNotices(kill).map((flag) => (
              <img key={flag} src={`/killicons/deathnotice/${flag}.svg`} alt={flag} className="h-3.5 w-3.5" />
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
  return (
    <aside className="flex w-[168px] shrink-0 flex-col justify-center gap-2 max-lg:w-full">
      <header className="flex items-center gap-1.5 text-caption">
        <span className="grid h-5 w-5 place-items-center text-micro font-bold text-paper"
          style={{ background: sideColor(side) }}>{side === "T" ? "T" : "CT"}</span>
        <span className="truncate text-ink">{title}</span>
        <span className="ml-auto border border-line px-1 text-micro text-muted">
          {winProbability === null ? "–" : `${winProbability}%`}
        </span>
        <span className="num text-body text-ink">{score}</span>
      </header>
      <ul className="space-y-1">
        {players.map((player) => (
          <li key={player.label}>
            <button type="button" onClick={() => onFocus(focus === player.label ? null : player.label)}
              className={`w-full border px-1.5 py-1 text-left transition-colors ${player.alive ? "border-line bg-raise/30 hover:bg-raise/60" : "border-transparent bg-white/[0.02] opacity-45"} ${focus === player.label ? "ring-1 ring-signal" : ""}`}>
              <div className="flex h-[18px] items-center gap-1" style={{ background: player.alive ? sideColor(side) : "transparent" }}>
                <span className="truncate px-1 text-micro font-semibold" style={{ color: player.alive ? "#0b0b0c" : "var(--color-muted)", textDecoration: player.alive ? "none" : "line-through" }}>
                  {player.name}
                </span>
                <span className="num ml-auto pr-1 text-micro" style={{ color: player.alive ? "#0b0b0c" : "var(--color-muted)", textDecoration: player.alive ? "none" : "line-through" }}>
                  {player.alive ? (player.money === null ? "–" : `$${player.money}`) : ""}
                </span>
              </div>
              <div className="mt-1 flex items-center gap-1 text-micro text-muted">
                {player.alive ? (
                  <>
                    <ArmorIcon helmet={player.helmet} value={player.armor} />
                    {player.weapon && weaponIcon(player.weapon) ? (
                      <img src={weaponIcon(player.weapon)!} alt={weaponName(player.weapon)} className="h-3.5 w-6" />
                    ) : null}
                    <span className="ml-auto flex items-center gap-0.5">
                      <UtilIcon kind="smoke" count={player.smoke} />
                      <UtilIcon kind="flash" count={player.flash} />
                      <UtilIcon kind="he" count={player.he} />
                      <UtilIcon kind="molly" count={player.molly} />
                      {player.kit ? <span className="border border-ct px-0.5 text-micro text-ct">kit</span> : null}
                      {player.bomb ? <img src="/killicons/c4.svg" alt="C4" className="h-3 w-3" /> : null}
                    </span>
                  </>
                ) : (
                  <span className="flex items-center gap-1">
                    <span>killed by</span>
                    {player.killerWeapon && weaponIcon(player.killerWeapon) ? (
                      <img src={weaponIcon(player.killerWeapon)!} alt={weaponName(player.killerWeapon)} className="h-3.5 w-6 opacity-80" />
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
      <svg viewBox="0 0 12 14" className="h-3.5 w-3" aria-hidden>
        <path d="M6 1 11 3v4c0 3-2.2 5.2-5 6-2.8-.8-5-3-5-6V3z"
          fill={value ? "var(--color-muted)" : "none"} stroke="var(--color-muted)" />
        {helmet ? <path d="M3 4h6" stroke="var(--color-paper)" strokeWidth="1.5" /> : null}
      </svg>
      {value ? <span className="num text-micro">{value}</span> : null}
    </span>
  );
}

function UtilIcon({ kind, count }: { kind: string; count: number | null }) {
  if (!count) return null;
  return (
    <span className="flex items-center" title={`${count} ${kind}`}>
      <img src={grenadeIcon(kind) ?? ""} alt={kind} className="h-3 w-3" />
      <span className="num text-micro">{count}</span>
    </span>
  );
}

// --------------------------------------------------------------------------- paint
type Stroke = { color: string; points: { x: number; y: number }[] };

/** Freehand paint over the map (replay-standard §3 P; Ctrl-Z / clear in the toolbar). */
function PaintLayer({ active, roundNo, color }: { active: boolean; roundNo: number; color: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [strokes, setStrokes] = useState<Stroke[]>([]);
  const drawing = useRef<Stroke | null>(null);
  const [_, setRev] = useState(0);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const draw = () => {
      const rect = canvas.getBoundingClientRect();
      const ratio = window.devicePixelRatio || 1;
      canvas.width = Math.max(1, Math.floor(rect.width * ratio));
      canvas.height = Math.max(1, Math.floor(rect.height * ratio));
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, rect.width, rect.height);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      for (const stroke of [...strokes, ...(drawing.current ? [drawing.current] : [])]) {
        if (stroke.points.length < 2) continue;
        ctx.beginPath();
        ctx.strokeStyle = stroke.color;
        ctx.lineWidth = 2.5;
        ctx.moveTo(stroke.points[0].x, stroke.points[0].y);
        for (const point of stroke.points.slice(1)) ctx.lineTo(point.x, point.y);
        ctx.stroke();
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        setStrokes((current) => current.slice(0, -1));
      }
    };
    window.addEventListener("keydown", onKey);
    const onClear = () => setStrokes([]);
    window.addEventListener("ia-paint-clear", onClear);
    return () => {
      observer.disconnect();
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("ia-paint-clear", onClear);
    };
  }, [strokes, roundNo, _]);

  if (!active) return null;
  const point = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  };
  return (
    <canvas ref={canvasRef}
      className="absolute inset-0 z-20 h-full w-full touch-none cursor-crosshair"
      onPointerDown={(event) => {
        event.currentTarget.setPointerCapture(event.pointerId);
        drawing.current = { color, points: [point(event)] };
        setRev((value) => value + 1);
      }}
      onPointerMove={(event) => {
        if (!drawing.current) return;
        drawing.current.points.push(point(event));
        setRev((value) => value + 1);
      }}
      onPointerUp={() => {
        const stroke = drawing.current;
        if (stroke && stroke.points.length > 1) {
          setStrokes((current) => [...current, stroke]);
        }
        drawing.current = null;
        setRev((value) => value + 1);
      }}
      onPointerLeave={() => {
        const stroke = drawing.current;
        if (stroke && stroke.points.length > 1) {
          setStrokes((current) => [...current, stroke]);
        }
        drawing.current = null;
      }} />
  );
}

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
              className={`num border py-0.5 text-micro ${compact ? "w-3 px-0" : "min-w-7 px-1"} ${round.round_no === current ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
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
  onSeek, onPlay, onSpeed, onStep, onFullscreen, fullscreen, onAsk, roundNo }: {
  tick: number; from: number; to: number; tickrate: number; freezeEnd: number | null;
  playing: boolean; speed: number;
  kills: ReplayKill[]; plant: number | null; defuse: number | null;
  onSeek: (tick: number) => void; onPlay: () => void; onSpeed: (speed: number) => void;
  onStep: (rounds: -1 | 1) => void; onFullscreen: () => void; fullscreen: boolean;
  onAsk?: () => void; roundNo: number }) {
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
        <span className="num w-12 text-right text-caption text-muted">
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
        <button type="button" onClick={onFullscreen} className="border border-line px-1.5 text-micro text-muted hover:text-ink" title="Fullscreen (F)">
          {fullscreen ? "⤢" : "⛶"}
        </button>
        {onAsk ? (
          <button type="button" onClick={onAsk} className="btn-line !px-2 !py-0.5 text-micro" title="Ask the coach about this moment">
            Ask
          </button>
        ) : null}
        <span className="num text-micro text-faint">R{roundNo}</span>
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- main
export function ReplayView({ matchId, rounds, yourTeam, tickrate, onAsk }: Props) {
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

  useEffect(() => {
    loadRadars().then(setRadars).catch(() => setRadars(null));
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
        setTick(start);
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

  // playback loop
  useEffect(() => {
    if (!playing || !data) return;
    let frame = 0;
    let last = performance.now();
    const loop = (now: number) => {
      const delta = (now - last) / 1000;
      last = now;
      setTick((current) => {
        const next = current + delta * tickrate * speed;
        if (next >= lastTick(data)) {
          setPlaying(false);
          return lastTick(data);
        }
        return next;
      });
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
    setTick(Math.min(lastTick(data), Math.max(from, next)));
    setPlaying(false);
  }, [data, from]);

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
      className={fullscreen
        ? "fixed inset-0 z-50 flex flex-col bg-paper p-2"
        : "rounded border border-line bg-paper/40 p-2"}>
      <div className={fullscreen ? "flex min-h-0 flex-1 flex-col" : "flex flex-col"}>
        <div className="mb-1 flex items-center justify-between gap-2 text-micro text-faint">
          <span>Round {roundNo} · {data.round.plant_site ? `site ${data.round.plant_site}` : "no plant"} · {Math.round(seconds)}s</span>
          <span className="hidden sm:inline">space play · ←→ 5 s · ↑↓ rounds · −+ speed · L level · C setpos · Z reset · F fullscreen</span>
        </div>
        <div className={fullscreen
          ? "grid min-h-0 flex-1 grid-cols-[168px_minmax(0,1fr)_168px] gap-2 max-lg:grid-cols-1 max-lg:overflow-y-auto"
          : "grid min-h-0 grid-cols-[168px_minmax(0,1fr)_168px] gap-2 max-lg:grid-cols-1"}>
          <div className="order-2 flex h-full min-h-0 flex-col justify-center lg:order-1">
            <TeamPanel title={teamLabel(tTeam ?? "a")} side="T" score={tTeam ? scores[tTeam] : 0}
              winProbability={wpAt(tTeam ?? "a")} players={panelPlayers(tTeam ?? "a")}
              focus={focus} onFocus={setFocus} />
          </div>
          <div className={`${layer} order-1 lg:order-2`}>
            <div className={fullscreen ? "relative flex min-h-0 flex-1" : "relative flex h-[calc(100vh-330px)] min-h-[380px] max-h-[72vh]"}>
              <ReplayStage data={data} tick={tick} radars={radars} zoom={zoom} pan={pan}
                level={level} focus={focus} onFocus={setFocus} onHover={setHover}
                onToggleLevel={(next) => setLevel(next)}
                onToggleFullscreen={toggleFullscreen} fullscreen={fullscreen}
                hasLower={Boolean(radarFor(radars, data.map?.map)?.lower_image)}
                yourTeam={yourTeam} tickrate={tickrate} iconRev={iconRev}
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
              <PaintLayer key={roundNo} active={tool === "paint"} roundNo={roundNo} color={paintColor} />
              <div className="absolute bottom-2 right-2 z-30 flex items-center gap-1">
                {tool === "paint" ? (
                  <div className="mr-1 flex items-center gap-1 border border-line bg-paper/90 p-1">
                    {["#f5d76e", "#e05a5a", "#5b8def", "#d9d9de"].map((colour) => (
                      <button key={colour} type="button" aria-label={`paint ${colour}`}
                        onClick={() => setPaintColor(colour)}
                        className={`h-4 w-4 border ${paintColor === colour ? "border-ink" : "border-line"}`}
                        style={{ background: colour }} />
                    ))}
                    <button type="button" className="px-1 text-micro text-muted hover:text-ink"
                      onClick={() => window.dispatchEvent(new KeyboardEvent("keydown", { key: "z", ctrlKey: true }))}>undo</button>
                    <button type="button" className="px-1 text-micro text-muted hover:text-ink"
                      onClick={() => window.dispatchEvent(new CustomEvent("ia-paint-clear"))}>clear</button>
                  </div>
                ) : null}
                <button type="button" onClick={() => setTool(tool === "paint" ? "none" : "paint")}
                  className={`border px-1.5 py-0.5 text-micro ${tool === "paint" ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title="Paint (P)">✎</button>
                <button type="button" onClick={() => setTool(tool === "settings" ? "none" : "settings")}
                  className={`border px-1.5 py-0.5 text-micro ${tool === "settings" ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title="Replay settings">⚙</button>
                <button type="button" onClick={() => setTool(tool === "filter" ? "none" : "filter")}
                  className={`border px-1.5 py-0.5 text-micro ${tool === "filter" ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
                  title="Round filter">⌁</button>
              </div>
              {tool === "settings" ? (
                <div className="absolute bottom-10 right-2 z-30 w-52 border border-line bg-paper/95 p-2 text-micro">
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
                <div className="absolute bottom-10 right-2 z-30 w-44 border border-line bg-paper/95 p-2 text-micro">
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
            <PlaybackBar tick={tick} from={from} to={to} tickrate={tickrate} freezeEnd={data.round.freeze_end_tick} playing={playing}
              speed={speed} kills={data.kills} plant={data.round.plant_tick}
              defuse={data.round.defuse_tick} onSeek={seek} onPlay={() => setPlaying((value) => !value)}
              onSpeed={setSpeed} onStep={(step) => goRound(roundNo + step)}
              onFullscreen={toggleFullscreen} fullscreen={fullscreen}
              onAsk={onAsk ? () => onAsk(roundNo, Math.round(seconds)) : undefined}
              roundNo={roundNo} />
          </div>
          <div className="order-3 flex h-full min-h-0 flex-col justify-center">
            <TeamPanel title={teamLabel(ctTeam ?? "b")} side="CT" score={ctTeam ? scores[ctTeam] : 0}
              winProbability={wpAt(ctTeam ?? "b")} players={panelPlayers(ctTeam ?? "b")}
              focus={focus} onFocus={setFocus} />
          </div>
        </div>
        <div className="mt-1 border-t border-line pt-1">
          <RoundStrip rounds={rounds.filter((round) => roundFilter === "all" || round.winner_side === roundFilter)} current={roundNo} compact={compactRounds} onPick={goRound} />
        </div>
      </div>
    </div>
  );
}
