"""The three event views of the match page: Head to Head, Activity, Map Zones (ก้อน 3)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration


def _seed(app_env, pg, bundle_dir):
    from tests.server.apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    return payload, match_id


def test_findings_and_team_read_the_precomputed_layer(app_env, pg, bundle_dir, monkeypatch):
    """ก้อน 0: the two endpoints must not rebuild MatchData when the bundle has `analysis/`."""
    from iaserver.coach.data import MatchData

    payload, match_id = _seed(app_env, pg, bundle_dir)
    try:
        def forbidden(*args, **kwargs):
            raise AssertionError("MatchData.load must not run when the analysis layer exists")

        monkeypatch.setattr(MatchData, "load", classmethod(forbidden))
        findings = app_env.client.get(f"/matches/{match_id}/findings").json()
        assert findings["players"], "the findings come from the stored layer"
        assert findings["mvp"] in findings["players"]
        # names are resolved from Postgres, not from the layer
        scoreboard = app_env.client.get(f"/matches/{match_id}").json()
        by_label = {player["label"]: player["name"] for player in scoreboard["players"]}
        assert findings["players"]["P1"]["name"] == by_label["P1"]

        team = app_env.client.get(f"/matches/{match_id}/team?team=a").json()
        assert team["items"] or team["patterns"]["ours"]["t_sites"] or team["rounds_played"] > 0
        assert team["you"] is False and team["your_team"] is None
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_head_to_head_pairs_both_ways(app_env, pg, bundle_dir):
    payload, match_id = _seed(app_env, pg, bundle_dir)
    try:
        body = app_env.client.get(f"/matches/{match_id}/head-to-head").json()
        labels = {player["label"] for player in body["players"]}
        assert labels == {f"P{n}" for n in range(1, len(payload["players"]) + 1)}
        assert body["pairs"], "a match with kills must have pairs"
        for pair in body["pairs"]:
            assert pair["attacker"] in labels and pair["victim"] in labels
            assert pair["kills"] >= 0 and pair["damage"] >= 0
            assert pair["attacker"] != pair["victim"]      # no self-pairs, no team kills
        # every pair comes from the same two teams: a pair inside one team would be a team kill
        team_of = {player["label"]: player["team"] for player in body["players"]}
        assert all(team_of[pair["attacker"]] != team_of[pair["victim"]] for pair in body["pairs"])
        # no steam id leaves the endpoint (labels only)
        assert "steam_id" not in str(body)
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_activity_is_players_by_rounds_with_totals(app_env, pg, bundle_dir):
    payload, match_id = _seed(app_env, pg, bundle_dir)
    try:
        body = app_env.client.get(f"/matches/{match_id}/activity").json()
        assert len(body["players"]) == len(payload["players"])
        round_numbers = [round["round_no"] for round in body["rounds"]]
        assert round_numbers == sorted(round_numbers)
        for player in body["players"]:
            assert [r["round_no"] for r in player["rounds"]] == round_numbers
            assert player["kills"] == sum(r["kills"] for r in player["rounds"])
            assert player["deaths"] == sum(r["deaths"] for r in player["rounds"])
            assert player["damage"] == round(sum(r["damage"] for r in player["rounds"]))
        total_kills = sum(player["kills"] for player in body["players"])
        assert total_kills > 0
        assert "steam_id" not in str(body)
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_zones_filters_and_shares(app_env, pg, bundle_dir):
    payload, match_id = _seed(app_env, pg, bundle_dir)
    label = "P1"
    try:
        team = app_env.client.get(f"/matches/{match_id}/zones?scope=team&label={label}").json()
        assert team["events"] > 0
        assert team["kills"] + team["deaths"] == team["events"]
        shares = sum(zone["share"] for zone in team["zones"])
        assert shares == pytest.approx(1.0, abs=0.01)   # per-zone shares are rounded to 4 dp
        assert team["zones"] == sorted(team["zones"], key=lambda z: (-z["events"], z["name"]))
        assert all(zone["tone"] in ("good", "bad", "even", "none") for zone in team["zones"])

        me = app_env.client.get(f"/matches/{match_id}/zones?scope=me&label={label}").json()
        assert me["events"] <= team["events"]

        # a side filter can only remove events, and the phase split adds up to the unfiltered total
        t_side = app_env.client.get(
            f"/matches/{match_id}/zones?scope=team&label={label}&side=T").json()
        ct_side = app_env.client.get(
            f"/matches/{match_id}/zones?scope=team&label={label}&side=CT").json()
        assert t_side["events"] + ct_side["events"] == team["events"]
        pre = app_env.client.get(
            f"/matches/{match_id}/zones?scope=team&label={label}&phase=pre").json()
        post = app_env.client.get(
            f"/matches/{match_id}/zones?scope=team&label={label}&phase=post").json()
        assert pre["events"] + post["events"] == team["events"]

        # the colour rule is ours: above 1.15 good, below 0.85 bad
        for zone in team["zones"]:
            if zone["kd"] is None:
                assert zone["tone"] == "none"
            elif zone["kd"] > 1.15:
                assert zone["tone"] == "good"
            elif zone["kd"] < 0.85:
                assert zone["tone"] == "bad"
            else:
                assert zone["tone"] == "even"

        bad = app_env.client.get(f"/matches/{match_id}/zones?side=CTX")
        assert bad.status_code == 422
        # an unknown label must not silently count somebody else (review R199)
        unknown = app_env.client.get(f"/matches/{match_id}/zones?scope=me&label=P99")
        assert unknown.status_code == 404
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
