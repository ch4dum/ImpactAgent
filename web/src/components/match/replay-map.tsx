"use client";

/**
 * The 2D replay map as SVG (replay-standard §8.7).
 *
 * The radar is an `<img>` at its native resolution (greyscale through a CSS filter) and everything
 * on top - player markers, name pills, weapon / grenade icons, smoke and fire, tracers, throw arcs,
 * kill lines, paint - lives in ONE `<svg>` whose viewBox is the stage box. Zoom and pan are a single
 * `radarView()` applied to both layers, so they can never drift apart. Nothing with text or an icon
 * is drawn into a canvas any more.
 *
 * Per frame the overlay is updated from `requestAnimationFrame` by writing SVG attributes (never by
 * re-rendering React), so React only renders when the round, zoom, level or focus changes.
 */

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import type { ReplayResponse, ReplayUtility } from "@/lib/types";
import { iconBox, iconPaths, loadIconPaths, type IconPath } from "@/lib/icon-paths";
import { condensedFamily } from "@/components/match/replay-view";
import {
  isLowerLevel, radarView, viewImageRect, viewPixels, viewRadius, viewWorld,
  type RadarEntry, type RadarView,
} from "@/lib/replay-map";
import { iconStem } from "@/lib/weapon-icons";
import { C4_SECONDS, bombProgress, roundClock, weaponName as weaponById } from "@/lib/replay";
import {
  FIRE_RADIUS, RELEASE_SECONDS, fireScale, gripHeight, gripOffset, gripPlacement, grenadeStem,
  gunTrack, mapLabel, markerLayers, playerPose,
} from "@/lib/replay-marker";

type Side = "T" | "CT";

const SIDE_HEX: Record<Side, string> = { T: "#ff9a4d", CT: "#6f9cff" };
const PILL_HEX: Record<Side, string> = { T: "#a05320", CT: "#2f4d88" };
const BOMB_CARRIER = "#b4401c";
const FLAG = { defusing: 4, blind: 8, has_bomb: 16, scoped: 2 };
const MUZZLE_LENGTH = 50;
const WEAPON_ICON_H = 11;
const WEAPON_ICON_FILL = "#9a9a9a";
const PILL_H = 14;
const PILL_FONT = 11;
const GRENADE_ICON: Record<string, string> = {
  smoke: "smokegrenade", flash: "flashbang", he: "hegrenade", molotov: "molotov", decoy: "decoy",
};

// --------------------------------------------------------------------------- helpers

const sideOfTeam = (round: { ct_team?: string | null }, team: "a" | "b" | null): Side | null => {
  if (!team || !round.ct_team) return null;
  return round.ct_team === team ? "CT" : "T";
};

