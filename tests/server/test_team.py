"""Team analysis (next-phase §D1–D3, server/iaserver/analysis/team.py).

The pure parts are tested on hand-made frames (zone map, control buckets, first contact, commit
threshold); the endpoint is tested through the local bundle fixture.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from iaserver.analysis.team import (
    COMMIT_UNITS, _clusters, _commit_seconds, _control, _first_contact, _hold_summary, _site_hit,
    _utility_summary, _zones_from_events, zone_at, zone_owners,
)


def tracks(rows: dict[int, list[tuple[str, str, float, float]]]) -> dict[int, dict]:
    """[(tick, [(team, zone, x, y), ...])] -> {tick: {label: (team, zone, x, y)}}."""
    return {tick: {f"p{i}": value for i, value in enumerate(values)}
            for tick, values in rows.items()}


def test_zone_map_is_learned_from_the_event_places():
    kills = pd.DataFrame([
        {"attacker_x": 0.0, "attacker_y": 0.0, "attacker_place": "Middle",
         "victim_x": 200.0, "victim_y": 0.0, "victim_place": "Middle"},
        {"attacker_x": -100.0, "attacker_y": 100.0, "attacker_place": "Middle",
         "victim_x": 5000.0, "victim_y": 5000.0, "victim_place": "Palace"},
        {"attacker_x": 5000.0, "attacker_y": 5000.0, "attacker_place": "Palace",
         "victim_x": None, "victim_y": None, "victim_place": None},
    ])
    zones = _zones_from_events(kills, None)
    assert set(zones) == {"Middle", "Palace"}
    assert zones["Middle"]["x"] == pytest.approx(33.3, abs=0.2)
    assert zone_at(zones, 0.0, 0.0) == "Middle"
    assert zone_at(zones, 4950.0, 4950.0) == "Palace"
    assert zone_at(zones, 20_000.0, 0.0) is None       # further than ZONE_MAX_UNITS: unnamed


def test_control_counts_a_sustained_loss_and_ignores_a_skirmish():
    # 5 s buckets: a owns X in 0/5; b takes it at 10 and keeps it at 15 -> one loss at 10 s
    # a owns Y, b flips it at 5 but a takes it back at 10 -> a skirmish, no loss
    rows = {
        0: [("a", "X", 0, 0), ("a", "Y", 0, 0)],
        320: [("a", "X", 0, 0), ("a", "Y", 0, 0)],
        640: [("b", "X", 0, 0), ("b", "Y", 0, 0)],
        960: [("b", "X", 0, 0), ("a", "Y", 0, 0)],
    }
    timeline, losses = _control(tracks(rows), freeze_end=0, tickrate=64, team="a")
    assert losses == {"X": 10}
    assert timeline == [{"zone": "X", "second": 10}]


def test_zone_owners_are_5s_buckets_for_both_teams():
    # §C overlay: the same bucket rule as §D1, but without the loss logic and for both teams
    rows = {
        0: [("a", "X", 0, 0), ("b", "Y", 0, 0)],
        320: [("a", "X", 0, 0), ("b", "Y", 0, 0)],
        640: [("a", "X", 0, 0), ("a", "Y", 0, 0)],
        960: [("b", "X", 0, 0), ("b", "Y", 0, 0)],
    }
    out = zone_owners(tracks(rows), freeze_end=0, tickrate=64)
    assert [bucket["second"] for bucket in out] == [0, 5, 10, 15]
    assert out[0]["owners"] == {"X": "a", "Y": "b"}
    assert out[2]["owners"] == {"X": "a", "Y": "a"}
    assert out[3]["owners"] == {"X": "b", "Y": "b"}


def test_zone_owners_leave_a_tie_out_and_ignore_pre_freeze():
    rows = {
        -64: [("a", "X", 0, 0)],                    # before freeze end: not a bucket
        0: [("a", "X", 0, 0), ("b", "X", 0, 0)],    # tie: no state at all
    }
    out = zone_owners(tracks(rows), freeze_end=0, tickrate=64)
    assert out == [{"second": 0, "owners": {}}]


def test_a_site_hit_needs_three_players_near_the_site_centroid():
    zones = {"BombsiteA": {"x": 0.0, "y": 0.0, "count": 6},
             "BombsiteB": {"x": 5000.0, "y": 5000.0, "count": 6}}
    rows = {0: [("a", "BombsiteA", 0.0, 0.0), ("a", "BombsiteA", 200.0, 0.0),
                ("a", "PalaceAlley", 400.0, 0.0), ("b", "BombsiteB", 5000.0, 5000.0)]}
    hit = _site_hit(tracks(rows), freeze_end=0, tickrate=64, side_team="a", zones=zones)
    assert hit == {"site": "A", "second": 0, "players": 3}
    # the first bucket that reaches 3 wins, not the later bucket with five players (R173)
    rows[320] = [("a", "BombsiteA", 0.0, 0.0), ("a", "BombsiteA", 100.0, 0.0),
                 ("a", "BombsiteA", 200.0, 0.0), ("a", "BombsiteA", 300.0, 0.0),
                 ("a", "BombsiteA", 400.0, 0.0)]
    later = _site_hit(tracks(rows), 0, 64, "a", zones)
    assert later == {"site": "A", "second": 0, "players": 3}
    # two players only: no hit (the plant fallback is applied by the caller, not here)
    rows[0] = [("a", "BombsiteA", 0.0, 0.0), ("a", "BombsiteA", 200.0, 0.0)]
    assert _site_hit(tracks({0: rows[0]}), 0, 64, "a", zones) is None


def test_repeated_utility_is_one_spot_per_type_in_three_rounds():
    points = [{"type": "smoke", "x": 100.0, "y": 100.0, "round_no": r, "second": 10.0}
              for r in (1, 2, 3)]
    points.append({"type": "smoke", "x": 140.0, "y": 120.0, "round_no": 4, "second": 11.0})
    points.append({"type": "molotov", "x": 900.0, "y": 900.0, "round_no": 1, "second": 5.0})
    out = _utility_summary(points, {"Middle": {"x": 100.0, "y": 100.0, "count": 4}})
    assert [row["type"] for row in out] == ["smoke"]          # the molotov is only one round
    assert out[0]["rounds"] == 4 and out[0]["zone"] == "Middle"
    assert [ref["round_no"] for ref in out[0]["refs"]] == [1, 2, 3, 4]


def test_a_ct_hold_needs_the_same_player_in_the_same_spot_three_rounds():
    points = [{"round_no": r, "label": "P1", "zone": "Middle", "x": 0.0, "y": 0.0}
              for r in (1, 2, 3)]
    points.append({"round_no": 4, "label": "P2", "zone": "Middle", "x": 0.0, "y": 0.0})
    out = _hold_summary(points, {"Middle": {"x": 0.0, "y": 0.0, "count": 4}})
    assert [(row["label"], row["rounds"]) for row in out] == [("P1", 3)]
    assert out[0]["zone"] == "Middle" and out[0]["refs"][0]["second"] == 15


def test_clusters_are_anchored_on_the_first_point_not_a_drifting_mean():
    # 0, 290, 440 in a line: 290 is within 300 of 0, but 440 is 440 from the anchor -> two spots
    points = [{"round_no": 1, "second": 1.0, "x": 0.0, "y": 0.0},
              {"round_no": 2, "second": 1.0, "x": 290.0, "y": 0.0},
              {"round_no": 3, "second": 1.0, "x": 440.0, "y": 0.0}]
    clusters = _clusters(points, 300.0)
    assert [cluster["n"] for cluster in clusters] == [2, 1]


def test_first_contact_uses_the_attacker_position_when_the_enemy_pushes():
    damages = pd.DataFrame([
        {"round_no": 1, "tick": 1000, "attacker_side": "CT", "victim_side": "T",
         "is_team": False, "attacker_x": 100.0, "attacker_y": 200.0, "attacker_place": "BombsiteB",
         "victim_x": 110.0, "victim_y": 210.0, "victim_place": "BombsiteB"},
        {"round_no": 1, "tick": 900, "attacker_side": "T", "victim_side": "CT",
         "is_team": False, "attacker_x": -50.0, "attacker_y": 0.0, "attacker_place": "Middle",
         "victim_x": 0.0, "victim_y": 0.0, "victim_place": "Middle"},
        {"round_no": 1, "tick": 800, "attacker_side": "CT", "victim_side": "CT",
         "is_team": True, "attacker_x": 0.0, "attacker_y": 0.0, "attacker_place": "Middle",
         "victim_x": 0.0, "victim_y": 0.0, "victim_place": "Middle"},
    ])
    contact = _first_contact(1, None, damages, freeze_end=0, tickrate=64, our_side="CT",
                             zones={"Middle": {"x": -50.0, "y": 0.0, "count": 6}})
    assert contact is not None
    assert contact["tick"] == 900                  # the earliest enemy-to-enemy damage
    assert contact["zone"] == "Middle"             # the attacker's place: they came from mid
    assert contact["x"] == -50.0                   # the attacker's position, not the victim's
    assert contact["enemy_attacked"] is True
    # a place name we could not confirm in the zone map falls back to the nearest callout
    other = _first_contact(1, None, damages, freeze_end=0, tickrate=64, our_side="CT", zones={})
    assert other is not None and other["zone"] is None


def test_commit_seconds_needs_three_players_to_move():
    start = 1000
    rows: dict[int, list[tuple[str, str, float, float]]] = {}
    for i, tick in enumerate((start, start + 320, start + 640)):
        moved = i >= 1
        rows[tick] = [("a", "Middle", 0 + (COMMIT_UNITS if moved else 0), 0),
                      ("a", "Middle", 100 + (COMMIT_UNITS if moved else 0), 0),
                      ("a", "Middle", 200 + (COMMIT_UNITS if moved else 0), 0),
                      ("a", "Middle", 300, 0),
                      ("b", "Middle", 10, 10)]
    result = _commit_seconds(tracks(rows), start, "a")
    assert result == 320                            # the first sample where three moved 13 m
    assert _commit_seconds(tracks(rows), start, "b") is None   # only one player on b


# --------------------------------------------------------------------------- endpoint
@pytest.mark.integration
def test_team_endpoint_analyses_the_losing_team_by_default(app_env, pg, bundle_dir):
    from .apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    try:
        response = app_env.client.get(f"/matches/{match_id}/team")
        assert response.status_code == 200
        body = response.json()
        # the seeded user is not a player and has no uploader relation: the loser is analysed
        winner = payload["match"]["winner"]
        assert body["team"] == ("b" if winner == "a" else "a")
        assert body["you"] is False and body["your_team"] is None
        assert body["zones"] and all({"name", "x", "y"} <= set(zone) for zone in body["zones"])
        assert body["deaths"]
        for item in body["items"]:
            assert item["sentence"] and item["value"]
            for round_ref in item["rounds"]:
                assert 1 <= round_ref["round_no"] <= payload["match"]["rounds_played"]
                assert round_ref["second"] is None or round_ref["second"] >= 0
        for loss in body["zone_losses"]:
            assert loss["zone"] and loss["second"] >= 0
        # §D4-D5: their patterns and ours
        assert set(body["patterns"]) == {"ours", "theirs"}
        for key in ("ours", "theirs"):
            block = body["patterns"][key]
            assert {"t_rounds", "t_sites", "utility", "ct_holds"} <= set(block)
            assert 0 <= block["t_rounds"] <= payload["match"]["rounds_played"]
            for row in block["t_sites"]:
                assert row["site"] in ("A", "B") and row["rounds"] >= 1
                assert all(1 <= ref["round_no"] <= payload["match"]["rounds_played"]
                           for ref in row["refs"])
            for row in block["utility"]:
                assert row["rounds"] >= body["units"]["pattern_min_rounds"]
                assert all(1 <= ref["round_no"] <= payload["match"]["rounds_played"]
                           for ref in row["refs"])
            for row in block["ct_holds"]:
                assert row["rounds"] >= body["units"]["pattern_min_rounds"] and row["zone"]
                assert all(ref["second"] == body["units"]["ct_hold_second"]
                           for ref in row["refs"])
        text = response.text
        for player in payload["players"]:
            assert str(player["steam_id"]) not in text
        other = app_env.client.get(f"/matches/{match_id}/team?team=a").json()
        assert other["team"] == "a"
        assert app_env.client.get(f"/matches/{match_id}/team?team=x").status_code == 422
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


@pytest.mark.integration
def test_team_endpoint_needs_a_replay(app_env, pg, bundle_dir):
    from .apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    try:
        # ก้อน 0: the team analysis is precomputed, so it survives the replay layer being gone
        pg.execute("delete from match_artifacts where match_id = %s and layer = 'replay'",
                   (match_id,))
        assert app_env.client.get(f"/matches/{match_id}/team").status_code == 200
        # without the analysis layer too, there is nothing to read and no replay to recompute from
        pg.execute("delete from match_artifacts where match_id = %s and layer = 'analysis'",
                   (match_id,))
        response = app_env.client.get(f"/matches/{match_id}/team")
        assert response.status_code == 404
        assert "replay" in response.json()["detail"]
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


@pytest.mark.integration
def test_rating_breakdown_can_return_the_round_bars(app_env, pg, bundle_dir):
    from .apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    player = next(p for p in payload["players"] if p.get("kills"))
    steam_id = str(player["steam_id"])
    try:
        body = app_env.client.get(
            f"/matches/{match_id}/rating-breakdown?steam_id={steam_id}&by_round=true").json()
        assert body["parts"] and body["rounds"]
        assert body["total"] == pytest.approx(sum(row["total"] for row in body["rounds"]), abs=1e-6)
        assert [row["round_no"] for row in body["rounds"]] == sorted(
            row["round_no"] for row in body["rounds"])
        assert all(abs(row["total"]) < 1.0 for row in body["rounds"])   # a fraction of the round
        assert "rounds" not in app_env.client.get(
            f"/matches/{match_id}/rating-breakdown?steam_id={steam_id}").json()
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


@pytest.mark.integration
def test_match_data_carries_the_team_analysis_for_the_coach(bundle_dir):
    """The coach's §E tools read the same analysis the Team tab shows (one build per request)."""
    from iaserver.coach import tools
    from iaserver.coach.data import MatchData

    data = MatchData.from_bundle(bundle_dir)
    assert data.team and set(data.team) == {"a", "b"}
    patterns = tools.team_patterns(data)
    assert patterns["team"] in ("a", "b")
    assert patterns["items"] and patterns["items"][0]["rounds"]
    assert patterns["patterns"] and set(patterns["patterns"]) == {"ours", "theirs"}
    assert patterns["patterns"]["ours"]["t_rounds"] >= 1
    assert any(patterns["patterns"][key]["t_sites"] or patterns["patterns"][key]["utility"]
               or patterns["patterns"][key]["ct_holds"] for key in ("ours", "theirs"))
    zones = tools.zone_control(data)
    assert zones["zones"] and zones["deaths_by_zone"]
    link = tools.replay_link(data, patterns["items"][0]["rounds"][0]["round_no"], 12)
    assert link["url"].startswith("?tab=replay&round=")


