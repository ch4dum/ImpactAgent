"""The four composite ratings (docs/design/ratings.md): anchors, weighting, and the 0-vs-dash rule."""

from __future__ import annotations

import math

import pandas as pd
import pytest

from impactagent.metrics.ratings import (
    MIN_COMPONENTS,
    MIN_ROUNDS,
    backfill,
    clutch_rating,
    opening_rating,
    points,
    positioning_score,
    rating_scores,
    utility_score,
)


def utility_row(**overrides) -> dict:
    row = {
        "rounds": 20,
        "enemies_flashed_per_flash": 0.90,
        "flash_assist_pct": 0.40,
        "he_damage_per_he": 30.0,
        "flash_blind_duration_avg": 4.0,
        "unused_utility_on_death_avg": 0.0,
    }
    return {**row, **overrides}


def positioning_row(**overrides) -> dict:
    row = {
        "rounds": 20,
        "opening_success_pct": 0.75,
        "trade_kills_succeed": 7,
        "trade_kill_opportunities": 10,
        "traded_deaths_succeed": 7,
        "traded_death_opportunities": 10,
        "kast": 0.85,
        "rounds_survived_pct": 0.60,
    }
    return {**row, **overrides}


class TestPoints:
    def test_linear_and_clamped(self):
        assert points(0.5, 0.0, 1.0) == 50.0
        assert points(-1.0, 0.0, 1.0) == 0.0
        assert points(2.0, 0.0, 1.0) == 100.0

    def test_anchors_may_descend(self):
        # unused utility: $500 is 0 points, $0 is 100
        assert points(500, 500.0, 0.0) == 0.0
        assert points(0, 500.0, 0.0) == 100.0
        assert points(250, 500.0, 0.0) == 50.0

    def test_missing_and_degenerate(self):
        assert points(None, 0.0, 1.0) is None
        assert points(float("nan"), 0.0, 1.0) is None
        assert points(5.0, 1.0, 1.0) is None


class TestUtilityScore:
    def test_best_possible_is_100(self):
        assert utility_score(utility_row()) == 100.0

    def test_worst_possible_is_0(self):
        assert utility_score(utility_row(
            enemies_flashed_per_flash=0.0, flash_assist_pct=0.0, he_damage_per_he=0.0,
            flash_blind_duration_avg=0.0, unused_utility_on_death_avg=500.0)) == 0.0

    def test_no_utility_thrown_is_0_not_a_dash(self):
        # the columns exist and are NaN (0 flashes / 0 HE thrown): a real fact, not missing data
        row = utility_row(enemies_flashed_per_flash=float("nan"), flash_assist_pct=float("nan"),
                          he_damage_per_he=float("nan"), flash_blind_duration_avg=float("nan"),
                          unused_utility_on_death_avg=0.0)
        assert utility_score(row) == pytest.approx(10.0)

    def test_missing_columns_need_three_components(self):
        row = {"rounds": 20, "enemies_flashed_per_flash": 0.9, "flash_assist_pct": 0.4,
               "unused_utility_on_death_avg": 100}
        assert MIN_COMPONENTS == 3
        # 100 × 0.30 + 100 × 0.25 + 80 × 0.10 over 0.65 of weight ($100 is 80 points)
        assert utility_score(row) == pytest.approx(96.9)

    def test_too_few_rounds_is_none(self):
        assert utility_score(utility_row(rounds=MIN_ROUNDS - 1)) is None

    def test_no_death_does_not_punish_unused_utility(self):
        # review R191: NaN on unused-on-death means "never died", not "$500 wasted"
        row = utility_row(unused_utility_on_death_avg=float("nan"))
        assert utility_score(row) == 100.0

    def test_weights_renormalise(self):
        # the two NaN columns still count (missing_zero) at 0 points: 0.30 + 0.25 + 0.10 stay
        row = utility_row(he_damage_per_he=float("nan"), flash_blind_duration_avg=float("nan"))
        assert utility_score(row) == pytest.approx(65.0)
        # a column the bundle does not have at all is skipped instead, so its weight drops out
        row.pop("he_damage_per_he")
        assert utility_score(row) == pytest.approx(81.2)


