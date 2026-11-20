import type { MetricValues, RegistryMetric } from "./types";

const CATEGORY_ORDER = ["rating", "general", "aim", "utility", "positioning"] as const;

export const CATEGORY_LABEL: Record<string, string> = {
  rating: "Rating",
  general: "General",
  aim: "Aim",
  utility: "Utility",
  positioning: "Positioning",
};

/** Registry `format` strings are printf-ish ("0", "0.0", "0%", "+0.0", "$0"). */
export function formatMetric(meta: RegistryMetric | undefined, value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const format = meta?.format ?? "0.00";
  const unit = meta?.unit ?? "";
  if (unit === "pct" || format.includes("%")) {
    const shown = value * 100;
    const decimals = (format.match(/\.(0+)/)?.[1].length ?? 0) || 0;
    return `${shown.toFixed(decimals)}%`;
  }
  if (format.startsWith("$")) return `$${Math.round(value).toLocaleString("en-US")}`;
  if (unit === "ms") return `${Math.round(value).toLocaleString("en-US")} ms`;
  if (unit === "s") return `${value.toFixed(1)} s`;
  const decimals = format.match(/\.(0+)/)?.[1].length ?? 0;
  const sign = format.startsWith("+") && value > 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)}`;
}

export type MetricRow = { meta: RegistryMetric; value: number | null };

export function metricGroups(
  registry: RegistryMetric[],
  metrics: MetricValues | undefined,
): { category: string; label: string; rows: MetricRow[] }[] {
  if (!metrics) return [];
  const byId = new Map(registry.map((metric) => [metric.id, metric]));
  const groups = new Map<string, MetricRow[]>();
  for (const [id, values] of Object.entries(metrics)) {
    const meta = byId.get(id) ?? { id, label: id };
    const category = meta.category ?? "other";
    const rows = groups.get(category) ?? [];
    rows.push({ meta, value: values?.[0] ?? null });
    groups.set(category, rows);
  }
  const order = [...CATEGORY_ORDER, ...[...groups.keys()].filter((c) => !CATEGORY_ORDER.includes(c as never))];
  return order
    .filter((category) => groups.has(category))
    .map((category) => ({
      category,
      label: CATEGORY_LABEL[category] ?? category,
      rows: (groups.get(category) ?? []).sort((a, b) => a.meta.label.localeCompare(b.meta.label)),
    }));
}