@pytest.mark.integration
def test_team_endpoint_falls_back_to_the_uploader(app_env, pg, bundle_dir):
    from . import dbutil
    from .apibase import STEAM, seed_match, user_row

    payload, match_id = seed_match(pg, bundle_dir)
    player = next(p for p in payload["players"] if p["team"] == "a")
    pg.execute("update match_players set steam_id = %s where match_id = %s and steam_id = %s",
               (STEAM, match_id, player["steam_id"]))
    user = user_row(pg, STEAM)
    pg.execute("insert into user_matches (user_id, match_id, relation) values (%s, %s, 'uploader')",
               (user["user_id"], match_id))
    try:
        body = app_env.client.get(f"/matches/{match_id}/team").json()
        assert body["team"] == "a"                # the uploader's team, not the loser
        assert body["you"] is False and body["your_team"] is None
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])


@pytest.mark.integration
def test_team_endpoint_uses_the_readers_team(app_env, pg, bundle_dir):
    from . import dbutil
    from .apibase import STEAM, login, seed_match, user_row

    payload, match_id = seed_match(pg, bundle_dir)
    player = next(p for p in payload["players"] if p["team"] == "a")
    pg.execute("update match_players set steam_id = %s where match_id = %s and steam_id = %s",
               (STEAM, match_id, player["steam_id"]))
    user = user_row(pg, STEAM)
    login(app_env, user)
    try:
        body = app_env.client.get(f"/matches/{match_id}/team").json()
        assert body["team"] == "a" and body["you"] is True and body["your_team"] == "a"
    finally:
        app_env.app.dependency_overrides.clear()
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])
