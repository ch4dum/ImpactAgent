"""Map Zones / Head to Head rules from the review (R198-R201), on a real bundle where it matters."""

from __future__ import annotations

import pandas as pd
import pytest

from iaserver.analysis.replay_view import label_map
from iaserver.analysis.zones import build_zone_stats, focus_ids

ROWS = [
    {"steam_id": "1", "team": "a", "kills": 20, "deaths": 10},
    {"steam_id": "2", "team": "a", "kills": 10, "deaths": 12},
    {"steam_id": "3", "team": "b", "kills": 5, "deaths": 15},
]


def test_focus_includes_the_pseudonym_of_a_redacted_player():
    """R198: after a redact job the event tables carry the pseudonym, not the steam id."""
    label_of = label_map(ROWS, {"2": "pseudo-2"})
    me = focus_ids(ROWS, label_of, "me", label_of["2"])
    assert me == {"2", "pseudo-2"}
    team = focus_ids(ROWS, label_of, "team", label_of["1"])
    assert {"1", "2", "pseudo-2"} <= team and "3" not in team


def test_unknown_label_is_not_somebody_else():
    """R199: a label that is not in the match returns None (the route answers 404)."""
    label_of = label_map(ROWS)
    assert focus_ids(ROWS, label_of, "me", "P9") is None


def test_pre_and_post_plant_split_a_kill_on_the_plant_tick_once():
    """R200: a kill exactly on the plant tick is post-plant only, so pre + post == all."""
    kills = pd.DataFrame([
        {"round_no": 1, "tick": 1000, "attacker_id": "1", "victim_id": "3", "attacker_side": "T",
         "victim_side": "CT", "attacker_place": "A", "victim_place": "A", "is_team_kill": False,
         "is_suicide": False, "post_match": False, "attacker_x": 0, "attacker_y": 0,
         "victim_x": 10, "victim_y": 10},
        {"round_no": 1, "tick": 900, "attacker_id": "1", "victim_id": "3", "attacker_side": "T",
         "victim_side": "CT", "attacker_place": "A", "victim_place": "A", "is_team_kill": False,
         "is_suicide": False, "post_match": False, "attacker_x": 0, "attacker_y": 0,
         "victim_x": 10, "victim_y": 10},
    ])
    rounds = [{"round_no": 1, "plant_tick": 1000, "freeze_end_tick": 0}]
    counts = {phase: build_zone_stats(kills=kills, damages=None, rounds=rounds, focus={"1"},
                                      phase=phase)["kills"] for phase in ("all", "pre", "post")}
    assert counts == {"all": 2, "pre": 1, "post": 1}


def test_head_to_head_kills_equal_the_scoreboard(bundle_dir):
    """R201: post-match kills are not part of the match; h2h per attacker == scoreboard kills."""
    from iaserver.pipeline import rows
    from iaserver.pipeline.analysis import head_to_head
    from iaserver.pipeline.bundle import read_bundle

    data = read_bundle(bundle_dir, layers=("events", "derived"))
    payload = rows.bundle_payload(data["manifest"], data["events"], data["derived"],
                                  versions=data["manifest"]["versions"])
    label_of = label_map(payload["players"])
    table = head_to_head(data["events"], label_of)
    by_attacker = table.groupby("attacker")["kills"].sum().to_dict()
    checked = 0
    for player in payload["players"]:
        label = label_of[str(player["steam_id"])]
        assert by_attacker.get(label, 0) == player["kills"], (label, player["kills"])
        checked += 1
    assert checked == 10
    kills = data["events"]["kills"]
    if "post_match" in kills.columns and not kills["post_match"].any():
        pytest.skip("this bundle has no post-match kill to exclude (the equality still holds)")
