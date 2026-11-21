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

        rows = app_env.client.get(f"/players/{steam_id}/matches?limit=5").json()["matches"]
        assert rows and rows[0]["match_id"] == match_id
        assert "aim_score" in rows[0] and "metrics" not in rows[0]

        metrics = app_env.client.get(f"/players/{steam_id}/metrics?last_n=30").json()
        assert metrics["metrics"]["aim_score"] is not None
        assert metrics["metrics"]["aim_score_matches"] >= 1
        assert metrics["metrics"]["aim_score"] == pytest.approx(
            [row for row in rows if row["aim_score"] is not None][0]["aim_score"], abs=0.11)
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
