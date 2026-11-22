"use client";

import { useEffect, useMemo, useState } from "react";

import { api } from "@/lib/api";
import { API_URL } from "@/lib/env";
import type { PlayerRow } from "@/lib/match";
import { project } from "@/lib/replay";
import type { MapPlan, ZoneStat, ZonesResponse } from "@/lib/types";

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

const TONE = {
  good: { fill: "rgba(143, 214, 160, 0.30)", ring: "rgba(143, 214, 160, 0.85)" },
  even: { fill: "rgba(255, 209, 102, 0.22)", ring: "rgba(255, 209, 102, 0.75)" },
  bad: { fill: "rgba(255, 122, 122, 0.28)", ring: "rgba(255, 122, 122, 0.85)" },
  none: { fill: "rgba(243, 239, 230, 0.04)", ring: "rgba(243, 239, 230, 0.22)" },
} as const;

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
        className="h-8 border border-line bg-paper px-1.5 text-caption text-ink outline-none">
        {options.map(([key, text]) => (
          <option key={key} value={key} className="bg-paper">{text}</option>
        ))}
      </select>
    </label>
  );
}

/**
 * Map Zones (sitemap §2): the sitemap's four filters, the callouts on the map coloured by our own
 * K/D rule (no benchmark exists yet), and the kills / deaths inside a clicked zone. The zone of an
 * event is where *we* stood (attacker place when we got the kill, victim place when we died).
 */
