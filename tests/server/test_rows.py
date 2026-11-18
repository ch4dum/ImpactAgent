"""Pure tests of `iaserver.pipeline.rows` (bundle -> Postgres row payloads, backend.md §2)."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from iaserver.pipeline import rows
from iaserver.pipeline.bundle import read_bundle


def rounds_frame(spec):
    return pd.DataFrame([{"round_no": i + 1, "winner_side": side, "ct_team": ct, "t_team": tt}
                         for i, (side, ct, tt) in enumerate(spec)])


def test_score_counts_wins_per_team_not_per_side():
    # round 1: a on CT wins; round 2: b on T wins; round 3: b on CT wins.
    r = rounds_frame([("CT", "a", "b"), ("T", "a", "b"), ("CT", "b", "a")])
    assert rows.score(r) == (1, 2, "b")


def test_score_draw_and_empty():
    assert rows.score(rounds_frame([("CT", "a", "b"), ("CT", "b", "a")])) == (1, 1, "draw")
    assert rows.score(rounds_frame([])) == (0, 0, "draw")


def test_fingerprint_is_stable_and_sorted():
    fp = rows.fingerprint("de_dust2", 20, 13, 7, ["2", "1", "3"])
    assert fp == "de_dust2|20|13-7|1,2,3"
    assert rows.fingerprint("de_dust2", 20, 13, 7, ["3", "1", "2"]) == fp


def test_clean_turns_nan_into_none():
    assert rows._clean(float("nan")) is None
    assert rows._clean(pd.NA) is None
    assert rows._clean(3) == 3


def test_bundle_payload_matches_the_bundle(bundle_dir):
    b = read_bundle(bundle_dir, layers=("events", "derived"))
    manifest, events, derived = b["manifest"], b["events"], b["derived"]
    payload = rows.bundle_payload(manifest, events, derived, versions=manifest["versions"])

    # JSON-safe as-is: jsonb rejects NaN, and this is what the worker sends to finish_job.
    json.dumps(payload, allow_nan=False)

    metrics = derived["metrics"].set_index("steam_id")
    assert len(payload["players"]) == len(metrics) == 10

    first = payload["players"][0]
    sid = first["steam_id"]
    expected = metrics.loc[sid]
    assert first["rounds_played"] == int(expected["rounds"])
    assert first["kills"] == int(expected["kills"])
    assert first["deaths"] == int(expected["deaths"])
    assert first["adr"] == pytest.approx(float(expected["adr"]))
    assert first["kast_pct"] == pytest.approx(float(expected["kast"]))
    assert first["hs_pct"] == pytest.approx(float(expected["hs_kill_pct"]))
    assert first["impact"] == pytest.approx(float(expected["impact"]))

    # Every registry metric is in the jsonb, with [value, num, den].
    registry_ids = {m["id"] for m in
                    __import__("impactagent.metrics.registry", fromlist=["load_registry"]).load_registry()}
    assert set(first["metrics"]["all"]) == registry_ids
    assert first["metrics"]["all"]["adr"][0] == pytest.approx(float(expected["adr"]))
    num, den = first["metrics"]["all"]["adr"][1], first["metrics"]["all"]["adr"][2]
    assert num is not None and den is not None
    assert num / den == pytest.approx(float(expected["adr"]))
    assert first["metrics"]["all"]["ttd_ms"][1] is None  # cross_match: recompute

    assert len(payload["rounds"]) == int(manifest["rounds_played"])
    assert len(payload["player_rounds"]) == len(derived["player_rounds"])
    assert all(r["rating"] is not None for r in payload["player_rounds"])
    assert [a["layer"] for a in payload["artifacts"]] == list(manifest["layers"])
    for art in payload["artifacts"]:
        assert art["bytes"] == sum(f["bytes"] for f in art["files"].values())

    assert payload["match"]["dem_sha256"] == manifest["dem_sha256"]
    assert payload["match"]["pipeline_version"] == manifest["pipeline_version"]
    assert payload["match"]["score_a"] + payload["match"]["score_b"] == manifest["rounds_played"]
    assert payload["versions"]["version"] == manifest["pipeline_version"]


def test_plant_site_comes_from_the_bomb_table(bundle_dir):
    b = read_bundle(bundle_dir, layers=("events",))
    events = b["events"]
    planted = set(events["bomb"].loc[events["bomb"]["type"] == "plant", "round_no"].astype(int))
    by_round = {r["round_no"]: r["plant_site"] for r in rows.round_rows(events)}
    for round_no, site in by_round.items():
        assert (site is not None) == (round_no in planted)