class TestPositioningScore:
    def test_best_possible_is_100(self):
        assert positioning_score(positioning_row()) == 100.0

    def test_missing_trade_columns_are_missing_not_zero(self):
        # review R188: without the source counts the trade ratios are not components at all
        assert positioning_score({"rounds": 20, "kast": 0.85}) is None
        assert positioning_score({"rounds": 20, "kast": 0.85, "rounds_survived_pct": 0.5}) is None

    def test_no_trade_opportunities_scores_0_on_those_components(self):
        row = positioning_row(trade_kill_opportunities=0, traded_death_opportunities=0)
        # opening / KAST / survival stay at 100 (0.30 + 0.15 + 0.15), the trade parts score 0
        assert positioning_score(row) == pytest.approx(60.0)

    def test_anchors(self):
        row = positioning_row(opening_success_pct=0.25, trade_kill_opportunities=1,
                              trade_kills_succeed=0, traded_death_opportunities=1,
                              traded_deaths_succeed=0, kast=0.55, rounds_survived_pct=0.20)
        assert positioning_score(row) == 0.0


class TestClutchRating:
    def test_points_per_round(self):
        clutches = pd.DataFrame([
            {"steam_id": "1", "outcome": "won", "vs_n": 2},     # +2
            {"steam_id": "1", "outcome": "lost", "vs_n": 1},    # -1
            {"steam_id": "2", "outcome": "saved", "vs_n": 1},   # -0.5
        ])
        out = clutch_rating(clutches, {"1": 10, "2": 10, "3": 10})
        assert out["1"] == pytest.approx(0.1)
        assert out["2"] == pytest.approx(-0.05)
        assert out["3"] == 0.0     # no clutch: no contribution, never a dash

    def test_empty_table(self):
        out = clutch_rating(pd.DataFrame(columns=["steam_id", "outcome", "vs_n"]), {"1": 12})
        assert out["1"] == 0.0


class TestOpeningRating:
    def test_wins_and_trades(self):
        # 4 opening attempts, 3 won, 1 lost and traded: (3 - 0 - 0.5) / 10
        row = {"rounds": 10, "opening_attempts": 4, "opening_wins": 3, "opening_deaths_traded": 1}
        assert opening_rating(row) == pytest.approx(0.25)

    def test_untraded_loss_costs_a_full_point(self):
        row = {"rounds": 10, "opening_attempts": 2, "opening_wins": 1, "opening_deaths_traded": 0}
        assert opening_rating(row) == 0.0

    def test_no_duels_is_zero_not_none(self):
        row = {"rounds": 10, "opening_attempts": 0, "opening_wins": 0, "opening_deaths_traded": 0}
        assert opening_rating(row) == 0.0

    def test_a_missing_column_is_missing_data(self):
        # review R189: no attempts/wins column is not "lost every duel"
        assert opening_rating({"rounds": 20}) is None
        assert opening_rating({"rounds": 20, "opening_attempts": 4}) is None
        assert opening_rating({"rounds": 20, "opening_attempts": 4, "opening_wins": 2}) is None
        # percentages with their own denominators are enough
        assert opening_rating({"rounds": 20, "opening_attempts": 4, "opening_wins": 2,
                               "opening_traded_pct": 0.5}) == pytest.approx(0.03)

    def test_needs_rounds(self):
        assert opening_rating({"rounds": 0, "opening_attempts": 1, "opening_wins": 1}) is None


def test_rating_scores_frame():
    metrics = pd.DataFrame(
        {column: [value] for column, value in utility_row().items()}, index=["1"])
    metrics["kast"] = [0.85]
    metrics["rounds_survived_pct"] = [0.60]
    metrics["opening_success_pct"] = [0.75]
    metrics["trade_kills_succeed"] = [7]
    metrics["trade_kill_opportunities"] = [10]
    metrics["traded_deaths_succeed"] = [7]
    metrics["traded_death_opportunities"] = [10]
    metrics["opening_attempts"] = [4]
    metrics["opening_wins"] = [3]
    metrics["opening_deaths_traded"] = [1]
    out = rating_scores(metrics, pd.DataFrame(columns=["steam_id", "outcome", "vs_n"]))
    assert list(out.columns) == ["utility_score", "positioning_score", "clutch_rating",
                                 "opening_rating"]
    assert out.loc["1", "utility_score"] == 100.0
    assert out.loc["1", "positioning_score"] == 100.0
    assert out.loc["1", "clutch_rating"] == 0.0
    assert out.loc["1", "opening_rating"] == pytest.approx(0.12)   # (3 - 0.5) / 20 rounds
    for column in out.columns:
        assert not math.isnan(out.loc["1", column])

