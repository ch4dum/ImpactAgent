"""`GET /matches/{id}/wp`: the win-probability track for the round timeline (Phase 5 UI).

The WP model output is not stored (wp_states holds the *training states*: features + `t_won`), so
the API runs `impactagent.ratings.wp_model.predict_wp` over the match's states. That is a public
function of the library (project conventions: the pipeline/server calls those only), and it is cheap: a few
hundred rows per match.
"""

from __future__ import annotations

import pytest

from .apibase import seed_match

pytestmark = pytest.mark.integration


def test_wp_returns_a_downsampled_curve(app_env, pg, bundle_dir):
    payload, match_id = seed_match(pg, bundle_dir)
    try:
        response = app_env.client.get(f"/matches/{match_id}/wp?max_points=50")
        assert response.status_code == 200
        body = response.json()
        assert body["tickrate"] == payload["match"]["tickrate"]
        points = body["points"]
        assert 1 <= len(points) <= 50
        assert all(0.0 <= point["wp"] <= 1.0 for point in points)
        assert [p["tick"] for p in points] == sorted(p["tick"] for p in points)
        rounds = body["rounds"]
        assert len(rounds) == payload["match"]["rounds_played"]
        assert [r["round_no"] for r in rounds] == list(range(1, len(rounds) + 1))
        for round_info in rounds:
            assert 0.0 <= round_info["opening_wp"] <= 1.0
            assert 0.0 <= round_info["closing_wp"] <= 1.0
            assert round_info["winner_side"] in ("CT", "T")
        # no player identity may leak from wp_states.event_ref
        text = response.text
        for player in payload["players"]:
            assert player["steam_id"] not in text
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_wp_unknown_match_is_404(app_env):
    missing = "00000000-0000-0000-0000-000000000000"
    assert app_env.client.get(f"/matches/{missing}/wp").status_code == 404
    assert app_env.client.get("/matches/not-a-uuid/wp").status_code == 400


def test_wp_without_a_derived_artifact_is_404(app_env, pg, bundle_dir):
    payload, match_id = seed_match(pg, bundle_dir)
    try:
        pg.execute("delete from match_artifacts where match_id = %s and layer = 'derived'",
                   (match_id,))
        response = app_env.client.get(f"/matches/{match_id}/wp")
        assert response.status_code == 404
        assert "derived" in response.json()["detail"]
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
