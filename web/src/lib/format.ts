const numberFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

/** A ratio stored as a fraction (kast_pct, hs_pct) as a percentage. */
export function pct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return `${(value * 100).toFixed(digits)}%`;
}

export function num(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return value.toFixed(digits).replace(/\.?0+$/, "");
}

export function int(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  return numberFormat.format(value);
}

export function mapName(map: string | null | undefined): string {
  if (!map) return "Unknown map";
  return map.replace(/^de_/, "").replace(/^cs_/, "").replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function dateLabel(value: string | null | undefined): string {
  if (!value) return "–";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "–";
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function sideLabel(side: string | null | undefined): string {
  if (side === "CT") return "Counter";
  if (side === "T") return "Terror";
  return "–";
}

export function sideShort(side: string | null | undefined): string {
  return side === "CT" || side === "T" ? side : "–";
}

export function teamName(team: string | null | undefined): string {
  if (team === "a") return "Team A";
  if (team === "b") return "Team B";
  return "–";
}

export function siteLabel(site: string | null | undefined): string {
  if (site === "A" || site === "B") return `Site ${site}`;
  return "No plant";
}

/** A tick inside a round -> "second 34 of round 6" (never a clock). */
export function secondInRound(
  tick: number | null | undefined,
  freezeEnd: number | null | undefined,
  tickrate: number | null | undefined,
): number | null {
  if (tick === null || tick === undefined || freezeEnd === null || freezeEnd === undefined) return null;
  if (!tickrate) return null;
  return Math.max(0, Math.round((tick - freezeEnd) / tickrate));
}

/**
 * The header date: if the match was never dated by the demo (played_at == created_at, the
 * upload time), say "uploaded" instead of pretending it was played then.
 */
export function matchDate(match: {
  played_at: string;
  created_at?: string;
}): { label: string; uploaded: boolean } {
  const played = new Date(match.played_at);
  if (Number.isNaN(played.getTime())) return { label: "–", uploaded: false };
  const created = match.created_at ? new Date(match.created_at) : null;
  const uploaded =
    created !== null &&
    !Number.isNaN(created.getTime()) &&
    Math.abs(played.getTime() - created.getTime()) < 120_000;
  return {
    uploaded,
    label: new Intl.DateTimeFormat("en-GB", {
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(played),
  };
}

/** Win probability from one team's side: the API stores P(T wins). */
export function wpForTeam(wp: number, tTeam: string | null | undefined, team: string | null | undefined): number {
  if (!tTeam || !team) return wp;
  return tTeam === team ? wp : 1 - wp;
}

export function reasonLabel(reason: string | null | undefined): string {
  const labels: Record<string, string> = {
    bomb_exploded: "Bomb detonated",
    defused: "Defused",
    elimination: "Elimination",
    time: "Time expired",
    ct_killed: "All defenders killed",
    t_killed: "All attackers killed",
  };
  if (!reason) return "–";
  return labels[reason] ?? reason.replace(/_/g, " ");
}

export function buyLabel(buy: string | null | undefined): string {
  const labels: Record<string, string> = {
    pistol: "Pistol",
    eco: "Eco",
    "semi-eco": "Semi-eco",
    force: "Force",
    full: "Full buy",
  };
  if (!buy) return "–";
  return labels[buy] ?? buy;
}

export function seconds(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  return `${(ms / 1000).toFixed(1)}s`;
}

export function relativeTime(value: string | null | undefined): string {
  if (!value) return "–";
  const date = new Date(value);
  const diff = (date.getTime() - Date.now()) / 1000;
  const abs = Math.abs(diff);
  const units: [Intl.RelativeTimeFormatUnit, number][] = [
    ["second", 60],
    ["minute", 60],
    ["hour", 24],
    ["day", 30],
    ["month", 12],
    ["year", Number.POSITIVE_INFINITY],
  ];
  let amount = diff;
  for (const [unit, size] of units) {
    if (Math.abs(amount) < size || unit === "year") {
      return new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(Math.round(amount), unit);
    }
    amount /= size;
  }
  return dateLabel(value);
}

export function fileSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "–";
  const mb = bytes / (1024 * 1024);
  if (mb >= 1024) return `${(mb / 1024).toFixed(2)} GB`;
  return `${mb.toFixed(1)} MB`;
}

/** "0 matches" / "1 match" / "3 matches" — irregular plurals are passed in, never guessed. */
export function countLabel(value: number, singular: string, plural?: string): string {
  const noun = value === 1 ? singular : plural ?? `${singular}s`;
  return `${value} ${noun}`;
}