export function MapZones({ matchId, map, rows, youKey, onReplay }: Props) {
  const [side, setSide] = useState("all");
  const [phase, setPhase] = useState("all");
  const [economy, setEconomy] = useState("all");
  const [scope, setScope] = useState<"me" | "team">("team");
  const [playerKey, setPlayerKey] = useState(youKey ?? rows[0]?.key ?? "");
  const [data, setData] = useState<ZonesResponse | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [plan, setPlan] = useState<MapPlan | null>(null);
  const [error, setError] = useState<string | null>(null);

  const player = rows.find((row) => row.key === playerKey) ?? rows[0] ?? null;
  const label = player?.player.label ?? null;

  useEffect(() => {
    let cancelled = false;
    api<MapPlan>(`/maps/${map}/meta`)
      .then((body) => {
        if (!cancelled) setPlan(body);
      })
      .catch(() => {
        if (!cancelled) setPlan(null);
      });
    return () => {
      cancelled = true;
    };
  }, [map]);

  useEffect(() => {
    if (!label) return;
    let cancelled = false;
    const params = new URLSearchParams({ side, phase, economy, scope });
    params.set("label", label);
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

  const zone = useMemo(
    () => data?.zones.find((entry) => entry.name === selected) ?? null,
    [data, selected],
  );
  const withEvents = useMemo(() => (data?.zones ?? []).filter((z) => z.events > 0), [data]);

  if (error) return <p className="border-t border-line py-6 text-body text-muted">{error}</p>;

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3 border-b border-line pb-3">
        <div>
          <h2 className="display text-figure text-ink sm:text-display-sm">Map Zones</h2>
          <p className="mt-1 text-caption text-dim">
            where the kills and deaths happen · share of the events and K/D inside each callout
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <Select label="Side" value={side} onChange={setSide} options={SIDES} />
          <Select label="Phase" value={phase} onChange={setPhase} options={PHASES} />
          <Select label="Economy" value={economy} onChange={setEconomy} options={ECONOMIES} />
          <Select label="Scope" value={scope} onChange={(value) => setScope(value as "me" | "team")}
            options={[["team", "Team"], ["me", "Me"]] as const} />
          <Select label="Player" value={playerKey}
            onChange={setPlayerKey}
            options={rows.map((row) => [row.key, row.player.name] as const)} />
        </div>
      </div>

      {!plan ? (
        <p className="mt-4 text-body text-muted">No map plan is stored for this map.</p>
      ) : (
        <div className="mt-4 grid gap-stack-lg lg:grid-cols-[minmax(0,1fr)_300px]">
          <div className="relative mx-auto aspect-square w-full" style={{ maxWidth: "min(100%, 70vh)" }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={`${API_URL}${plan.image}`} alt={`${map} top-down plan`}
              className="absolute inset-0 h-full w-full border border-line object-contain" />
            {(data?.zones ?? []).map((entry) => {
              const point = project(plan, { x: entry.x, y: entry.y });
              const tone = TONE[entry.tone] ?? TONE.none;
              const active = selected === entry.name;
              return (
                <button key={entry.name} type="button"
                  onClick={() => setSelected(active ? null : entry.name)}
                  aria-pressed={active}
                  title={`${entry.name}: ${entry.events} events, K/D ${entry.kd ?? "–"}`}
                  className="absolute -translate-x-1/2 -translate-y-1/2 rounded-full text-micro transition-transform hover:scale-105"
                  style={{
                    left: `${point.x * 100}%`, top: `${point.y * 100}%`,
                    padding: "6px 8px",
                    background: tone.fill,
                    border: `1px solid ${active ? "var(--color-ink)" : tone.ring}`,
                    color: "var(--color-ink)",
                  }}>
                  <span className="block leading-none">{entry.name}</span>
                  {entry.events > 0 ? (
                    <span className="num mt-0.5 block leading-none text-[10px] text-muted">
                      {(entry.share * 100).toFixed(0)}% · {entry.kd === null ? "–" : entry.kd.toFixed(2)}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>

          <aside className="min-w-0">
            <p className="text-caption text-dim">
              {data ? `${data.events} events · ${data.kills} kills · ${data.deaths} deaths` : "loading…"}
            </p>
            <div className="mt-2 flex flex-wrap items-center gap-3 text-micro text-dim">
              <span className="flex items-center gap-1">
                <span className="h-2 w-2 rounded-full" style={{ background: TONE.good.ring }} /> above 1.15
              </span>
              <span className="flex items-center gap-1">
                <span className="h-2 w-2 rounded-full" style={{ background: TONE.even.ring }} /> even
              </span>
              <span className="flex items-center gap-1">
                <span className="h-2 w-2 rounded-full" style={{ background: TONE.bad.ring }} /> below 0.85
              </span>
            </div>
            <p className="mt-2 text-micro leading-relaxed text-dim">
              There is no population benchmark yet, so the colour is our own rule around K/D 1.0 —
              a zone with no event stays uncoloured.
            </p>

            {zone ? (
              <div className="mt-4 border-t border-line pt-3">
                <div className="flex items-baseline justify-between gap-2">
                  <h3 className="text-title text-ink">{zone.name}</h3>
                  <span className="num text-caption text-muted">
                    {(zone.share * 100).toFixed(0)}% · K/D {zone.kd === null ? "–" : zone.kd.toFixed(2)}
                  </span>
                </div>
                <p className="mt-1 text-caption text-dim">
                  {zone.kills} kills · {zone.deaths} deaths
                </p>
                <ul className="mt-2 max-h-72 space-y-1 overflow-y-auto pr-1">
                  {zone.points.map((point) => (
                    <li key={`${point.round_no}-${point.tick}-${point.kind}`}>
                      <button type="button" onClick={() => onReplay(point.round_no)}
                        className="chip-round"
                        title={`round ${point.round_no} · ${point.kind}`}>
                        R{point.round_no} ·
                        <span className={point.kind === "kill" ? "text-good" : "text-bad"}>
                          {point.kind === "kill" ? "kill" : "death"}
                        </span>
                        {point.headshot ? " · hs" : ""}
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <div className="mt-4 border-t border-line pt-3">
                <h3 className="text-title text-ink">Zones by share</h3>
                <ul className="mt-2 space-y-1">
                  {withEvents.slice(0, 10).map((entry: ZoneStat) => (
                    <li key={entry.name}>
                      <button type="button" onClick={() => setSelected(entry.name)}
                        className="flex w-full items-baseline justify-between gap-2 text-caption text-muted hover:text-ink">
                        <span className="truncate text-ink">{entry.name}</span>
                        <span className="num shrink-0">
                          {(entry.share * 100).toFixed(0)}% · {entry.kd === null ? "–" : entry.kd.toFixed(2)}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </aside>
        </div>
      )}
    </div>
  );
}