def test_backfill_fills_only_what_the_jsonb_can_answer():
    """Old match rows: utility / positioning / opening come from their own inputs; clutch does not
    (it needs the per-clutch vs_n, so it is left absent rather than guessed)."""
    jsonb = {
        "rounds": [20, 20, 20],
        "enemies_flashed_per_flash": [0.9, 1, 1],
        "flash_assist_pct": [0.4, 1, 1],
        "he_damage_per_he": [30, 1, 1],
        "flash_blind_duration_avg": [4.0, 1, 1],
        "unused_utility_on_death_avg": [0, 1, 1],
        "opening_success_pct": [0.75, 1, 1],
        "trade_kills_succeed": [7, 1, 1],
        "trade_kill_opportunities": [10, 1, 1],
        "traded_deaths_succeed": [7, 1, 1],
        "traded_death_opportunities": [10, 1, 1],
        "kast": [0.85, 1, 1],
        "rounds_survived_pct": [0.60, 1, 1],
        "opening_attempts": [4, 1, 1],
        "opening_wins": [3, 1, 1],
        "opening_deaths_traded": [1, 1, 1],
    }
    filled = backfill(jsonb)
    assert filled["utility_score"] == 100.0
    assert filled["positioning_score"] == 100.0
    assert filled["opening_rating"] == pytest.approx(0.12)
    assert "clutch_rating" not in filled
    # an already stored value is never recomputed
    assert "utility_score" not in backfill({**jsonb, "utility_score": [12, None, None]})


def test_backfill_uses_the_metric_denominator_for_opening_counts():
    """R190: opening_attempt_pct divides by the match's rounds, the rating by the player's."""
    jsonb = {
        "opening_attempt_pct": [2 / 24, 2, 24],
        "opening_success_pct": [1.0, 2, 2],
        "opening_traded_pct": [0.0, 0, 1],
    }
    filled = backfill(jsonb, rounds=6)
    assert filled["opening_rating"] == pytest.approx(round(2 / 6, 2))
    pipeline = {"rounds": 6, "opening_attempts": 2, "opening_wins": 2, "opening_deaths_traded": 0}
    assert filled["opening_rating"] == opening_rating(pipeline)
    # the same stored match read with the match's round count would be wrong, which is why the
    # denominator travels with the metric
    assert backfill(jsonb, rounds=24)["opening_rating"] != filled["opening_rating"]


def test_backfill_no_duel_and_no_opening_death_are_not_null():
    """R220: the stored triple of a division by zero is [null, 0, 0] - counts come from num."""
    no_duel = {"opening_attempt_pct": [0.0, 0, 24], "opening_success_pct": [None, 0, 0],
               "opening_traded_pct": [None, 0, 0]}
    assert backfill(no_duel, rounds=24)["opening_rating"] == 0.0
    all_won = {"opening_attempt_pct": [2 / 24, 2, 24], "opening_success_pct": [1.0, 2, 2],
               "opening_traded_pct": [None, 0, 0]}
    assert backfill(all_won, rounds=24)["opening_rating"] == pytest.approx(round(2 / 24, 2))
    # a column that is really missing is still missing data
    assert backfill({"opening_attempt_pct": [0.1, 2, 20]}, rounds=20)["opening_rating"] is None


def test_backfill_equals_the_pipeline_for_every_player():
    """R220 / R190: the jsonb the pipeline stores, read back, gives the pipeline's own rating."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "data" / "bundles"
    bundles = sorted(p for p in root.glob("*") if (p / "manifest.json").is_file()) if root.is_dir() else []
    if not bundles:
        pytest.skip("no local bundle")
    from iaserver.pipeline import rows
    from iaserver.pipeline.bundle import read_bundle

    checked = 0
    for bundle in bundles[:3]:
        data = read_bundle(bundle, layers=("events", "derived"))
        payload = rows.bundle_payload(data["manifest"], data["events"], data["derived"],
                                      versions=data["manifest"]["versions"])
        for player in payload["players"]:
            stored = dict(player["metrics"]["all"])
            want = stored.pop("opening_rating")[0]
            assert backfill(stored, player["rounds_played"])["opening_rating"] == want, player["name"]
            checked += 1
    assert checked >= 20
