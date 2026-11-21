"""Aim score 0–100 (next-phase §F): the weights, the anchors and the edge cases."""

from __future__ import annotations

import pytest

from impactagent.metrics.aim_score import COMPONENTS, aim_score


def metrics(**values) -> dict:
    """The metrics jsonb shape: every value is `[value, num, den]`."""
    return {key: [value, None, None] for key, value in values.items()}


def a_good_player() -> dict:
    return metrics(shots_fired=240, accuracy_enemy_spotted=0.42, first_bullet_accuracy=0.50,
                   accuracy_head=0.52, spray_accuracy=0.47, counter_strafe_pct=0.85,
                   ttd_ms=280, crosshair_placement_deg=2.0)


def test_a_strong_player_scores_high_and_a_weak_one_low():
    strong = aim_score(a_good_player())
    assert strong is not None and strong["score"] > 85
    weak = aim_score(metrics(shots_fired=240, accuracy_enemy_spotted=0.12,
                             first_bullet_accuracy=0.12, accuracy_head=0.12,
                             spray_accuracy=0.16, counter_strafe_pct=0.22,
                             ttd_ms=690, crosshair_placement_deg=11.0))
    assert weak is not None and weak["score"] < 15


def test_weights_are_normalised_over_the_present_components():
    full = aim_score(a_good_player())
    assert full is not None
    assert sum(part["weight"] for part in full["parts"]) == pytest.approx(1.0, abs=1e-6)
    partial = aim_score(metrics(shots_fired=240, accuracy_enemy_spotted=0.30, ttd_ms=400,
                                accuracy_head=0.30))
    assert partial is not None
    assert partial["components"] == 3
    assert sum(part["weight"] for part in partial["parts"]) == pytest.approx(1.0, abs=1e-6)


def test_too_few_shots_or_components_means_no_score():
    assert aim_score(metrics(shots_fired=5, accuracy_enemy_spotted=0.9)) is None
    assert aim_score(metrics(shots_fired=240, accuracy_head=0.9)) is None       # only one part
    assert aim_score({}) is None


def test_values_clamp_at_the_anchors_and_lower_is_better_flips():
    above = aim_score(metrics(shots_fired=240, accuracy_enemy_spotted=0.99,
                              first_bullet_accuracy=0.99, accuracy_head=0.99))
    assert above is not None and all(part["points"] == 100.0 for part in above["parts"])
    slow = aim_score(metrics(shots_fired=240, accuracy_enemy_spotted=0.30,
                             ttd_ms=5000, crosshair_placement_deg=90.0))
    slow_parts = {part["id"]: part["points"] for part in slow["parts"]}
    assert slow_parts["ttd_ms"] == 0.0 and slow_parts["crosshair_placement_deg"] == 0.0


def test_the_weights_are_a_documented_total():
    assert sum(weight for weight, *_ in COMPONENTS.values()) == pytest.approx(1.0)
    assert set(COMPONENTS) == {
        "accuracy_enemy_spotted", "first_bullet_accuracy", "accuracy_head", "spray_accuracy",
        "counter_strafe_pct", "ttd_ms", "crosshair_placement_deg"}
