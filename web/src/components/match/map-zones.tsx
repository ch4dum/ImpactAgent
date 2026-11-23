"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";

import { api } from "@/lib/api";
import type { PlayerRow } from "@/lib/match";
import {
  drawRadar, loadRadars, RADAR_FILTER, radarFor, radarView, viewUnit, viewWorld,
} from "@/lib/replay-map";
import type { RadarIndex, RadarView } from "@/lib/replay-map";
import { condensedFont, ensureCondensedFont } from "@/components/match/replay-view";
import type { ZoneShape, ZoneStat, ZonesFile, ZonesResponse } from "@/lib/types";
import {
  kdColours, loadZones, pickZone, visibleOverlays, zoneAnchor, zoneBox, zonePath,
} from "@/lib/zones";

type Props = {
  matchId: string;
  map: string;
  rows: PlayerRow[];
  youKey: string | null;
  onReplay: (roundNo: number, seconds?: number) => void;
};

const SIDES = [["all", "All sides"], ["T", "T"], ["CT", "CT"]] as const;
const PHASES = [["all", "All phases"], ["pre", "Pre-plant"], ["post", "Post-plant"]] as const;
const ECONOMIES = [["all", "All buys"], ["pistol", "Pistol"], ["eco", "Eco"],
  ["semi-eco", "Semi-eco"], ["force", "Force"], ["full", "Full buy"]] as const;

const GOOD = "#8fd6a0";
const BAD = "#ff7a7a";
const INK = "#f3efe6";

function Select({ label, value, onChange, options }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly (readonly [string, string])[];
}) {
  return (
    <label className="flex items-center gap-1.5 text-caption text-dim">
      {label}
      <select value={value} onChange={(event) => onChange(event.target.value)}
        className="h-7 border border-line bg-paper px-1.5 text-caption text-ink outline-none">
        {options.map(([key, text]) => (
          <option key={key} value={key} className="bg-paper">{text}</option>
        ))}
      </select>
    </label>
  );
}

/**
 * Map Zones (replay-standard §9, following the sitemap's page): the real radar, one polygon per
 * in-game callout built from the nav mesh, filled by K/D, one centred label per zone, the kill /
 * death dots of a clicked zone and the clickable "zones by share" list. Wheel zoom / drag pan like
 * the replay; the whole tab fits the viewport without scrolling.
 */
