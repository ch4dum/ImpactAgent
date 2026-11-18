"""numerator / denominator of the metrics that aggregate as Σnum/Σden (data-model §2.5,
backend.md §2.1).

Every module that computes such a metric writes `<id>_num` / `<id>_den` next to the value
(the two counts the value divides). `match_tables` calls `split` once: it returns the long
frame `(steam_id, metric_id, numerator, denominator)` for `metric_values.parquet` and the
per-player metrics frame without the helper columns, so the wide `metrics` table is unchanged.
The set of metrics comes from registry `cross_match: sum_numden` (every `ratio` metric plus
the means over rounds: impact, rws), never from a hand-kept list.
"""

from __future__ import annotations

import pandas as pd

from impactagent.metrics.registry import load_registry


def sum_numden_ids() -> list[str]:
    """Ids of the metrics whose per-match value is num / den (registry `cross_match`)."""
    return [m["id"] for m in load_registry() if m.get("cross_match") == "sum_numden"]


def split(metrics: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """-> (metrics without the `<id>_num` / `<id>_den` helpers, long num/den frame).

    Raises ValueError when the two disagree, because both cases are code bugs that would
    otherwise ship numerator / denominator = null without a warning:
    - a metric that aggregates as Σnum/Σden and that this match did compute has no
      `<id>_num` / `<id>_den` pair (forgot the helper, or named a column wrong);
    - some other `*_num` / `*_den` column is left over (a typo, or a helper for a metric that
      does not aggregate as Σnum/Σden).

    A metric that is missing from `metrics` itself (e.g. a demo parsed without shots has no
    aim metrics) is not a bug: it is skipped, and so is its metric_values row.
    """
    ids = sum_numden_ids()
    rows, missing, expected = [], [], set()
    for mid in ids:
        n, d = f"{mid}_num", f"{mid}_den"
        expected |= {n, d}
        if mid not in metrics.columns:
            continue
        if n not in metrics.columns or d not in metrics.columns:
            missing.append(mid)
            continue
        rows.append(pd.DataFrame({
            "steam_id": metrics.index, "metric_id": mid,
            "numerator": metrics[n].to_numpy(dtype="float64"),
            "denominator": metrics[d].to_numpy(dtype="float64"),
        }))
    stray = sorted(c for c in metrics.columns if c.endswith(("_num", "_den")) and c not in expected)
    if missing or stray:
        raise ValueError(
            "num/den helpers disagree with the registry: metrics without a pair: "
            f"{missing or '-'}; columns not owned by a metric with cross_match sum_numden: "
            f"{stray or '-'} (see impactagent/metrics/numden.py)"
        )
    numden = (pd.concat(rows, ignore_index=True) if rows
              else pd.DataFrame(columns=["steam_id", "metric_id", "numerator", "denominator"]))
    return metrics.drop(columns=[c for c in expected if c in metrics.columns]), numden
