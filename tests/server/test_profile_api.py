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


def test_profile_teammates_group_the_other_nine(app_env, pg, bundle_dir):
    from tests.server.apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    steam_id = str(payload["players"][0]["steam_id"])
    user_id = _user_for_player(pg, steam_id)
    try:
        body = app_env.client.get(f"/players/{steam_id}/teammates?last_n=30").json()
        mates = body["teammates"]
        assert len(mates) == len(payload["players"]) - 1
        assert steam_id not in {mate["steam_id"] for mate in mates}
        assert all(mate["matches"] == 1 and 0 <= mate["win_pct"] <= 100 for mate in mates)
        # a profile that does not exist is still a 404 (privacy §9)
        assert app_env.client.get("/players/76561190000009999/teammates").status_code == 404
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from auth.users where id = %s", (user_id,))