export function MapZones({ matchId, map, rows, youKey, onReplay }: Props) {
  const [side, setSide] = useState("all");
  const [phase, setPhase] = useState("all");
  const [economy, setEconomy] = useState("all");
  const [scope, setScope] = useState<"me" | "team">("team");
  const [playerKey, setPlayerKey] = useState(youKey ?? rows[0]?.key ?? "");
  const [data, setData] = useState<ZonesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [zones, setZones] = useState<ZonesFile | null>(null);
  const [radars, setRadars] = useState<RadarIndex | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [hover, setHover] = useState<{ name: string; x: number; y: number } | null>(null);
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [box, setBox] = useState({ w: 0, h: 0 });
  const [colour, setColour] = useState(false);
  const [hudHeight, setHudHeight] = useState<number | null>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const shellRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const hits = useRef<{ name: string; x: number; y: number }[]>([]);
  const drag = useRef<{ x: number; y: number; panX: number; panY: number } | null>(null);
  const [, setFontRev] = useState(0);
  const [assetRev, setAssetRev] = useState(0);

  const player = rows.find((row) => row.key === playerKey) ?? rows[0] ?? null;
  const label = player?.player.label ?? null;
  const entry = radarFor(radars, map);

  useEffect(() => {
    loadRadars().then(setRadars).catch(() => setRadars(null));
    loadZones(map).then(setZones).catch(() => setZones(null));
    void ensureCondensedFont().then(() => setAssetRev((value) => value + 1));
  }, [map]);

  useEffect(() => {
    if (!label) return;
    let cancelled = false;
    const params = new URLSearchParams({ side, phase, economy, scope, label });
    api<ZonesResponse>(`/matches/${matchId}/zones?${params.toString()}`)
      .then((body) => {
        if (cancelled) return;
        setData(body);
        setError(null);
      })
      .catch(() => {
        if (!cancelled) setError("The zone table could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [matchId, side, phase, economy, scope, label]);

  useEffect(() => {
    const node = wrapRef.current;
    if (!node) return;
    const observer = new ResizeObserver(() => {
      const rect = node.getBoundingClientRect();
      setBox({ w: Math.max(120, Math.floor(rect.width)), h: Math.max(120, Math.floor(rect.height)) });
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  // the tab fills the viewport without scrolling (§9)
  useEffect(() => {
    let frame = 0;
    let left = 120;
    const tick = () => {
      const node = shellRef.current;
      if (node) {
        // phones stack and scroll (review R225): the viewport-filling height is for lg+ only
        const next = window.innerWidth >= 1024
          ? Math.max(480, Math.round(window.innerHeight - node.getBoundingClientRect().top - 56))
          : null;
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
  }, []);

  // wheel zoom: a native non-passive listener, so the page does not scroll too (review R224)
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

  const stats = useMemo(() => {
    const map2 = new Map<string, ZoneStat>();
    for (const zone of data?.zones ?? []) map2.set(zone.name, zone);
    return map2;
  }, [data]);

  const zone = useMemo(() => (selected ? stats.get(selected) ?? null : null), [selected, stats]);

  // canvas: radar, polygons, one label per zone that fits, the selected zone's dots
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !box.w || !box.h) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.floor(box.w * ratio);
    canvas.height = Math.floor(box.h * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, box.w, box.h);
    ctx.fillStyle = "#101014";
    ctx.fillRect(0, 0, box.w, box.h);
    if (!entry) return;

    const view = radarView(entry, false, box.w, box.h, zoom, pan);
    const image = new Image();
    const radar = radarImages.get(entry.image);
    if (radar && radar.complete) drawRadar(ctx, radar, view, colour, RADAR_FILTER.greyBright);
    else {
      image.src = `/${entry.image}`;
      image.onload = () => {
        radarImages.set(entry.image, image);
        setAssetRev((value) => value + 1);
      };
    }

    const toScreen = (x: number, y: number) => viewWorld(view, x, y);
    const pathFor = (zoneShape: ZoneShape) =>
      zonePath(zoneShape, entry.width, entry.height, (px, py) => {
        const point = viewUnit(view, px / entry.width, py / entry.height);
        return point;
      });

    // fills, lightest first so a big zone never hides a small one
    const ordered = Object.entries(zones?.places ?? {}).sort((a, b) => {
      const areaA = a[1].areas ?? 0;
      const areaB = b[1].areas ?? 0;
      return areaB - areaA;
    });
    const overlays = visibleOverlays(zones?.places, (name) => (stats.get(name)?.events ?? 0) > 0);
    for (const [name, zoneShape] of ordered) {
      if (!zoneShape.polygons.length) continue;     // only an overlay (under another floor)
      const stat = stats.get(name);
      const colours = kdColours(stat?.kd ?? null);
      const path = pathFor(zoneShape);
      ctx.save();
      if (stat && stat.events > 0) {
        ctx.fillStyle = colours.fill;
        ctx.fill(path, "evenodd");
      } else if (selected === name) {
        ctx.fillStyle = "rgba(243,239,230,0.08)";   // a selected zone without events still shows
        ctx.fill(path, "evenodd");
      }
      // a canvas cannot read CSS variables: the ink colour is spelled out (review R223)
      ctx.lineJoin = "round";            // smoothed outlines: no mitred spike at a corner
      ctx.lineCap = "round";
      ctx.strokeStyle = selected === name ? INK : colours.stroke;
      ctx.lineWidth = selected === name ? 2 : 1;
      ctx.stroke(path);
      ctx.restore();
    }

    // lower-floor callouts with events: their own blocks on top, thin dashed edge (grid style)
    for (const [name, overlay] of Object.entries(overlays)) {
      const stat = stats.get(name);
      const colours = kdColours(stat?.kd ?? null);
      const path = pathFor(overlay);
      ctx.save();
      ctx.fillStyle = colours.fill;
      ctx.fill(path, "evenodd");
      ctx.setLineDash([4, 3]);
      ctx.lineJoin = "round";
      ctx.strokeStyle = selected === name ? INK : colours.stroke;
      ctx.lineWidth = selected === name ? 1.5 : 1;
      ctx.stroke(path);
      ctx.restore();
    }

    // labels: only where the pill fits inside the polygon box and nothing overlaps
    const placed: { l: number; r: number; t: number; b: number }[] = [];
    hits.current = [];
    if (!zones?.places || !Object.keys(zones.places).length) {
      // no polygon file for this map (review R226): a labelled dot at each callout's centre
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (const stat of stats.values()) {
        if (stat.events === 0 && stat.name !== selected) continue;
        const centre = toScreen(stat.x, stat.y);
        hits.current.push({ name: stat.name, x: centre.x, y: centre.y });
        const colours = kdColours(stat.kd);
        ctx.beginPath();
        ctx.fillStyle = colours.fill;
        ctx.strokeStyle = stat.name === selected ? INK : colours.stroke;
        ctx.lineWidth = stat.name === selected ? 2 : 1;
        ctx.arc(centre.x, centre.y, 7 + Math.min(14, stat.events), 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = "#f3efe6";
        ctx.font = condensedFont(12, 600);
        ctx.fillText(stat.name, centre.x, centre.y);
      }
    }
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const [name, placeShape] of Object.entries(zones?.places ?? {})) {
      const stat = stats.get(name);
      if (!stat || stat.events === 0) continue;
      // a lower-floor callout is labelled on its overlay
      const zoneShape = overlays[name] ?? placeShape;
      if (!zoneShape.polygons.length) continue;
      const [anchorX, anchorY] = zoneAnchor(zoneShape);
      const centre = viewUnit(view, anchorX, anchorY);
      const bounds = zoneBox(zoneShape);
      const topLeft = viewUnit(view, bounds.x, bounds.y);
      const bottomRight = viewUnit(view, bounds.x + bounds.w, bounds.y + bounds.h);
      const width = bottomRight.x - topLeft.x;
      const height = bottomRight.y - topLeft.y;
      hits.current.push({ name, x: centre.x, y: centre.y });
      const labelText = name;
      const share = `${Math.round((stat.share ?? 0) * 100)}%`;
      const kd = stat.kd === null ? "–" : stat.kd.toFixed(2);
      const text = `${share} · ${kd}`;
      ctx.font = condensedFont(13, 600);
      const textWidth = Math.max(ctx.measureText(labelText).width, ctx.measureText(text).width) + 8;
      const textHeight = 26;
      const fits = width >= textWidth && height >= textHeight;
      const overlaps = placed.some((box) => centre.x + textWidth / 2 > box.l
        && centre.x - textWidth / 2 < box.r && centre.y + textHeight / 2 > box.t
        && centre.y - textHeight / 2 < box.b);
      const shown = name === selected || (fits && !overlaps);
      if (!shown) {
        // too small at this zoom: a dot marks it, the name appears on hover
        ctx.beginPath();
        ctx.fillStyle = "rgba(243,239,230,0.55)";
        ctx.arc(centre.x, centre.y, 1.6, 0, Math.PI * 2);
        ctx.fill();
        continue;
      }
      placed.push({ l: centre.x - textWidth / 2, r: centre.x + textWidth / 2,
        t: centre.y - textHeight / 2, b: centre.y + textHeight / 2 });
      ctx.font = condensedFont(13, 600);
      if (name === selected) {
        ctx.fillStyle = "rgba(11,11,12,0.72)";
        ctx.beginPath();
        ctx.roundRect(centre.x - textWidth / 2, centre.y - textHeight / 2, textWidth, textHeight, 3);
        ctx.fill();
      }
      ctx.fillStyle = "#f3efe6";
      ctx.fillText(labelText, centre.x, centre.y - 5);
      ctx.fillStyle = "rgba(243,239,230,0.78)";
      ctx.font = condensedFont(12, 500);
      ctx.fillText(text, centre.x, centre.y + 7);
    }

    // the clicked zone's events: ● our kill, ○ victim, red ● our death, red ○ killer
    if (zone) {
      for (const point of zone.points) {
        if (point.x === null || point.y === null) continue;
        const spot = toScreen(point.x, point.y);
        const dotColour = point.kind === "kill" ? GOOD : BAD;
        if (point.x2 !== undefined && point.x2 !== null && point.y2 !== undefined && point.y2 !== null) {
          const other = toScreen(point.x2, point.y2);
          ctx.save();
          ctx.strokeStyle = point.kind === "kill" ? "rgba(143,214,160,0.4)" : "rgba(255,122,122,0.4)";
          ctx.setLineDash([3, 3]);
          ctx.beginPath();
          ctx.moveTo(spot.x, spot.y);
          ctx.lineTo(other.x, other.y);
          ctx.stroke();
          ctx.restore();
          ctx.beginPath();
          ctx.strokeStyle = dotColour;
          ctx.lineWidth = 1.6;
          ctx.arc(other.x, other.y, 4, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.beginPath();
        ctx.fillStyle = dotColour;
        ctx.strokeStyle = "rgba(11,11,12,0.8)";
        ctx.lineWidth = 1;
        ctx.arc(spot.x, spot.y, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    }
  }, [box, zoom, pan, entry, zones, stats, selected, zone, colour, assetRev]);

  const pick = useCallback((clientX: number, clientY: number) => {
    if (!canvasRef.current || !entry) return null;
    const rect = canvasRef.current.getBoundingClientRect();
    const view = radarView(entry, false, box.w, box.h, zoom, pan);
    const screen = { x: clientX - rect.left, y: clientY - rect.top };
    const overlays = visibleOverlays(zones?.places, (name) => (stats.get(name)?.events ?? 0) > 0);
    return pickZone(zones?.places, hits.current, unitFromScreen(view, screen.x, screen.y), screen,
      16, overlays);
  }, [box, entry, pan, stats, zoom, zones]);

  const onPointerMove = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    if (drag.current) {
      setPan({
        x: drag.current.panX + (event.clientX - drag.current.x),
        y: drag.current.panY + (event.clientY - drag.current.y),
      });
      return;
    }
    const name = pick(event.clientX, event.clientY);
    const rect = event.currentTarget.getBoundingClientRect();
    setHover(name ? { name, x: event.clientX - rect.left, y: event.clientY - rect.top } : null);
  };

  if (error) return <p className="border-t border-line py-6 text-body text-muted">{error}</p>;

  const withEvents = (data?.zones ?? []).filter((zone) => zone.events > 0);
  const selectedStat = zone;
  const hoverStat = hover ? stats.get(hover.name) : null;

  return (
    <div ref={shellRef} className="flex min-h-0 flex-col"
      style={hudHeight === null ? undefined : { height: hudHeight }}>
      <div className="flex flex-wrap items-end justify-between gap-2 border-b border-line pb-2">
        <div>
          <h2 className="display text-figure text-ink sm:text-display-sm">Map Zones</h2>
          <p className="text-caption text-dim">
            {zones?.places && Object.keys(zones.places).length
              ? "real callout polygons from the game’s nav mesh"
              : "callout centres (no polygon file for this map yet)"} · fill = K/D in that zone
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
          <Select label="Side" value={side} onChange={setSide} options={SIDES} />
          <Select label="Phase" value={phase} onChange={setPhase} options={PHASES} />
          <Select label="Economy" value={economy} onChange={setEconomy} options={ECONOMIES} />
          <Select label="Scope" value={scope} onChange={(value) => setScope(value as "me" | "team")}
            options={[["team", "Team"], ["me", "Me"]] as const} />
          <Select label="Player" value={playerKey} onChange={setPlayerKey}
            options={rows.map((row) => [row.key, row.player.name] as const)} />
        </div>
      </div>

      <div className="grid min-h-0 flex-1 gap-3 pt-2 lg:grid-cols-[minmax(0,1fr)_280px]">
        <div ref={wrapRef} className="relative aspect-square min-h-[320px] flex-1 overflow-hidden border border-line bg-paper-deep lg:aspect-auto">
          <canvas ref={canvasRef} className="block h-full w-full touch-none"
            style={{ cursor: hover ? "pointer" : "grab" }}
            aria-label={`${map} callouts`}
            onPointerDown={(event) => {
              event.currentTarget.setPointerCapture(event.pointerId);
              drag.current = { x: event.clientX, y: event.clientY, panX: pan.x, panY: pan.y };
            }}
            onPointerUp={(event) => {
              const moved = drag.current
                ? Math.hypot(event.clientX - drag.current.x, event.clientY - drag.current.y)
                : 0;
              drag.current = null;
              if (moved < 4) {
                const name = pick(event.clientX, event.clientY);
                setSelected((current) => (name && name === current ? null : name));
              }
            }}
            onPointerMove={onPointerMove}
            onPointerLeave={() => {
              drag.current = null;
              setHover(null);
            }} />
          <div className="absolute bottom-1.5 right-1.5 flex items-center gap-1">
            <button type="button" onClick={() => setColour(!colour)}
              className={`border px-1.5 py-0.5 text-micro ${colour ? "border-signal text-ink" : "border-line text-muted hover:text-ink"}`}
              title={colour ? "Radar: original colours" : "Radar: grey like cs2lens"}>
              {colour ? "colour" : "grey"}
            </button>
            <button type="button" onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }}
              className="border border-line px-1.5 py-0.5 text-micro text-muted hover:text-ink"
              title="Reset zoom (Z)">reset</button>
          </div>
          {hover && hoverStat ? (
            <div className="pointer-events-none absolute z-10 w-40 border border-line bg-paper/95 p-1.5 text-micro"
              style={{ left: Math.min(hover.x + 12, Math.max(0, box.w - 170)), top: hover.y + 12 }}>
              <div className="text-ink">{hover.name}</div>
              <div className="mt-0.5 flex items-center justify-between text-dim">
                <span>{hoverStat.events} events</span>
                <span className="num">{Math.round(hoverStat.share * 100)}%</span>
              </div>
              <div className="flex items-center justify-between text-dim">
                <span>{hoverStat.kills} kills · {hoverStat.deaths} deaths</span>
                <span className="num">K/D {hoverStat.kd === null ? "–" : hoverStat.kd.toFixed(2)}</span>
              </div>
            </div>
          ) : null}
        </div>

        <aside className="min-w-0 text-caption lg:overflow-y-auto">
          <p className="text-dim">
            {data ? `${data.events} events · ${data.kills} kills · ${data.deaths} deaths` : "loading…"}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-micro text-dim">
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full" style={{ background: "#3f9b57" }} /> above 1.0
            </span>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full" style={{ background: "#b08b28" }} /> even
            </span>
            <span className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-full" style={{ background: "#a8453f" }} /> below 1.0
            </span>
          </div>
          <p className="mt-1 text-micro leading-relaxed text-dim">
            No population benchmark yet, so the colour is our own rule around K/D 1.0; a callout with
            no event stays unfilled.
          </p>

          <div className="mt-2 border-t border-line pt-2">
            <h3 className="text-body text-ink">
              {selected ? selected : "Zones by share"}
            </h3>
            {selected && selectedStat ? (
              <>
                <p className="mt-0.5 flex items-baseline gap-2 text-caption text-dim">
                  <span className="num text-ink">{Math.round(selectedStat.share * 100)}%</span>
                  <span>{selectedStat.kills} kills · {selectedStat.deaths} deaths</span>
                  <span className="num ml-auto">K/D {selectedStat.kd === null ? "–" : selectedStat.kd.toFixed(2)}</span>
                </p>
                <p className="mt-1 flex items-center gap-2 text-micro text-dim">
                  <span className="flex items-center gap-1">
                    <span className="h-2 w-2 rounded-full" style={{ background: GOOD }} /> our kill
                    <span className="ml-1 h-2 w-2 rounded-full border" style={{ borderColor: GOOD }} /> victim
                  </span>
                  <span className="flex items-center gap-1">
                    <span className="h-2 w-2 rounded-full" style={{ background: BAD }} /> our death
                    <span className="ml-1 h-2 w-2 rounded-full border" style={{ borderColor: BAD }} /> killer
                  </span>
                </p>
                <ul className="mt-1.5 max-h-64 space-y-1 overflow-y-auto pr-1">
                  {selectedStat.points.map((point) => (
                    <li key={`${point.round_no}-${point.tick}-${point.kind}`}>
                      <button type="button"
                        onClick={() => onReplay(point.round_no, point.second ?? undefined)}
                        className="chip-round"
                        title={`round ${point.round_no}${point.second !== null && point.second !== undefined ? ` at ${point.second}s` : ""}`}>
                        R{point.round_no} ·{" "}
                        <span className={point.kind === "kill" ? "text-good" : "text-bad"}>
                          {point.kind === "kill" ? "kill" : "death"}
                        </span>
                        {point.headshot ? " · hs" : ""}
                      </button>
                    </li>
                  ))}
                </ul>
                <button type="button" onClick={() => setSelected(null)}
                  className="mt-1.5 text-micro text-muted underline-offset-2 hover:text-ink hover:underline">
                  clear selection
                </button>
              </>
            ) : (
              <ul className="mt-1 space-y-0.5">
                {withEvents.map((entry2) => (
                  <li key={entry2.name}>
                    <button type="button" onClick={() => setSelected(entry2.name)}
                      className="flex w-full items-baseline justify-between gap-2 rounded px-1 py-0.5 text-left text-caption text-muted hover:bg-white/5 hover:text-ink">
                      <span className="truncate text-ink">{entry2.name}</span>
                      <span className="num shrink-0">
                        {Math.round(entry2.share * 100)}% · {entry2.kd === null ? "–" : entry2.kd.toFixed(2)}
                      </span>
                    </button>
                  </li>
                ))}
                {!withEvents.length ? (
                  <li className="text-dim">no kills or deaths with these filters</li>
                ) : null}
              </ul>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}

const radarImages = new Map<string, HTMLImageElement>();

/** Screen -> 0..1 of the full image, inverse of `viewUnit` (for the exact polygon hit test). */
function unitFromScreen(view: RadarView, x: number, y: number): [number, number] {
  const px = view.crop[0] + (x - view.x) / view.scale;
  const py = view.crop[1] + (y - view.y) / view.scale;
  return [px / view.entry.width, py / view.entry.height];
}
