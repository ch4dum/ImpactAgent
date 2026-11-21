"""Bomb-site labels: the demo's raw bomb-target id must never reach a player."""

from __future__ import annotations

import pandas as pd

from iaserver.pipeline.sites import site_labels


def _kills() -> pd.DataFrame:
    # two kills on A (x≈1000) and two on B (x≈-1000)
    return pd.DataFrame([
        {"attacker_place": "BombsiteA", "attacker_x": 1000.0, "attacker_y": 0.0,
         "victim_place": None, "victim_x": None, "victim_y": None},
        {"attacker_place": None, "attacker_x": None, "attacker_y": None,
         "victim_place": "BombsiteA", "victim_x": 1100.0, "victim_y": 20.0},
        {"attacker_place": "BombsiteB", "attacker_x": -1000.0, "attacker_y": 0.0,
         "victim_place": None, "victim_x": None, "victim_y": None},
        {"attacker_place": None, "attacker_x": None, "attacker_y": None,
         "victim_place": "BombsiteB", "victim_x": -900.0, "victim_y": 30.0},
    ])


def _bomb() -> pd.DataFrame:
    # planted frames: round 1 near A, round 2 near B, round 3 near A
    return pd.DataFrame([
        {"round_no": 1, "tick": 100, "x": 1200, "y": 0, "kind": 2},
        {"round_no": 2, "tick": 100, "x": -1200, "y": 0, "kind": 2},
        {"round_no": 3, "tick": 100, "x": 1300, "y": 10, "kind": 2},
        {"round_no": 3, "tick": 90, "x": 0, "y": 0, "kind": 1},
    ])


def test_raw_entity_ids_become_a_and_b():
    # one raw id per site per match; the same 180/179 ids are just this demo's entity lump
    labels = site_labels({1: "180", 2: "179", 3: "180"}, _kills(), _bomb(), scale=1.0)
    assert labels == {1: "A", 2: "B", 3: "A"}


def test_one_raw_id_can_mean_a_in_another_demo():
    labels = site_labels({1: "96", 2: "362"}, _kills(), _bomb(), scale=1.0)
    assert labels == {1: "A", 2: "B"}


def test_unknown_evidence_returns_nothing_not_a_guess():
    assert site_labels({1: "180"}, None, None) == {}
    assert site_labels({}, _kills(), _bomb()) == {}
    # planted frame missing for round 2: only round 1 can be labelled
    no_round_2 = _bomb()[_bomb()["round_no"] != 2]
    labels = site_labels({1: "180", 2: "180"}, _kills(), no_round_2, scale=1.0)
    assert labels == {1: "A"}


def test_one_centroid_is_not_enough():
    """Only A callouts in the kill feed: every plant would look like A, so publish nothing."""
    only_a = _kills()[_kills()["attacker_place"] != "BombsiteB"]
    only_a = only_a[only_a["victim_place"] != "BombsiteB"]
    assert site_labels({1: "180", 2: "179"}, only_a, _bomb(), scale=1.0) == {}


def test_conflicting_labels_for_one_raw_id_are_not_published():
    """The same raw id on both sites means at least one plant was placed wrong: no result."""
    kills = _kills()
    # round 3 is a planted frame near A but its raw id is 179, which round 2 used for B
    labels = site_labels({1: "180", 2: "179", 3: "179"}, kills, _bomb(), scale=1.0)
    assert labels == {1: "A"}


def test_scale_is_applied():
    # the replay stores quantized coordinates; scale 0.09 turns 13333 into 1200
    bomb = _bomb().assign(x=[13333, -13333, 14444, 0], y=[0, 0, 111, 0])
    labels = site_labels({1: "180", 2: "179", 3: "180"}, _kills(), bomb, scale=0.09)
    assert labels == {1: "A", 2: "B", 3: "A"}