const withAlpha = (hex: string, alpha: number): string => {
  const value = hex.replace("#", "");
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${Math.max(0, Math.min(1, alpha)).toFixed(3)})`;
};

const f = (value: number) => Math.round(value * 100) / 100;

function columnAt(frames: ReplayResponse["frames"], label: string, column: "x" | "y" | "yaw",
                  tick: number): number | null {
  const player = frames.players.find((row) => row.label === label);
  if (!player) return null;
  const ticks = frames.ticks;
  let index = 0;
  for (let at = 0; at < ticks.length; at += 1) if (ticks[at] <= tick) index = at;
  const value = (player[column] as (number | null)[])[index];
  return value === null || value === undefined ? null : value;
}

function pointOnPath(item: ReplayUtility, tick: number): [number, number, number] | null {
  const path = item.path;
  if (!path.length) return null;
  const first = path[0];
  if (tick <= first[0]) return [first[1], first[2], first[3]];
  for (let index = 1; index < path.length; index += 1) {
    const [aTick, ax, ay, az] = path[index - 1];
    const [bTick, bx, by, bz] = path[index];
    if (tick <= bTick) {
      const span = Math.max(1, bTick - aTick);
      const t = Math.max(0, Math.min(1, (tick - aTick) / span));
      return [ax + (bx - ax) * t, ay + (by - ay) * t, az + (bz - az) * t];
    }
  }
  const last = path[path.length - 1];
  return [last[1], last[2], last[3]];
}

const blindAt = (data: ReplayResponse, label: string, tick: number): boolean =>
  data.blinds.some((blind) => blind.victim === label && tick >= blind.tick && tick <= blind.end);


/** Screen point -> radar image pixel of the current view (the inverse of `viewPixels`). */
function toImage(view: RadarView, spot: { x: number; y: number }): { x: number; y: number } {
  return { x: (spot.x - view.x) / view.scale + view.crop[0], y: (spot.y - view.y) / view.scale + view.crop[1] };
}

/** Inline SVG icon markup: width always follows the file's own aspect ratio (§8.7). */
function iconMarkup(stem: string | null | undefined, x: number, y: number, height: number,
                    fill: string, extra = ""): string {
  const box = iconBox(stem, height);
  if (!box) return "";
  return `<svg x="${f(x - box.width / 2)}" y="${f(y - box.height / 2)}" width="${f(box.width)}"`
    + ` height="${f(box.height)}" viewBox="${box.viewBox}" preserveAspectRatio="xMidYMid meet"`
    + ` fill="${fill}" ${extra}><g>${box.body}</g></svg>`;
}

export type ReplayMapProps = {
  data: ReplayResponse;
  entry: RadarEntry | null;
  radarSrc: string | null;
  lower: boolean;
  box: { w: number; h: number };
  zoom: number;
  pan: { x: number; y: number };
  colour: boolean;
  focus: string | null;
  tickRef: React.RefObject<number>;
  hits: React.RefObject<{ label: string; x: number; y: number }[]>;
  paint: { active: boolean; colour: string; roundNo: number };
  onFocus: (label: string | null) => void;
  onHover: (spot: { label: string; x: number; y: number } | null) => void;
};

type Slot = {
  group: SVGGElement;
  dead: SVGPathElement;
  alive: SVGGElement;
  layers: [SVGPathElement, SVGPathElement, SVGPathElement];
  weapon: SVGSVGElement;
  weaponBody: SVGGElement;
  pill: SVGRectElement;
  text: SVGTextElement;
  gripHolder: SVGGElement;
  grip: SVGSVGElement;
  gripBody: SVGGElement;
  blind: SVGCircleElement;
  progress: SVGPathElement;
  scoped: SVGCircleElement;
};

const SVG_NS = "http://www.w3.org/2000/svg";

function make<K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string>):
  SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

export function ReplayMap(props: ReplayMapProps) {
  const { data, entry, radarSrc, lower, box, zoom, pan, colour, focus, tickRef, hits, paint,
    onFocus, onHover } = props;
  const hostRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const fxRef = useRef<SVGGElement>(null);
  const playerRef = useRef<SVGGElement>(null);
  const paintRef = useRef<SVGGElement>(null);
  const slots = useRef(new Map<string, Slot>());
  const [icons, setIcons] = useState<Record<string, IconPath>>(iconPaths());
  // paint strokes are stored in RADAR IMAGE PIXELS, so zoom / pan keep them on the map (R239)
  const [strokes, setStrokes] = useState<{ color: string; points: { x: number; y: number }[] }[]>([]);
  const [live, setLive] = useState<{ color: string; points: { x: number; y: number }[] } | null>(null);
  const drawing = useRef<{ color: string; points: { x: number; y: number }[] } | null>(null);
  const paintActive = useRef(paint.active);
  useEffect(() => {
    paintActive.current = paint.active;
  }, [paint.active]);

  // the frame loop reads the latest view state without re-subscribing (a ref written in an effect)
  const state = useRef({ zoom, pan, colour, focus, lower, box });
  useEffect(() => {
    state.current = { zoom, pan, colour, focus, lower, box };
  }, [zoom, pan, colour, focus, lower, box]);

  useEffect(() => {
    if (Object.keys(icons).length) return;
    let cancelled = false;
    void loadIconPaths().then((loaded) => {
      if (!cancelled) setIcons({ ...loaded });
    });
    return () => {
      cancelled = true;
    };
  }, [icons]);

  // ---------------------------------------------------------------- player slots (once per data)
  const players = useMemo(
    () => data.frames.players.filter((row) => row.label && row.team), [data.frames.players]);

  useLayoutEffect(() => {
    const host = playerRef.current;
    if (!host) return;
    host.innerHTML = "";
    slots.current.clear();
    for (const player of players) {
      const label = player.label;
      const side = sideOfTeam(data.round, player.team);
      if (!label || !side) continue;
      const group = make("g", { class: "player" });
      const dead = make("path", {
        d: "M-3.2 -3.2 L3.2 3.2 M3.2 -3.2 L-3.2 3.2", fill: "none",
        stroke: SIDE_HEX[side], "stroke-width": "1.6", "stroke-linecap": "round",
        opacity: "0.55", display: "none" });
      const alive = make("g", {});
      const start = markerLayers(0, 8);
      const shadow = make("path", {
        d: start.shadow.d, transform: start.shadow.transform, fill: "rgba(0,0,0,0.38)",
        filter: "url(#ia-marker-shadow)" });
      const ring = make("path", { d: start.ring.d, transform: start.ring.transform, fill: "#ffffff" });
      const fill = make("path", {
        d: start.fill.d, transform: start.fill.transform, fill: SIDE_HEX[side] });
      const weapon = make("svg", {
        width: "0", height: "0", viewBox: "0 0 1 1", preserveAspectRatio: "xMidYMid meet",
        fill: WEAPON_ICON_FILL, opacity: "0.75" });
      const weaponBody = make("g", {});
      weapon.append(weaponBody);
      // the hand: a group rotated by the yaw holding a side-coloured, white-outlined icon (§8.8)
      const gripHolder = make("g", { visibility: "hidden", filter: "url(#ia-grip-shadow)" });
      const grip = make("svg", {
        width: "0", height: "0", viewBox: "0 0 1 1", preserveAspectRatio: "xMidYMid meet",
        fill: SIDE_HEX[side], stroke: "#ffffff", "stroke-linejoin": "round",
        "paint-order": "stroke", overflow: "visible" });
      const gripBody = make("g", {});
      grip.append(gripBody);
      gripHolder.append(grip);
      const pill = make("rect", {
        height: String(PILL_H), rx: "2", fill: PILL_HEX[side], width: "0" });
      const text = make("text", {
        fill: "#ffffff", "font-size": String(PILL_FONT), "font-weight": "500",
        "font-family": condensedFamily(), "text-anchor": "middle", "dominant-baseline": "central" });
      // the same name the team panels show, never the P# label (§8.10)
      text.textContent = mapLabel(data.players.find((row) => row.label === label), label);
      text.dataset.label = label;
      const blind = make("circle", {
        r: "12", fill: "none", stroke: "rgba(255,255,255,0.9)", "stroke-width": "2",
        visibility: "hidden" });
      const progress = make("path", {
        fill: "none", stroke: SIDE_HEX.CT, "stroke-width": "3", visibility: "hidden" });
      const scoped = make("circle", {
        r: "2", fill: "rgba(255,255,255,0.7)", visibility: "hidden" });
      alive.append(shadow, ring, fill, gripHolder, pill, text, weapon, blind, progress, scoped);
      group.append(dead, alive);
      host.append(group);
      slots.current.set(label, {
        group, dead, alive, layers: [shadow, ring, fill], weapon, weaponBody, pill, text,
        gripHolder, grip, gripBody, blind, progress, scoped });
    }
  }, [players, data.round, data.players]);

  // pill width from the rendered text (once per round / font load, not per frame)
  const measure = useCallback(() => {
    for (const slot of slots.current.values()) {
      let width = 0;
      try {
        width = slot.text.getComputedTextLength();
      } catch {
        width = 0;
      }
      slot.pill.setAttribute("width", String(Math.round((width || 40) + 8)));
      slot.pill.dataset.width = String(Math.round((width || 40) + 8));
    }
  }, []);

  useEffect(() => {
    measure();
    const fonts = (document as Document & { fonts?: FontFaceSet }).fonts;
    void fonts?.ready.then(() => measure()).catch(() => undefined);
  }, [measure, icons, players]);

  // --------------------------------------------------------------------------- paint layer
  const view = useMemo(() => (entry ? radarView(entry, lower, box.w, box.h, zoom, pan) : null),
    [entry, lower, box.w, box.h, zoom, pan]);
  useLayoutEffect(() => {
    const host = paintRef.current;
    if (!host) return;
    host.innerHTML = "";
    if (!view) return;
    for (const stroke of live ? [...strokes, live] : strokes) {
      if (stroke.points.length < 2) continue;
      const d = stroke.points.map((point, index) => {
        const spot = viewPixels(view, point.x, point.y);
        return `${index ? "L" : "M"} ${f(spot.x)} ${f(spot.y)}`;
      }).join(" ");
      host.append(make("path", {
        d, fill: "none", stroke: stroke.color, "stroke-width": "2.5",
        "stroke-linecap": "round", "stroke-linejoin": "round" }));
    }
  }, [strokes, live, view]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // undo a stroke only while painting, and never inside a text field (review R234)
      if (!paintActive.current) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, select, [contenteditable=''], [contenteditable='true']")) {
        return;
      }
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "z") {
        event.preventDefault();
        setStrokes((current) => current.slice(0, -1));
      }
    };
    const onClear = () => setStrokes([]);
    window.addEventListener("keydown", onKey);
    window.addEventListener("ia-paint-clear", onClear);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("ia-paint-clear", onClear);
    };
  }, []);

  // a new round starts with a clean paint layer
  const strokeRound = useRef(data.round.round_no);
  useEffect(() => {
    if (strokeRound.current === data.round.round_no) return;
    strokeRound.current = data.round.round_no;
    setStrokes([]);
  }, [data.round.round_no]);

  // --------------------------------------------------------------------------- the frame loop
  useEffect(() => {
    let frame = 0;
    let last = 0;
    const render = () => {
      const current = state.current;
      const tick = tickRef.current ?? 0;
      const view: RadarView | null = entry
        ? radarView(entry, current.lower, current.box.w, current.box.h, current.zoom, current.pan)
        : null;
      const image = imgRef.current;
      if (image) {
        if (view) {
          // the whole image, shifted by the crop origin, so its crop lands on the view (§8.10)
          const rect = viewImageRect(view);
          image.style.display = "block";
          image.style.left = `${rect.x}px`;
          image.style.top = `${rect.y}px`;
          image.style.width = `${rect.width}px`;
          image.style.height = `${rect.height}px`;
        } else {
          image.style.display = "none";
        }
      }
      const toScreen = (x: number, y: number) => (view ? viewWorld(view, x, y) : { x: 0, y: 0 });
      const radiusPx = (world: number) => (view ? viewRadius(view, world) : 0);
      const iconsNow = iconPaths();
      drawFx(fxRef.current, {
        data, tick, toScreen, radiusPx, icons: iconsNow,
      });
      drawPlayers(playerRef.current, slots.current, {
        data, tick, toScreen, icons: iconsNow, focus: current.focus, hits: hits.current,
        otherLevel: (z) => Boolean(entry && entry.lower_z !== null && z !== null
          && isLowerLevel(entry, z) !== current.lower),
      });
    };
    const loop = (now: number) => {
      // the SVG is cheap to update; the React tree is not touched here at all (§8.7)
      if (now - last > 8) {
        last = now;
        render();
      }
      frame = requestAnimationFrame(loop);
    };
    render();
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [data, entry, tickRef, hits]);

  // a zoom / pan / colour change re-renders immediately (not only on the next frame)
  useEffect(() => {
    const image = imgRef.current;
    if (image) image.style.filter = colour ? "none" : "grayscale(1) brightness(1.05) contrast(1.02)";
  }, [colour]);

  const point = (event: { currentTarget: SVGSVGElement; clientX: number; clientY: number }) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  };

  return (
    <div ref={hostRef} className="absolute inset-0 overflow-hidden bg-paper-deep">
      <img ref={imgRef} alt="" draggable={false} src={radarSrc ?? undefined}
        className="pointer-events-none absolute select-none"
        style={{ objectFit: "fill", imageRendering: "auto" }} />
      <svg viewBox={`0 0 ${box.w} ${box.h}`} className="absolute inset-0 h-full w-full"
        aria-label={`Top-down replay of round ${data.round.round_no}`}
        onPointerDown={(event) => {
          if (!paint.active || !view) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          drawing.current = { color: paint.colour, points: [toImage(view, point(event))] };
          setLive({ ...drawing.current, points: [...drawing.current.points] });
        }}
        onPointerMove={(event) => {
          if (!paint.active || !drawing.current || !view) return;
          drawing.current.points.push(toImage(view, point(event)));
          // the stroke being drawn is visible while the pointer moves (R239)
          setLive({ ...drawing.current, points: [...drawing.current.points] });
        }}
        onPointerUp={() => {
          const stroke = drawing.current;
          drawing.current = null;
          setLive(null);
          if (stroke && stroke.points.length > 1) setStrokes((current) => [...current, stroke]);
        }}
        onClick={(event) => {
          if (paint.active) return;
          const spot = point(event);
          const hit = hits.current?.find(
            (row) => Math.hypot(row.x - spot.x, row.y - spot.y) < 14);
          onFocus(hit ? (hit.label === focus ? null : hit.label) : null);
        }}
        onMouseMove={(event) => {
          if (paint.active) {
            onHover(null);
            return;
          }
          const spot = point(event);
          const hit = hits.current?.find(
            (row) => Math.hypot(row.x - spot.x, row.y - spot.y) < 14);
          onHover(hit ? { label: hit.label, x: spot.x, y: spot.y } : null);
        }}>
        <defs>
          <filter id="ia-marker-shadow" x="-50%" y="-50%" width="200%" height="200%">
            <feGaussianBlur stdDeviation="0.8" />
          </filter>
          <filter id="ia-grip-shadow" x="-50%" y="-50%" width="200%" height="200%">
            <feDropShadow dx="0.6" dy="0.9" stdDeviation="0.6" floodColor="#000" floodOpacity="0.35" />
          </filter>
        </defs>
        <g ref={fxRef} />
        <g ref={playerRef} />
        <g ref={paintRef} pointerEvents="none" />
      </svg>
    </div>
  );
}

// --------------------------------------------------------------------------- fx (per frame)

type FxArgs = {
  data: ReplayResponse;
  tick: number;
  toScreen: (x: number, y: number) => { x: number; y: number };
  radiusPx: (world: number) => number;
  icons: Record<string, IconPath>;
};

function drawFx(host: SVGGElement | null, args: FxArgs): void {
  if (!host) return;
  const { data, tick, toScreen, radiusPx } = args;
  const rate = data.round.tickrate || 64;
  const parts: string[] = [];
  const seconds = (tick - (data.round.freeze_end_tick ?? tick)) / rate;

  for (const item of data.utility) {
    const side = sideOfTeam(data.round, item.side);
    const tint = side ? SIDE_HEX[side] : "#c9c9d1";
    const inFlight = tick >= item.throw_tick && tick < item.detonate_tick;
    if (inFlight) {
      const point = pointOnPath(item, tick);
      if (point) {
        parts.push(tracerMarkup(item, tick, toScreen, 0.9, tint));
        const screen = toScreen(point[0], point[1]);
        // the icon that was in the hand slides onto the real path (§8.8: no jump, no pop)
        const stem = thrownStem(data, item);
        const release = Math.min(1, (tick - item.throw_tick) / (rate * RELEASE_SECONDS));
        const yaw = item.thrower ? columnAt(data.frames, item.thrower, "yaw", item.throw_tick) : null;
        const origin = item.thrower ? columnAt(data.frames, item.thrower, "x", item.throw_tick) : null;
        const originY = item.thrower ? columnAt(data.frames, item.thrower, "y", item.throw_tick) : null;
        let at = screen;
        let turn = 0;
        if (release < 1 && yaw !== null && origin !== null && originY !== null) {
          const dot = toScreen(origin, originY);
          const hand = gripOffset(yaw, 8);
          const from = { x: dot.x + hand.x, y: dot.y + hand.y };
          at = { x: from.x + (screen.x - from.x) * release, y: from.y + (screen.y - from.y) * release };
          turn = (90 - yaw) * (1 - release);
        }
        const height = gripHeight(8);
        const box = iconBox(stem, height, args.icons);
        if (box) {
          const vbH = Number(box.viewBox.split(/\s+/)[3]) || height;
          parts.push(`<g class="thrown" transform="translate(${f(at.x)} ${f(at.y)}) rotate(${f(turn)})" `
            + `filter="url(#ia-grip-shadow)">${iconMarkup(stem, 0, 0, height, tint,
              `stroke="#ffffff" stroke-width="${f((1.4 * vbH) / height)}" paint-order="stroke" `
              + `stroke-linejoin="round" overflow="visible"`)}</g>`);
        }
      }
      continue;
    }
    const landed = item.detonate_tick;
    if (tick >= landed && tick <= landed + rate * 1.2) {
      const alpha = 0.75 * (1 - (tick - landed) / (rate * 1.2));
      const last = item.path[item.path.length - 1]?.[0] ?? tick;
      parts.push(tracerMarkup(item, Math.min(tick, last), toScreen, alpha, tint));
    }
    if (item.kind === "flash" || item.kind === "he") {
      if (tick >= landed && tick <= landed + rate * 0.7) {
        const point = toScreen(item.x, item.y);
        const fraction = (tick - landed) / (rate * 0.7);
        const radius = radiusPx(item.kind === "flash" ? 170 : 120) * (0.4 + fraction);
        parts.push(`<circle cx="${f(point.x)}" cy="${f(point.y)}" r="${f(radius)}" fill="${
          item.kind === "flash" ? withAlpha("#ffffff", 0.5 * (1 - fraction))
            : withAlpha(tint, 0.35 * (1 - fraction))}" />`);
      }
      continue;
    }
    if (tick < item.start || tick > item.end) continue;
    const centre = toScreen(item.x, item.y);
    const left = Math.max(0, (item.end - tick) / rate);
    if (item.kind === "smoke") {
      const radius = radiusPx(item.r ?? 144);
      const fraction = (item.end - tick) / Math.max(1, item.end - item.start);
      parts.push(`<circle cx="${f(centre.x)}" cy="${f(centre.y)}" r="${f(radius)}" `
        + `fill="rgba(218,222,230,0.55)" stroke="${tint}" stroke-width="1.6" />`);
      parts.push(ringArc(centre.x, centre.y, Math.max(6, radius * 0.42), fraction, tint, 2.4, 0.9));
      parts.push(countdown(centre.x, centre.y, Math.ceil(left)));
    } else if (item.kind === "molotov") {
      // §8.10: ONE disc filled with fire (orange core -> red rim), growing in and shrinking out
      const span = Math.max(1, item.end - item.start);
      const scale = fireScale(tick, item.start, item.end, rate);
      const fieldR = Math.max(6, radiusPx(FIRE_RADIUS) * scale);
      parts.push(`<circle class="fire" cx="${f(centre.x)}" cy="${f(centre.y)}" r="${f(fieldR)}" `
        + `fill="url(#ia-fire)" stroke="${withAlpha(tint, 0.6)}" stroke-width="1.4" />`);
      // ticks over ticks: `left` is in seconds (review R235)
      parts.push(ringArc(centre.x, centre.y, 16, (item.end - tick) / span, tint, 2, 0.9));
      parts.push(countdown(centre.x, centre.y, Math.ceil(left)));
    } else if (item.kind === "decoy") {
      const blink = Math.floor(seconds * 2) % 2 === 0;
      parts.push(`<circle cx="${f(centre.x)}" cy="${f(centre.y)}" r="4" fill="${
        withAlpha(tint, blink ? 0.9 : 0.25)}" />`);
    }
  }

  // bomb
  if (data.bomb.length) {
    let point = data.bomb[0];
    for (const row of data.bomb) if (row[0] <= tick) point = row;
    const planted = point[3] === 2
      || (data.round.plant_tick !== null && tick >= data.round.plant_tick);
    const spot = toScreen(point[1], point[2]);
    parts.push(iconMarkup("c4", spot.x, spot.y, 16, "#ffffff"));
    if (planted && data.round.plant_tick !== null) {
      // the C4 timer stops at the defuse / round end (review R213)
      const left = roundClock(data.round, tick, rate).seconds;
      parts.push(ringArc(spot.x, spot.y, 16, left / C4_SECONDS, "#ff5a46", 3, 0.9));
      parts.push(`<text x="${f(spot.x)}" y="${f(spot.y + 26)}" fill="#ff6b5a" `
        + `font-size="11" font-weight="600" font-family="${condensedFamily()}" `
        + `text-anchor="middle">${clockText(left)}</text>`);
    }
  }

  // kill lines (1 s)
  for (const kill of data.kills) {
    const age = tick - kill.tick;
    if (age < 0 || age > rate || kill.x === null || kill.y === null) continue;
    const ax = kill.attacker ? columnAt(data.frames, kill.attacker, "x", kill.tick) : null;
    const ay = kill.attacker ? columnAt(data.frames, kill.attacker, "y", kill.tick) : null;
    if (ax === null || ay === null) continue;
    const from = toScreen(ax, ay);
    const to = toScreen(kill.x, kill.y);
    parts.push(`<line x1="${f(from.x)}" y1="${f(from.y)}" x2="${f(to.x)}" y2="${f(to.y)}" `
      + `stroke="rgba(255,236,200,${f(0.85 * (1 - age / rate))})" stroke-width="1.6" />`);
  }

  // gunfire: one short dashed tracer per bullet (§8.5)
  const life = rate * 0.25;
  for (const shot of data.shots ?? []) {
    const age = tick - shot.tick;
    if (age < 0 || age > life) continue;
    const ox = columnAt(data.frames, shot.a, "x", shot.tick);
    const oy = columnAt(data.frames, shot.a, "y", shot.tick);
    if (ox === null || oy === null) continue;
    const yaw = columnAt(data.frames, shot.a, "yaw", shot.tick) ?? 0;
    const radians = (yaw * Math.PI) / 180;
    const dx = Math.cos(radians);
    const dy = -Math.sin(radians);
    const start = toScreen(ox, oy);
    const side = sideOfTeam(data.round,
      data.players.find((row) => row.label === shot.a)?.team ?? null) ?? "T";
    parts.push(`<line x1="${f(start.x + dx * 6)}" y1="${f(start.y + dy * 6)}" `
      + `x2="${f(start.x + dx * MUZZLE_LENGTH)}" y2="${f(start.y + dy * MUZZLE_LENGTH)}" `
      + `stroke="${withAlpha(SIDE_HEX[side], 0.95 * (1 - age / life))}" stroke-width="1.4" `
      + `stroke-dasharray="4 3" />`);
  }

  host.innerHTML = `<defs>`
    // owner 2026-11-23: "too glaring" - soft, translucent fire so the radar still reads through
    + `<radialGradient id="ia-fire"><stop offset="0" stop-color="#f0a25a" stop-opacity="0.42" />`
    + `<stop offset="0.6" stop-color="#e46a32" stop-opacity="0.34" />`
    + `<stop offset="1" stop-color="#c4382a" stop-opacity="0.28" /></radialGradient>`
    + `</defs>${parts.join("")}`;
}


