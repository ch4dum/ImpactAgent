"""Aim score 0–100 per match (next-phase §F, docs/design/aim-score.md).

A pure function of the per-match aim metrics, not a stored pipeline metric: the raw values already
exist in `metrics`, and keeping the score out of `compute_match_metrics` means the golden pipeline
is untouched (adding a registry entry changes `validate-all`'s metric count, which the golden log
compares — see NEEDS_OWNER in `.collab/status.md`). Nothing here reads a demo.

Each component maps its raw value onto 0–100 with fixed anchors (clamped, linear), then the
components are weighted; a missing component drops out and the weights are renormalised. Too
little evidence (few shots / engagements) returns None instead of a number.
"""

from __future__ import annotations

import math
from typing import Any

# id -> (weight, low anchor, high anchor, higher_is_better, unit)
# `low` maps to 0 points, `high` to 100. Anchors are our judgement from the measured range of the
# four calibration matches; they are the knobs to revisit in docs/design/aim-score.md.
COMPONENTS: dict[str, tuple[float, float, float, bool, str]] = {
    "accuracy_enemy_spotted": (0.25, 0.10, 0.45, True, "pct"),
    "first_bullet_accuracy": (0.20, 0.10, 0.55, True, "pct"),
    "accuracy_head": (0.15, 0.10, 0.55, True, "pct"),
    "spray_accuracy": (0.15, 0.15, 0.50, True, "pct"),
    "counter_strafe_pct": (0.10, 0.20, 0.90, True, "pct"),
    "ttd_ms": (0.10, 700.0, 250.0, False, "ms"),
    "crosshair_placement_deg": (0.05, 12.0, 1.5, False, "deg"),
}
MIN_SHOTS = 20          # fewer gun shots than this in the match -> no score
MIN_COMPONENTS = 3      # a score from one lucky component is not a score


def _value(raw: Any) -> float | None:
    """`[value, num, den]` (the metrics jsonb) or a plain number -> float | None."""
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else None
    if raw is None or isinstance(raw, bool):
        return None
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) or math.isinf(number) else number


def _points(value: float, low: float, high: float, higher_is_better: bool) -> float:
    if higher_is_better:
        ratio = (value - low) / (high - low)
    else:                       # lower is better: `low` is the bad end of the scale
        ratio = (low - value) / (low - high)
    return max(0.0, min(100.0, ratio * 100.0))


def aim_score_value(metrics: dict[str, Any]) -> float | None:
    """The bare 0–100 score for one player's `metrics.all`, or None (shared by all call sites)."""
    result = aim_score(metrics)
    return None if result is None else result["score"]


def aim_score(metrics: dict[str, Any], *, min_shots: int = MIN_SHOTS,
              min_components: int = MIN_COMPONENTS) -> dict | None:
    """-> {"score", "parts": [{id, value, points, weight, unit}], "components"} or None.

    `metrics` is one player's `metrics.all` (values `[value, num, den]` or plain numbers).
    """
    shots = _value(metrics.get("shots_fired"))
    if shots is not None and shots < min_shots:
        return None                  # too few shots for a stable score: show "–" instead
    parts = []
    for metric_id, (weight, low, high, higher_is_better, unit) in COMPONENTS.items():
        value = _value(metrics.get(metric_id))
        if value is None:
            continue
        parts.append({"id": metric_id, "value": round(value, 4), "unit": unit,
                      "points": round(_points(value, low, high, higher_is_better), 1),
                      "weight": weight})
    if len(parts) < min_components:
        return None
    total_weight = sum(part["weight"] for part in parts)
    score = sum(part["points"] * part["weight"] for part in parts) / total_weight
    return {"score": round(score, 1), "components": len(parts),
            "parts": [{**part, "weight": round(part["weight"] / total_weight, 3)} for part in parts]}
