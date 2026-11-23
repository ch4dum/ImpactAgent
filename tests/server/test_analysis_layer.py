"""The precomputed analysis layer (pipeline/analysis.py, ก้อน 0): complete and privacy-safe."""

from __future__ import annotations

import json

from iaserver.pipeline.analysis import (
    TABLES,
    build_analysis,
    findings_payload,
    head_to_head_pairs,
    team_payload,
    write_analysis,
    zone_payload,
)
from iaserver.pipeline.bundle import read_bundle
from iaserver.pipeline.replay import read_replay


def _analysis(bundle_dir) -> tuple[dict, dict]:
    b = read_bundle(bundle_dir, layers=("events", "derived"))
    replay = read_replay(bundle_dir)
    return build_analysis(b["manifest"], b["events"], b["derived"], replay), b["events"]


def test_analysis_has_every_table(bundle_dir):
    tables, events = _analysis(bundle_dir)
    assert set(tables) == set(TABLES)
    labels = {f"P{n}" for n in range(1, len(events["players"]) + 1)}
    findings = findings_payload(tables)
    assert findings is not None
    assert set(findings["players"]) == labels
    assert findings["mvp"] in labels
    for label, entry in findings["players"].items():
        assert entry["label"] == label
        assert len(entry["findings"]) <= 3
        assert entry["suggestions"] and len(entry["suggestions"]) <= 3
    # zone overlay: one row per round, with the callouts and their buckets
    zones = json.loads(tables["zones"].iloc[0]["payload"])
    assert {"bucket_s", "zones", "buckets"} <= set(zones)
    # the team analysis of both sides, without player names (labels only)
    for team in ("a", "b"):
        block = team_payload(tables, team)
        assert block is not None
        assert block["team"] == team
        assert "items" in block and "patterns" in block
        for hold in block["patterns"]["ours"]["ct_holds"] + block["patterns"]["theirs"]["ct_holds"]:
            assert hold["name"] is None
            assert hold["label"].startswith("P")


def test_analysis_contains_no_steam_id_and_no_player_name(bundle_dir):
    tables, events = _analysis(bundle_dir)
    blob = "\n".join(
        str(value)
        for table in ("findings", "teams", "zones")
        for value in tables[table]["payload"]
    )
    for steam_id in events["players"]["steam_id"]:
        assert str(steam_id) not in blob
    for name in events["players"]["name"]:
        assert str(name) not in blob
    # the h2h table is labels too
    assert set(tables["h2h"].columns) == {"attacker", "victim", "kills", "damage"}
    assert str(events["players"]["steam_id"].iloc[0]) not in tables["h2h"].to_json()


def test_head_to_head_pairs_are_cross_team(bundle_dir):
    tables, events = _analysis(bundle_dir)
    pairs = head_to_head_pairs(tables)
    assert pairs
    team_of = {f"P{n}": team for n, team in zip(
        range(1, len(events["players"]) + 1), _labels(events["players"]))}
    assert all(team_of[pair["attacker"]] != team_of[pair["victim"]] for pair in pairs)


def _labels(players) -> list[str]:
    """The label order the pipeline uses: team a then team b, kills desc, steam id as tiebreak."""
    order = sorted(range(len(players)),
                   key=lambda i: (str(players.iloc[i].get("team") or "z"),
                                  -(players.iloc[i].get("kills") or 0),
                                  str(players.iloc[i].get("steam_id") or "")))
    return [str(players.iloc[i].get("team")) for i in order]


def test_zone_payload_is_per_round(bundle_dir):
    tables, events = _analysis(bundle_dir)
    rounds = sorted(int(r) for r in events["rounds"]["round_no"])
    assert zone_payload(tables, rounds[0]) is not None
    assert zone_payload(tables, 10_000) is None


def test_analysis_prefix_carries_the_pipeline_version(tmp_path, bundle_dir):
    """R202: the layer is versioned with derived, so a rollback cannot serve newer numbers."""
    tables, _ = _analysis(bundle_dir)
    layer = write_analysis(tmp_path, tables, "p9-test")
    assert layer["prefix"] == "analysis/a1-p9-test"
    assert layer["version"] == "a1-p9-test"
    assert (tmp_path / "analysis" / "a1-p9-test" / "findings.parquet").is_file()


def test_stored_team_analysis_sees_resolved_sites(bundle_dir):
    """R196: build_team_analysis gets the rounds with A/B sites (never the raw entity id), the
    same rounds the coach's MatchData uses."""
    from iaserver.pipeline.analysis import _match_data
    from iaserver.pipeline.bundle import read_bundle
    from iaserver.pipeline.replay import read_replay

    data = read_bundle(bundle_dir, layers=("events", "derived"))
    try:
        replay = read_replay(bundle_dir)
    except Exception:  # noqa: BLE001 - an old bundle without a replay layer
        replay = None
    match_data, _players, rounds = _match_data(data["manifest"], data["events"], data["derived"],
                                               replay)
    planted = [r for r in rounds if r.get("plant_tick") is not None]
    assert planted, "the test bundle has plants"
    assert all(str(r.get("plant_site")) in {"A", "B"} for r in planted
               if r.get("plant_site") is not None)
    by_round = {int(r["round_no"]): r.get("plant_site") for r in match_data.rounds}
    assert all(by_round.get(int(r["round_no"])) == r.get("plant_site") for r in planted)
