"""Molotov / incendiary burn time (replay-standard §8.5).

A fire is an interval the game itself reports: `inferno_startburn` -> `inferno_expire`. The replay
used to end a fire on its last damage tick, so a molly on an empty area vanished ~2 s after it
started. These tests pin the pairing rule and then compare **every fire of a real match** in the
replay payload against the demo's own events.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
import pytest

from impactagent.parse.fires import FIRE_COLUMNS, PAIR_WINDOW_S, pair_fires

ROOT = Path(__file__).resolve().parents[2]
BUNDLES = ROOT / "data" / "bundles"
TICKRATE = 64


def _starts(rows):
    return pd.DataFrame(rows, columns=["round_no", "entity_id", "thrower_id", "start_tick",
                                       "x", "y", "z"])


def _expires(rows):
    return pd.DataFrame(rows, columns=["entity_id", "tick"])


def test_pairs_each_start_with_the_next_expire_of_its_entity():
    starts = _starts([
        (1, 10, "a", 1000, 0.0, 0.0, 0.0),
        (1, 10, "b", 9000, 0.0, 0.0, 0.0),     # entity id reused by a later molly
    ])
    expires = _expires([(10, 1450), (10, 9440)])
    fires = pair_fires(starts, expires, TICKRATE)
    assert list(fires.columns) == FIRE_COLUMNS
    assert fires["expire_tick"].tolist() == [1450, 9440]
    assert fires["start_tick"].tolist() == [1000, 9000]


def test_a_fire_still_burning_at_the_end_gets_the_fallback_window():
    fires = pair_fires(_starts([(1, 7, None, 500, 0.0, 0.0, 0.0)]), _expires([]), TICKRATE)
    assert fires["expire_tick"].iloc[0] == 500 + int(PAIR_WINDOW_S * TICKRATE)


def test_an_expire_before_the_start_is_never_used():
    fires = pair_fires(_starts([(1, 3, None, 2000, 0.0, 0.0, 0.0)]),
                       _expires([(3, 100)]), TICKRATE)
    assert fires["expire_tick"].iloc[0] > 2000


def _bundle_with_fires(map_name: str) -> Path | None:
    for folder in sorted(BUNDLES.glob("*")):
        manifest = folder / "manifest.json"
        if not manifest.is_file():
            continue
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        if payload.get("map") != map_name:
            continue
        prefix = payload.get("layers", {}).get("events", {}).get("prefix")
        if prefix and (folder / prefix / "fires.parquet").is_file():
            return folder
    return None


@pytest.mark.parametrize("map_name", ["de_dust2", "de_mirage"])
def test_every_fire_in_a_real_match_keeps_its_event_duration(map_name):
    """Every molly of the demo: payload start/end == startburn/expire tick, no truncation."""
    from iaserver.analysis.replay_view import _fires

    folder = _bundle_with_fires(map_name)
    if folder is None:
        pytest.skip(f"no {map_name} bundle with events/fires.parquet on this machine")
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    prefix = manifest["layers"]["events"]["prefix"]
    fires = pd.read_parquet(folder / prefix / "fires.parquet")
    detonations = pd.read_parquet(folder / prefix / "detonations.parquet")
    assert len(fires), "the parser produced no fires"
    summaries = []
    for round_no, group in fires.groupby("round_no"):
        built = _fires(fires, detonations, int(round_no), float(TICKRATE))
        for row in group.itertuples():
            match = [f for f in built
                     if f["start"] == int(row.start_tick) and f["entity_id"] == int(row.entity_id)]
            assert match, (round_no, row.entity_id, row.start_tick)
            fire = match[0]
            assert fire["end"] == int(row.expire_tick), (round_no, row.entity_id)
            # 8.9: the drawn area is a flame field around the impact point, not the victims
            flames = fire["flames"]
            assert len(flames) > 1, (round_no, row.entity_id)
            cx = sum(dx for dx, _ in flames) / len(flames)
            cy = sum(dy for _, dy in flames) / len(flames)
            assert math.hypot(cx, cy) < 40, (round_no, row.entity_id, cx, cy)
            assert all(math.hypot(dx, dy) + 62 <= 200 + 1 for dx, dy in flames), (round_no,)
            summaries.append((int(row.expire_tick) - int(row.start_tick)) / TICKRATE)
    # a real burn is seconds long; the old damage-only rule cut most of them to ~2 s
    assert max(summaries) > 3.0, summaries
    assert sum(summaries) / len(summaries) > 1.5, summaries


def test_two_mollies_thrown_together_get_their_own_fire():
    """R233: matching by time alone gave the second bottle the first fire (time AND place)."""
    from iaserver.analysis.replay_view import _claim_fire

    fires = [{"start": 1000, "end": 1400, "x": 0.0, "y": 0.0},
             {"start": 1060, "end": 1460, "x": 1500.0, "y": 200.0}]
    used: set[int] = set()
    # the bottle that landed far away is matched first: it must still get ITS fire
    far = _claim_fire(fires, used, 1050, (1490.0, 210.0), 128)
    near = _claim_fire(fires, used, 1000, (5.0, -5.0), 128)
    assert far is fires[1] and near is fires[0]
    assert _claim_fire(fires, used, 1000, (0.0, 0.0), 128) is None      # each fire used once