/** The icon of a thrown grenade: what the thrower held at the throw (incendiary vs molotov), else
 * the kind's own icon. */
function thrownStem(data: ReplayResponse, item: ReplayUtility): string {
  const fallback = GRENADE_ICON[item.kind] ?? item.kind;
  if (!item.thrower) return fallback;
  const player = data.frames.players.find((row) => row.label === item.thrower);
  if (!player) return fallback;
  let index = 0;
  for (let at = 0; at < data.frames.ticks.length; at += 1) {
    if (data.frames.ticks[at] <= item.throw_tick) index = at;
  }
  for (let at = index; at >= Math.max(0, index - 8); at -= 1) {
    const held = grenadeStem(String(weaponById(data.weapons, player.weapon[at] ?? 0) ?? ""));
    if (held && GRENADE_FAMILY[held] === item.kind) return held;
  }
  return fallback;
}

const GRENADE_FAMILY: Record<string, string> = {
  smokegrenade: "smoke", flashbang: "flash", hegrenade: "he", molotov: "molotov",
  incgrenade: "molotov", decoy: "decoy",
};

function tracerMarkup(item: ReplayUtility, tick: number,
                      toScreen: (x: number, y: number) => { x: number; y: number },
                      alpha: number, colour: string): string {
  const path = item.path;
  if (path.length < 2 || alpha <= 0.02) return "";
  const points: string[] = [];
  for (const step of path) {
    if (step[0] > tick) break;
    const spot = toScreen(step[1], step[2]);
    points.push(`${f(spot.x)} ${f(spot.y)}`);
  }
  if (points.length < 2) return "";
  return `<polyline points="${points.map((pair) => pair.replace(" ", ",")).join(" ")}" `
    + `fill="none" stroke="${withAlpha(colour, alpha)}" stroke-width="1.6" `
    + `stroke-dasharray="5 4" />`;
}

