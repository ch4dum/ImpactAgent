"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, ApiError } from "@/lib/api";
import { API_URL } from "@/lib/env";
import { teamName } from "@/lib/format";
import { toPixels } from "@/lib/replay";
import type { MapPlan, TeamItem, TeamPatterns, TeamResponse } from "@/lib/types";

const BAD = "rgba(255, 122, 122, 0.9)";
const CT = "#6f9cff";
const T = "#ff9a4d";

type Props = {
  matchId: string;
  map: string;
  onReplay: (roundNo: number, seconds?: number) => void;
};

/** "3 things that decided it" on the Overview: the strongest team items, each opens the replay. */
export function TeamHighlights({ matchId, onReplay }: Omit<Props, "map">) {
  const [data, setData] = useState<TeamResponse | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    api<TeamResponse>(`/matches/${matchId}/team`)
      .then((body) => {
        if (!cancelled) setData(body);
      })
      .catch((exc: unknown) => {
        if (cancelled) return;
        setFailed(exc instanceof ApiError && exc.status === 404);
      });
    return () => {
      cancelled = true;
    };
  }, [matchId]);
  if (failed) {
    return (
      <p className="border-t border-line py-5 text-[13px] text-muted">
        Team analysis needs the stored replay of this match.
      </p>
    );
  }
  if (!data) {
    return <div className="h-40 animate-pulse bg-white/[0.03]" />;
  }
  return (
    <div>
      <ItemList items={data.items.slice(0, 3)} onReplay={onReplay} />
      <p className="mt-2 text-[11px] text-dim">
        {data.you ? "your team" : teamName(data.team)} · {data.sides.CT} CT / {data.sides.T} T rounds
        {" · "}
        {data.zone_losses.length} zone control losses
      </p>
    </div>
  );
}

