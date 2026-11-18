"""numerator / denominator of the `ratio` metrics of one match (data-model §2.5, backend.md §2.1).

Every module that computes a ratio metric writes `<id>_num` / `<id>_den` next to the value
(they are the two counts the value divides). `match_tables` calls `split` once: it returns the
long frame `(steam_id, metric_id, numerator, denominator)` for `metric_values.parquet` and the
per-player metrics frame without the helper columns, so the wide `metrics` table is unchanged.
"""

from __future__ import annotations

import pandas as pd

from impactagent.metrics.registry import load_registry


def ratio_ids() -> list[str]:
    """Ids of the metrics whose per-match value is num / den (registry `aggregation: ratio`)."""
    return [m["id"] for m in load_registry() if m.get("aggregation") == "ratio"]


def split(metrics: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """-> (metrics without the `<id>_num` / `<id>_den` helpers, long num/den frame).

    A ratio metric without a num/den pair (e.g. aim tables missing on a demo parsed without
    shots) is left out of the long frame, i.e. its metric_values row keeps num/den null.
    """
    rows = []
    for mid in ratio_ids():
        n, d = f"{mid}_num", f"{mid}_den"
        if n in metrics.columns and d in metrics.columns:
            rows.append(pd.DataFrame({
                "steam_id": metrics.index, "metric_id": mid,
                "numerator": metrics[n].to_numpy(dtype="float64"),
                "denominator": metrics[d].to_numpy(dtype="float64"),
            }))
    numden = (pd.concat(rows, ignore_index=True) if rows
              else pd.DataFrame(columns=["steam_id", "metric_id", "numerator", "denominator"]))
    helpers = [f"{mid}_{part}" for mid in ratio_ids() for part in ("num", "den")]
    return metrics.drop(columns=[c for c in helpers if c in metrics.columns]), numden