function ringArc(cx: number, cy: number, radius: number, fraction: number, colour: string,
                 width: number, alpha: number): string {
  const clamped = Math.max(0, Math.min(1, fraction));
  const angle = clamped * Math.PI * 2;
  const x = cx + Math.sin(angle) * radius;
  const y = cy - Math.cos(angle) * radius;
  const large = angle > Math.PI ? 1 : 0;
  return `<path d="M ${f(cx)} ${f(cy - radius)} A ${f(radius)} ${f(radius)} 0 ${large} 1 `
    + `${f(x)} ${f(y)}" fill="none" stroke="${withAlpha(colour, alpha)}" stroke-width="${width}" />`;
}

function countdown(x: number, y: number, seconds: number): string {
  return `<text x="${f(x)}" y="${f(y)}" fill="#f3efe6" font-size="12" font-weight="500" `
    + `font-family="${condensedFamily()}" text-anchor="middle" dominant-baseline="central">`
    + `${Math.max(0, seconds)}</text>`;
}

function clockText(seconds: number): string {
  const whole = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

// --------------------------------------------------------------------------- players (per frame)

type PlayerArgs = {
  data: ReplayResponse;
  tick: number;
  toScreen: (x: number, y: number) => { x: number; y: number };
  icons: Record<string, IconPath>;
  focus: string | null;
  hits: { label: string; x: number; y: number }[];
  /** true when a z is on the level that is NOT shown */
  otherLevel: (z: number | null) => boolean;
};

function drawPlayers(host: SVGGElement | null, slots: Map<string, Slot>, args: PlayerArgs): void {
  if (!host) return;
  const { data, tick, toScreen, icons, focus, hits } = args;
  const rate = data.round.tickrate || 64;
  hits.length = 0;
  for (const player of data.frames.players) {
    const label = player.label;
    if (!label) continue;
    const slot = slots.get(label);
    if (!slot || !player.team) continue;
    const side = sideOfTeam(data.round, player.team);
    if (!side) continue;
    // exact-tick pose: interpolated between the 8 Hz samples (R237)
    const pose = playerPose(player, data.frames.ticks, tick);
    const index = pose.index;
    const x = pose.x;
    const y = pose.y;
    if (x === null || y === null) {
      slot.group.setAttribute("display", "none");
      continue;
    }
    slot.group.removeAttribute("display");
    const alive = Boolean(player.alive[index]);
    const screen = toScreen(x, y);
    slot.group.setAttribute("transform", `translate(${f(screen.x)} ${f(screen.y)})`);
    // a player on the other level of nuke / vertigo / train is dimmed (replay-standard §2)
    slot.group.setAttribute("opacity", args.otherLevel(pose.z) ? "0.28" : "1");
    hits.push({ label, x: screen.x, y: screen.y });
    if (!alive) {
      // display (not visibility): an SVG child with visibility="visible" still shows inside a
      // hidden parent, which left the blind ring of a player killed while flashed on the map
      slot.alive.setAttribute("display", "none");
      slot.dead.removeAttribute("display");
      continue;
    }
    slot.alive.removeAttribute("display");
    slot.dead.setAttribute("display", "none");
    const yaw = pose.yaw;
    const flags = player.flags[index] ?? 0;
    const bomb = Boolean(flags & FLAG.has_bomb);
    const colour = bomb ? BOMB_CARRIER : SIDE_HEX[side];
    const radius = label === focus ? 8.5 : 8;
    // three layers, one rotation, one centre; only the shadow is offset (§8.10)
    const layers = markerLayers(yaw, radius);
    const [shadow, ring, fill] = slot.layers;
    shadow.setAttribute("d", layers.shadow.d);
    shadow.setAttribute("transform", layers.shadow.transform);
    ring.setAttribute("d", layers.ring.d);
    ring.setAttribute("transform", layers.ring.transform);
    fill.setAttribute("d", layers.fill.d);
    fill.setAttribute("transform", layers.fill.transform);
    fill.setAttribute("fill", colour);
    slot.pill.setAttribute("fill", bomb ? BOMB_CARRIER : PILL_HEX[side]);
    const width = Number(slot.pill.dataset.width ?? 40);
    const top = -(radius + 5 + PILL_H);
    slot.pill.setAttribute("x", String(-Math.round(width / 2)));
    slot.pill.setAttribute("y", String(Math.round(top)));
    slot.text.setAttribute("y", String(Math.round(top + PILL_H / 2)));
    // weapon icon above the pill: always the player's gun, never the grenade in hand (§8.8)
    const active = String(weaponById(data.weapons, player.weapon[index] ?? 0) ?? "");
    const gunStem = gunFor(data, label, index);
    const box = iconBox(gunStem, WEAPON_ICON_H, icons);
    if (box && gunStem) {
      slot.weapon.setAttribute("visibility", "visible");
      slot.weapon.setAttribute("x", String(f(-box.width / 2)));
      slot.weapon.setAttribute("y", String(f(top - box.height - 2)));
      slot.weapon.setAttribute("width", String(f(box.width)));
      slot.weapon.setAttribute("height", String(f(box.height)));
      slot.weapon.setAttribute("viewBox", box.viewBox);
      if (slot.weaponBody.dataset.stem !== gunStem) {
        slot.weaponBody.innerHTML = box.body;
        slot.weaponBody.dataset.stem = gunStem;
      }
    } else {
      slot.weapon.setAttribute("visibility", "hidden");
    }
    // grenade in hand: right hand, front-side of the dot, rotating with the yaw (§8.8). Hidden
    // once the throw left the hand - the flying icon takes over from the same spot.
    const held = grenadeStem(active);
    const justThrown = data.utility.some((item) => item.thrower === label
      && tick >= item.throw_tick && tick < item.throw_tick + rate * 0.6);
    const grip = held && !justThrown ? iconBox(held, gripHeight(radius), icons) : null;
    if (grip && held) {
      slot.gripHolder.setAttribute("visibility", "visible");
      slot.gripHolder.setAttribute("transform", gripPlacement(yaw, radius));
      slot.gripHolder.dataset.stem = held;
      slot.grip.setAttribute("x", String(f(-grip.width / 2)));
      slot.grip.setAttribute("y", String(f(-grip.height / 2)));
      slot.grip.setAttribute("width", String(f(grip.width)));
      slot.grip.setAttribute("height", String(f(grip.height)));
      slot.grip.setAttribute("viewBox", grip.viewBox);
      // ~1 px white outline on screen whatever the icon's own viewBox scale is
      const vbH = Number(grip.viewBox.split(/\s+/)[3]) || grip.height;
      slot.grip.setAttribute("stroke-width", String(f((1.4 * vbH) / grip.height)));
      if (slot.gripBody.dataset.stem !== held) {
        slot.gripBody.innerHTML = grip.body;
        slot.gripBody.dataset.stem = held;
      }
    } else {
      slot.gripHolder.setAttribute("visibility", "hidden");
      slot.gripHolder.dataset.stem = "";
    }
    slot.blind.setAttribute("visibility", blindAt(data, label, tick) ? "visible" : "hidden");
    const progress = bombProgress(data.bomb_events ?? [], data.round, label, tick, rate);
    if (progress) {
      const angle = Math.max(0, Math.min(1, progress.fraction)) * Math.PI * 2;
      const r = radius + 4;
      slot.progress.setAttribute("d",
        `M 0 ${f(-r)} A ${f(r)} ${f(r)} 0 ${angle > Math.PI ? 1 : 0} 1 `
        + `${f(Math.sin(angle) * r)} ${f(-Math.cos(angle) * r)}`);
      slot.progress.setAttribute("stroke", progress.kind === "defuse" ? SIDE_HEX.CT : SIDE_HEX.T);
      slot.progress.setAttribute("visibility", "visible");
    } else {
      slot.progress.setAttribute("visibility", "hidden");
    }
    slot.scoped.setAttribute("visibility", (flags & FLAG.scoped) ? "visible" : "hidden");
    slot.scoped.setAttribute("cx", String(radius + 3));
    slot.scoped.setAttribute("cy", String(-(radius + 3)));
  }
}

/**
 * The icon stem of the gun a player carries at each frame (§8.8): the active weapon when it is a
 * gun, else the last gun held, else the next gun they pick up this round (a round can start with
 * the knife or a grenade out). Never a grenade, a knife or the bomb; null when no gun is known.
 */
const gunCache = new WeakMap<ReplayResponse, Map<string, (string | null)[]>>();

function gunFor(data: ReplayResponse, label: string, index: number): string | null {
  let perPlayer = gunCache.get(data);
  if (!perPlayer) {
    perPlayer = new Map();
    gunCache.set(data, perPlayer);
  }
  let guns = perPlayer.get(label);
  if (!guns) {
    const player = data.frames.players.find((row) => row.label === label);
    const stems = (player?.weapon ?? []).map((weaponId) =>
      iconStem(String(weaponById(data.weapons, weaponId ?? 0) ?? "")));
    guns = gunTrack(stems);
    perPlayer.set(label, guns);
  }
  return guns[index] ?? null;
}
