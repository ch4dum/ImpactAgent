"""`/players/{id}/metrics` cross-match maths without a database (review R187, R204)."""

from __future__ import annotations

import pytest

from iaserver.api.routes.players import aggregate_player_metrics

RULES = {"utility_score": "mean", "clutch_rating": "mean", "opening_rating": "mean",
         "kills": "sum", "adr": "sum_numden"}
UNITS = {"utility_score": "score", "clutch_rating": "pt", "opening_rating": "pt"}


def _row(utility, clutch, opening, kills, dmg, rounds):
    return {"rounds_played": rounds, "metrics": {"all": {
        "utility_score": [utility, None, None], "clutch_rating": [clutch, None, None],
        "opening_rating": [opening, None, None], "kills": [kills, None, None],
        "adr": [dmg / rounds, dmg, rounds]}}}


def test_mean_skips_null_matches_and_counts_them():
    rows = [_row(60.0, 0.14, 0.04, 20, 2000, 20), _row(None, None, None, 10, 1000, 20),
            _row(80.0, 0.17, -0.02, 5, 1500, 10)]
    out = aggregate_player_metrics(rows, [], RULES, UNITS)
    assert out["utility_score"] == 70.0 and out["utility_score_matches"] == 2
    # ± ratings keep two decimals: (0.14 + 0.17) / 2 = 0.155 -> 0.15/0.16, never 0.1 or 0.2
    assert out["clutch_rating"] == pytest.approx(0.155, abs=0.006)
    assert out["opening_rating"] == pytest.approx(0.01, abs=1e-9)
    assert out["clutch_rating_matches"] == 2
    assert out["kills"] == 35
    assert out["adr"] == pytest.approx(4500 / 50)


def test_all_null_is_null_with_zero_matches():
    out = aggregate_player_metrics([_row(None, None, None, 1, 10, 10)], ["utility_score"],
                                   RULES, UNITS)
    assert out["utility_score"] is None and out["utility_score_matches"] == 0
