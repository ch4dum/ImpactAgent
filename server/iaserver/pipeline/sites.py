"""Turn the demo's raw bomb-target entity id into A / B.

The demo stores `bomb_planted.site` as the entity index of `func_bomb_target` (e.g. 179 or 180).
That index is not stable across matches: the same map can use 889/986 in another demo, so it can
never be shown to a player. The site is resolved per match instead:

1. every kill has a place name from the game (`BombsiteA` / `BombsiteB`) and coordinates;
2. the first planted-bomb frame of a round (replay `kind == 2`) sits on that site;
3. the nearest site centroid names the raw id for that round, and the majority over the match
   names the id itself.

If the evidence is missing the round stays `None` — a missing label is better than a wrong one.
"""

from __future__ import annotations

import math
from collections import Counter

import pandas as pd

SITE_LABEL = {"BombsiteA": "A", "BombsiteB": "B"}
PLANTED_KIND = 2


def _centroids(kills: pd.DataFrame | None) -> dict[str, tuple[float, float]]:
    """Median (x, y) of every kill that happened on A or B, per site."""
    points: dict[str, list[tuple[float, float]]] = {"A": [], "B": []}
    if kills is None or kills.empty:
        return {}
    rows = kills.to_dict(orient="records")
    for row in rows:
        for place_col, x_col, y_col in (("attacker_place", "attacker_x", "attacker_y"),
                                        ("victim_place", "victim_x", "victim_y")):
            label = SITE_LABEL.get(str(row.get(place_col) or ""))
            x, y = row.get(x_col), row.get(y_col)
            if label is None or x is None or y is None:
                continue
            try:
                if math.isnan(float(x)) or math.isnan(float(y)):
                    continue
            except (TypeError, ValueError):
                continue
            points[label].append((float(x), float(y)))
    out = {}
    for label, values in points.items():
        if values:
            out[label] = (float(pd.Series([p[0] for p in values]).median()),
                          float(pd.Series([p[1] for p in values]).median()))
    return out


def _planted_positions(bomb: pd.DataFrame | None, scale: float) -> dict[int, tuple[float, float]]:
    """First planted frame of each round -> (x, y) in game units (the replay is quantized)."""
    if bomb is None or bomb.empty or "kind" not in bomb.columns:
        return {}
    planted = bomb[bomb["kind"] == PLANTED_KIND]
    out: dict[int, tuple[float, float]] = {}
    for round_no, rows in planted.groupby("round_no"):
        first = rows.sort_values("tick").iloc[0]
        out[int(round_no)] = (float(first["x"]) * scale, float(first["y"]) * scale)
    return out


def _nearest(centroids: dict[str, tuple[float, float]], x: float, y: float) -> str | None:
    if not centroids:
        return None
    label, _ = min(centroids.items(),
                   key=lambda kv: (kv[1][0] - x) ** 2 + (kv[1][1] - y) ** 2)
    return label


def site_labels(raw_sites: dict[int, str] | None, kills: pd.DataFrame | None,
                bomb: pd.DataFrame | None, scale: float = 1.0) -> dict[int, str]:
    """round_no -> "A" / "B". Rounds whose site cannot be resolved are absent from the result.

    `raw_sites`: round_no -> the raw `plant_site` value stored for that round (only planted
    rounds). `bomb`: the replay bomb path (`x`, `y`, `kind`); `scale`: replay `scale_xyz`.
    """
    if not raw_sites:
        return {}
    centroids = _centroids(kills)
    if set(centroids) != {"A", "B"}:
        # with only one site's callout in the kill feed every plant would be forced onto it
        return {}
    positions = _planted_positions(bomb, scale or 1.0)
    votes: dict[str, Counter] = {}
    per_round: dict[int, str] = {}
    for round_no, raw in raw_sites.items():
        point = positions.get(int(round_no))
        if point is None:
            continue
        label = _nearest(centroids, *point)
        if label is None:
            continue
        per_round[int(round_no)] = label
        votes.setdefault(str(raw), Counter())[label] += 1
    resolved: dict[str, str] = {}
    for raw, counter in votes.items():
        # one raw id must mean one site for the whole match; A and B in the same counter is
        # evidence that at least one plant was placed wrong, so neither label is published
        if len(counter) == 1:
            resolved[raw] = next(iter(counter))
    return {round_no: resolved[str(raw)] for round_no, raw in raw_sites.items()
            if str(raw) in resolved and round_no in per_round}
