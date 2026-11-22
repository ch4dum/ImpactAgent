"""Profile / list endpoints used by the new shell (§A) and the aim score (§F)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.integration


def _user_for_player(pg, steam_id: str) -> str:
    from tests.server import dbutil

    return dbutil.make_user(pg, steam_id, name=f"p{steam_id[-2:]}")


def test_match_and_lists_carry_the_aim_score(app_env, pg, bundle_dir):
    from tests.server.apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    steam_id = str(payload["players"][0]["steam_id"])
    user_id = _user_for_player(pg, steam_id)
    try:
        match = app_env.client.get(f"/matches/{match_id}").json()
        scores = [player["aim_score"] for player in match["players"]]
        assert len(scores) == 10
        assert all(score is None or 0 <= score <= 100 for score in scores)
        assert any(score is not None for score in scores)
        # ก้อน 2: the header's data source, and the two rating columns of the list
        assert match["match"]["source"] in ("upload", "mm", "faceit")
        # ก้อน 1: our four ratings are in the metric jsonb of every player
        first = match["players"][0]["metrics"]["all"]
        assert "utility_score" in first and "positioning_score" in first
        assert "clutch_rating" in first and "opening_rating" in first

        rows = app_env.client.get(f"/players/{steam_id}/matches?limit=5").json()["matches"]
        assert rows and rows[0]["match_id"] == match_id
        assert "aim_score" in rows[0] and "metrics" not in rows[0]
        assert rows[0]["source"] == match["match"]["source"]
        assert rows[0]["rating"] is not None and rows[0]["utility_score"] is not None
        # the naming rule for someone who was not in the match: Team <best rated player>
        assert rows[0]["team_top"]

        metrics = app_env.client.get(f"/players/{steam_id}/metrics?last_n=30").json()
        assert metrics["metrics"]["aim_score"] is not None
        assert metrics["metrics"]["aim_score_matches"] >= 1
        assert metrics["metrics"]["aim_score"] == pytest.approx(
            [row for row in rows if row["aim_score"] is not None][0]["aim_score"], abs=0.11)
        # `cross_match: mean` for the new scores: a mean + how many matches fed it
        assert metrics["metrics"]["utility_score"] == pytest.approx(rows[0]["utility_score"], abs=0.11)
        assert metrics["metrics"]["utility_score_matches"] == 1
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from auth.users where id = %s", (user_id,))


def test_profile_teammates_group_the_same_side_only(app_env, pg, bundle_dir):
    from tests.server.apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    steam_id = str(payload["players"][0]["steam_id"])
    side = next(p["team"] for p in payload["players"] if str(p["steam_id"]) == steam_id)
    user_id = _user_for_player(pg, steam_id)
    try:
        body = app_env.client.get(f"/players/{steam_id}/teammates?last_n=30").json()
        mates = body["teammates"]
        expected = len([p for p in payload["players"] if p["team"] == side]) - 1
        assert len(mates) == expected == 4          # the other side never counts as a teammate
        names = {str(p["name"]) for p in payload["players"] if p["team"] == side}
        assert {mate["name"] for mate in mates} <= names
        assert all(mate["matches"] == 1 and 0 <= mate["win_pct"] <= 100 for mate in mates)
        # privacy §9: no steam id and no cross-match stats of another person
        assert all("steam_id" not in mate and "kd" not in mate and "kills" not in mate
                   for mate in mates)
        assert body["matches"] == 1
        # a redacted teammate is not counted
        pg.execute("update match_players set redacted = true where match_id = %s and steam_id = %s",
                   (match_id, next(p["steam_id"] for p in payload["players"]
                                   if p["team"] == side and str(p["steam_id"]) != steam_id)))
        assert len(app_env.client.get(f"/players/{steam_id}/teammates").json()["teammates"]) == 3
        # a profile that does not exist is still a 404
        assert app_env.client.get("/players/76561190000009999/teammates").status_code == 404
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from auth.users where id = %s", (user_id,))


def test_old_match_backfills_the_new_scores(app_env, pg, bundle_dir):
    """A row stored before the ratings existed still shows Utility / Positioning / Opening."""
    from psycopg.types.json import Jsonb

    from tests.server.apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    steam_id = str(payload["players"][0]["steam_id"])
    user_id = _user_for_player(pg, steam_id)
    try:
        row = pg.execute("select metrics from match_players where match_id = %s and steam_id = %s",
                         (match_id, steam_id)).fetchone()
        metrics = row["metrics"]
        for key in ("utility_score", "positioning_score", "opening_rating", "clutch_rating"):
            metrics["all"].pop(key, None)
        pg.execute("update match_players set metrics = %s where match_id = %s and steam_id = %s",
                   (Jsonb(metrics), match_id, steam_id))

        match = app_env.client.get(f"/matches/{match_id}").json()
        me = next(p for p in match["players"] if p["steam_id"] == steam_id)
        all_metrics = me["metrics"]["all"]
        assert all_metrics["utility_score"][0] is not None
        assert all_metrics["positioning_score"][0] is not None
        assert all_metrics["opening_rating"][0] is not None
        # clutching needs the clutches table: never guessed from the counts
        assert "clutch_rating" not in all_metrics

        rows = app_env.client.get(f"/players/{steam_id}/matches?limit=5").json()["matches"]
        assert rows[0]["utility_score"] == pytest.approx(all_metrics["utility_score"][0])
        cross = app_env.client.get(f"/players/{steam_id}/metrics?last_n=30").json()["metrics"]
        assert cross["utility_score"] == pytest.approx(all_metrics["utility_score"][0], abs=0.11)
        assert cross["utility_score_matches"] == 1
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