/** The Team tab: the match map with our deaths / their entries, the items and the zone table. */
export function TeamView({ matchId, map, onReplay }: Props) {
  const [data, setData] = useState<TeamResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [plan, setPlan] = useState<MapPlan | null>(null);
  const [layer, setLayer] = useState<"deaths" | "entries">("deaths");
  const canvas = useRef<HTMLCanvasElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const image = useRef<HTMLImageElement | null>(null);
  const drawRef = useRef<() => void>(() => {});
  const [size, setSize] = useState(420);

  useEffect(() => {
    let cancelled = false;
    api<TeamResponse>(`/matches/${matchId}/team`)
      .then((body) => {
        if (!cancelled) setData(body);
      })
      .catch((exc: unknown) => {
        if (cancelled) return;
        const status = exc instanceof ApiError ? exc.status : 0;
        setError(status === 404 ? "The team analysis needs the stored replay of this match."
          : status === 0 ? "The API did not answer." : "The team analysis could not be loaded.");
      });
    return () => {
      cancelled = true;
    };
  }, [matchId]);

  useEffect(() => {
    let cancelled = false;
    api<MapPlan>(`/maps/${map}/meta`)
      .then((body) => {
        if (cancelled) return;
        setPlan(body);
        const img = new Image();
        img.crossOrigin = "anonymous";
        img.src = `${API_URL}/maps/${map}`;
        img.onload = () => {
          image.current = img;
          drawRef.current();
        };
      })
      .catch(() => setPlan(null));
    return () => {
      cancelled = true;
    };
  }, [map]);

  useEffect(() => {
    const node = box.current;
    if (!node) return;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width ?? 0;
      if (width > 0) setSize(Math.round(width));
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const draw = useCallback(() => {
    const element = canvas.current;
    if (!element || !plan || !data) return;
    const ctx = element.getContext("2d");
    if (!ctx) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const pixels = Math.max(240, size);
    if (element.width !== Math.round(pixels * dpr)) {
      element.width = Math.round(pixels * dpr);
      element.height = Math.round(pixels * dpr);
    }
    element.style.width = `${pixels}px`;
    element.style.height = `${pixels}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, pixels, pixels);
    ctx.fillStyle = "#08080a";
    ctx.fillRect(0, 0, pixels, pixels);
    if (image.current) {
      ctx.globalAlpha = 0.5;
      ctx.drawImage(image.current, 0, 0, pixels, pixels);
      ctx.globalAlpha = 1;
    }
    // callout labels at their centroids
    ctx.font = "9px ui-monospace, monospace";
    ctx.fillStyle = "rgba(243, 239, 230, 0.35)";
    for (const zone of data.zones) {
      const point = toPixels(plan, { x: zone.x, y: zone.y }, pixels);
      ctx.fillText(zone.name, point.x + 3, point.y - 3);
    }
    if (layer === "deaths") {
      ctx.fillStyle = BAD;
      for (const death of data.deaths) {
        const point = toPixels(plan, { x: death.x, y: death.y }, pixels);
        ctx.beginPath();
        ctx.arc(point.x, point.y, 3, 0, Math.PI * 2);
        ctx.fill();
      }
    } else {
      for (const entry of data.entries) {
        const point = toPixels(plan, { x: entry.x, y: entry.y }, pixels);
        ctx.fillStyle = entry.enemy_attacked ? T : CT;
        ctx.beginPath();
        ctx.arc(point.x, point.y, 3.5, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }, [data, layer, plan, size]);

  useEffect(() => {
    drawRef.current = draw;
    draw();
  }, [draw]);

  const zoneRows = useMemo(() => {
    if (!data) return [];
    const deaths = new Map<string, number>();
    for (const death of data.deaths) {
      if (death.zone) deaths.set(death.zone, (deaths.get(death.zone) ?? 0) + 1);
    }
    const losses = new Map<string, number>();
    for (const loss of data.zone_losses) losses.set(loss.zone, (losses.get(loss.zone) ?? 0) + 1);
    return [...new Set([...deaths.keys(), ...losses.keys()])]
      .map((name) => ({ name, deaths: deaths.get(name) ?? 0, losses: losses.get(name) ?? 0 }))
      .sort((a, b) => b.deaths + b.losses * 2 - (a.deaths + a.losses * 2))
      .slice(0, 8);
  }, [data]);

  if (error) {
    return <div className="border border-line bg-raise/40 px-5 py-8 text-[13px] text-muted">{error}</div>;
  }
  if (!data) {
    return <div className="h-72 animate-pulse bg-white/[0.03]" />;
  }

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="display text-[28px] text-ink sm:text-[34px]">
            {data.you ? "Your team" : teamName(data.team)}
          </h2>
          <p className="mt-1 text-[12px] text-dim">
            {data.rounds_played} rounds · {data.sides.CT} on CT · {data.sides.T} on T ·{" "}
            {data.zone_losses.length} zone control losses · {data.deaths.length} deaths
          </p>
        </div>
        <div className="flex items-center border border-line">
          {(["deaths", "entries"] as const).map((value) => (
            <button key={value} type="button" onClick={() => setLayer(value)}
              aria-pressed={layer === value}
              className={`px-2.5 py-1 text-[11px] ${layer === value ? "bg-white/[0.08] text-ink" : "text-dim hover:text-ink"}`}>
              {value === "deaths" ? "our deaths" : "their entries"}
            </button>
          ))}
        </div>
      </div>

      <div className="mt-4 grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div ref={box} className="min-w-0">
          <canvas ref={canvas} className="block w-full border border-line"
            aria-label={`Map of ${layer}`} />
          <p className="mt-1 text-[10px] text-dim">
            {layer === "deaths"
              ? "red dots: where our team died (all rounds)"
              : "orange: the opponent was the attacker of the first contact · blue: we were"}
          </p>
        </div>
        <div className="min-w-0">
          <ItemList items={data.items} onReplay={onReplay} />
          {zoneRows.length ? (
            <table className="mt-5 w-full border-t border-line text-[12px]">
              <thead>
                <tr className="text-left text-dim">
                  <th className="py-1.5 font-normal">Zone</th>
                  <th className="py-1.5 text-right font-normal">Our deaths</th>
                  <th className="py-1.5 text-right font-normal">Lost control</th>
                </tr>
              </thead>
              <tbody>
                {zoneRows.map((row) => (
                  <tr key={row.name} className="border-t border-line/60">
                    <td className="py-1.5 text-ink">{row.name}</td>
                    <td className="num py-1.5 text-right text-muted">{row.deaths || "–"}</td>
                    <td className="num py-1.5 text-right text-muted">{row.losses || "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <p className="mt-4 text-[10px] leading-relaxed text-dim">
            A zone belongs to the team with more players in it, measured in {data.units.bucket_s} s
            buckets at the callout centroids (within {data.units.zone_max_metres} m). A control loss
            must last at least {data.units.bucket_s} s. Commitment = {data.units.commit_metres} m
            moved by three players after the first contact ({data.commit.rounds} rounds).
          </p>
        </div>
      </div>

      <section className="mt-8 border-t border-line pt-6">
        <h3 className="text-[16px] text-ink">Their patterns and ours</h3>
        <p className="mt-1 max-w-[72ch] text-[12px] leading-relaxed text-muted">
          How predictable each side is: which site the T side hits and with how many players, the
          utility landing spots they repeat, and the CT position a player held at second 15.
        </p>
        <div className="mt-5 grid gap-x-10 gap-y-8 lg:grid-cols-2">
          <PatternColumn
            title={data.you ? "Your team" : teamName(data.team)}
            patterns={data.patterns.ours}
            onReplay={onReplay}
          />
          <PatternColumn
            title={teamName(data.opponent)}
            patterns={data.patterns.theirs}
            onReplay={onReplay}
          />
        </div>
        <p className="mt-4 text-[10px] leading-relaxed text-dim">
          A site hit = {data.units.site_hit_players ?? 3} alive players within{" "}
          {data.units.site_hit_metres ?? 13} m of the site (or the plant) · a repeated spot = the
          same landing / standing position within {data.units.pattern_cluster_metres ?? 6} m in{" "}
          {data.units.pattern_min_rounds ?? 3}+ rounds · CT holds are sampled at second{" "}
          {data.units.ct_hold_second ?? 15}. Every round chip opens the replay at that moment.
        </p>
      </section>

      <div className="mt-8">
        <h3 className="border-b border-line pb-2 text-[13px] text-ink">Rounds</h3>
        <div className="mt-2 flex flex-wrap gap-1">
          {data.per_round.map((round) => (
            <button key={round.round_no} type="button"
              onClick={() => onReplay(round.round_no, round.lost_zones[0]?.second ?? undefined)}
              title={round.lost_zones.length
                ? `lost ${round.lost_zones.map((zone) => `${zone.zone} at ${zone.second}s`).join(", ")}`
                : `round ${round.round_no}: no control loss`}
              className="num flex h-8 w-8 items-center justify-center border text-[10px]"
              style={{
                borderColor: round.lost_zones.length ? "rgba(255,122,122,0.5)" : "var(--color-line)",
                color: round.side === "CT" ? "var(--color-ct)" : "var(--color-terror)",
                background: round.lost_zones.length ? "rgba(255,122,122,0.08)" : "transparent",
              }}>
              {round.round_no}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function PatternRounds({ refs, onReplay }: {
  refs: { round_no: number; second: number | null }[];
  onReplay: (roundNo: number, seconds?: number) => void;
}) {
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
      {refs.slice(0, 4).map((ref) => (
        <button key={`${ref.round_no}-${ref.second}`} type="button"
          onClick={() => onReplay(ref.round_no, ref.second ?? undefined)}
          className="text-signal underline-offset-2 hover:underline">
          r{ref.round_no}
          {ref.second !== null ? ` · ${Math.round(ref.second)}s` : ""}
        </button>
      ))}
      {refs.length > 4 ? <span className="text-dim">+{refs.length - 4}</span> : null}
    </span>
  );
}

function PatternColumn({ title, patterns, onReplay }: {
  title: string;
  patterns: TeamPatterns;
  onReplay: (roundNo: number, seconds?: number) => void;
}) {
  return (
    <div>
      <h4 className="border-b border-line pb-2 text-[13px] text-ink">
        {title}
        <span className="ml-2 text-[11px] text-dim">{patterns.t_rounds} T rounds</span>
      </h4>

      <div className="mt-3">
        <p className="text-[11px] text-dim">T site hits</p>
        {patterns.t_sites.length ? (
          <ul className="mt-1.5 space-y-2">
            {patterns.t_sites.map((site) => (
              <li key={site.site} className="text-[12px] text-muted">
                <span className="text-ink">Site {site.site}</span>
                {" · "}{site.rounds} of {patterns.t_rounds} T rounds
                {site.second !== null ? ` · around ${Math.round(site.second)} s` : ""}
                {site.players !== null ? ` · ${site.players} players` : ""}
                <span className="mt-0.5 block">
                  <PatternRounds refs={site.refs} onReplay={onReplay} />
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-[12px] text-dim">No site hit could be measured from the replay.</p>
        )}
      </div>

      <div className="mt-4">
        <p className="text-[11px] text-dim">Repeated utility spots</p>
        {patterns.utility.length ? (
          <ul className="mt-1.5 space-y-2">
            {patterns.utility.slice(0, 4).map((spot) => (
              <li key={`${spot.type}-${spot.x}-${spot.y}`} className="text-[12px] text-muted">
                <span className="text-ink capitalize">{spot.type}</span>
                {spot.zone ? ` at ${spot.zone}` : ""}
                {" · "}{spot.rounds} rounds
                <span className="mt-0.5 block">
                  <PatternRounds refs={spot.refs} onReplay={onReplay} />
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-[12px] text-dim">No utility spot repeated in 3 or more rounds.</p>
        )}
      </div>

      <div className="mt-4">
        <p className="text-[11px] text-dim">CT hold spots at second 15</p>
        {patterns.ct_holds.length ? (
          <ul className="mt-1.5 space-y-2">
            {patterns.ct_holds.slice(0, 4).map((hold) => (
              <li key={`${hold.label}-${hold.x}-${hold.y}`} className="text-[12px] text-muted">
                <span className="text-ink">{hold.label}{hold.name ? ` · ${hold.name}` : ""}</span>
                {` at ${hold.zone}`}
                {" · "}{hold.rounds} CT rounds
                <span className="mt-0.5 block">
                  <PatternRounds refs={hold.refs} onReplay={onReplay} />
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-[12px] text-dim">
            No player held the same named spot in 3 or more CT rounds.
          </p>
        )}
      </div>
    </div>
  );
}

function ItemList({ items, onReplay }: { items: TeamItem[]; onReplay: (roundNo: number, seconds?: number) => void }) {
  if (!items.length) {
    return <p className="border-t border-line py-5 text-[13px] text-muted">No team patterns to report.</p>;
  }
  return (
    <ol>
      {items.map((item, index) => (
        <li key={item.id} className="border-t border-line first:border-t-0">
          <div className="flex items-start gap-3 py-4">
            <span className="num w-6 shrink-0 pt-0.5 text-[12px] text-dim">
              {String(index + 1).padStart(2, "0")}
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-[15px] leading-snug text-ink">{item.sentence}</p>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="num text-[10px] text-dim">{item.value_label}</span>
                {item.rounds.slice(0, 5).map((round) => (
                  <button key={`${item.id}-${round.round_no}-${round.second}`} type="button"
                    onClick={() => onReplay(round.round_no, round.second ?? undefined)}
                    className="text-[11px] text-signal underline-offset-2 hover:underline">
                    round {round.round_no}
                    {round.second ? ` · ${Math.round(round.second)}s` : ""}
                  </button>
                ))}
              </div>
            </div>
            <span className="num shrink-0 text-right text-[20px] leading-none text-ink">{item.value}</span>
          </div>
        </li>
      ))}
    </ol>
  );
}
