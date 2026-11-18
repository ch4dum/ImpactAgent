"""Read-only view of `impactagent/metrics/registry.yaml` for the UI (backend.md §7 /registry)."""

from __future__ import annotations

from impactagent.metrics.registry import load_registry

FIELDS = ("id", "label", "category", "unit", "format", "direction", "aggregation",
          "cross_match", "numerator", "denominator", "scopes", "status", "coach_hint")


def registry_public() -> list[dict]:
    out = []
    for metric in load_registry():
        entry = {k: metric.get(k) for k in FIELDS if k in metric}
        entry["id"] = metric["id"]
        out.append(entry)
    return out
