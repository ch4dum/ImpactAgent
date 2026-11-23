"""Molotov / incendiary fires as time intervals: `inferno_startburn` -> `inferno_expire`.

CS2 fires do not all burn for the same time: a molly on open ground lasts the full burn, one that
lands in a corner or on a ledge can expire after a second or two because no flame survives there.
The game tells us exactly, so the replay uses the real interval instead of "the last damage tick"
(that inference made a fire vanish ~2 s after the last hit, even while the flames were visible).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

FIRE_COLUMNS = ["round_no", "entity_id", "thrower_id", "start_tick", "expire_tick", "x", "y", "z"]

#: Widest gap we accept between a start and its expire (CS2 burns at most ~7 s; +2 s slack).
PAIR_WINDOW_S = 9.0


def pair_fires(starts: pd.DataFrame, expires: pd.DataFrame, tickrate: int) -> pd.DataFrame:
    """One row per fire. Entity ids are reused, so a start takes the first expire of the same entity
    after it (inside `PAIR_WINDOW_S`); a fire still burning at the end of the demo/round gets the
    full burn as a fallback and is marked by `expire_tick == start_tick + window`."""
    if starts.empty:
        return pd.DataFrame(columns=FIRE_COLUMNS)
    window = int(round(PAIR_WINDOW_S * tickrate))
    by_entity = ({e: np.sort(g["tick"].to_numpy()) for e, g in expires.groupby("entity_id")}
                 if not expires.empty else {})
    ends: list[int] = []
    for entity, start in zip(starts["entity_id"], starts["start_tick"]):
        ticks = by_entity.get(entity)
        end = None
        if ticks is not None:
            index = np.searchsorted(ticks, start, side="right")
            if index < len(ticks) and ticks[index] - start <= window:
                end = int(ticks[index])
        ends.append(end if end is not None else int(start) + window)
    out = starts.copy()
    out["expire_tick"] = ends
    return out[FIRE_COLUMNS].reset_index(drop=True)
