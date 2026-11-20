"""`death_context`: per-death facts from the 8 Hz replay (coach.md §5)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from iaserver.coach import deaths as death_mod
from iaserver.coach.data import MatchData

ROOT = Path(__file__).resolve().parents[2]
BUNDLES = ROOT / "data" / "bundles"
GOLDEN = ROOT / "data" / "golden"
STEM = "1-8020514f-b9e8-41d1-8469-a4634cbdfeb3-1-1"

PLAYERS = [
    {"steam_id": "s1", "name": "one", "team": "a", "kills": 10},
    {"steam_id": "s2", "name": "two", "team": "a", "kills": 5},
    {"steam_id": "s3", "name": "three", "team": "b", "kills": 7},
    {"steam_id": "s4", "name": "four", "team": "b", "kills": 3},
]


def _frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["tick", "player", "x", "y", "z", "yaw", "pitch", "hp",
                                       "armor", "weapon", "alive", "flags"])


def _replay() -> dict:
    """P1 (s1) dies at tick 1030 with s2 (teammate) 500 units away."""
    frame = _frame([
        {"tick": 1024, "player": 0, "x": 0, "y": 0, "z": 0, "yaw": 0, "pitch": 0, "hp": 0,
         "armor": 0, "weapon": 1, "alive": 0, "flags": 0},
        {"tick": 1024, "player": 1, "x": 300, "y": 400, "z": 0, "yaw": 0, "pitch": 0, "hp": 100,
         "armor": 100, "weapon": 1, "alive": 1, "flags": 0},
        {"tick": 1024, "player": 2, "x": 900, "y": 0, "z": 0, "yaw": 0, "pitch": 0, "hp": 100,
         "armor": 100, "weapon": 1, "alive": 1, "flags": 0},
        {"tick": 1024, "player": 3, "x": 900, "y": 900, "z": 0, "yaw": 0, "pitch": 0, "hp": 100,
         "armor": 100, "weapon": 1, "alive": 1, "flags": 0},
    ])
    return {"meta": {"scale_xyz": 1.0, "tickrate": 64,
                     "players": [{"index": 0, "steam_id": "s1"}, {"index": 1, "steam_id": "s2"},
                                 {"index": 2, "steam_id": "s3"}, {"index": 3, "steam_id": "s4"}]},
            "rounds": {1: frame}}


def _kills(*, killer_death_tick: int | None = 1286) -> pd.DataFrame:
    rows = [{"round_no": 1, "tick": 1030, "attacker_id": "s3", "victim_id": "s1",
             "assister_id": None, "weapon": "ak47", "attacker_side": "T", "victim_side": "CT",
             "attacker_place": "A", "victim_place": "Mid", "post_match": False}]
    if killer_death_tick is not None:          # s2 trades the killer 4 s later
        rows.append({"round_no": 1, "tick": killer_death_tick, "attacker_id": "s2",
                     "victim_id": "s3", "assister_id": None, "weapon": "m4a1",
                     "attacker_side": "CT", "victim_side": "T", "attacker_place": "Mid",
                     "victim_place": "A", "post_match": False})
    return pd.DataFrame(rows)


def _rating_events() -> pd.DataFrame:
    return pd.DataFrame([{"round_no": 1, "tick": 1030, "steam_id": "s1", "part": "death",
                          "category": "mid_round_kd", "delta": -0.3}])


def _ticks() -> pd.DataFrame:
    return pd.DataFrame({"round_no": [1], "freeze_end_tick": [1000]})


def _build(kills=None, rating=None, replay=None, players=None):
    return death_mod.build_deaths(_replay() if replay is None else replay,
                                  _kills() if kills is None else kills,
                                  _rating_events() if rating is None else rating,
                                  players or PLAYERS, _ticks(), 64)


def _p1(deaths):
    """The trade kill of P3 also produces a death row; these tests look at P1's death."""
    found = [d for d in deaths if d["label"] == "P1"]
    assert len(found) == 1
    return found[0]


def test_one_death_with_position_zone_and_trade():
    death = _p1(_build())
    assert death["label"] == "P1" and death["round_no"] == 1
    assert death["time_s"] == 0.5                       # (1030 - 1000) / 64
    assert death["place"] == "Mid" and death["coords"] == "x=0 y=0 z=0"
    assert death["nearest_teammate"] == "P2" and death["nearest_distance"] == 500.0
    assert death["teammates_alive"] == 1
    assert death["killer"] == "P3" and death["killer_death_in"] == 4.0
    assert death["killer_traded_by_teammate"] is True
    assert death["delta_wp"] == -0.3
    assert death_mod.traded(death, 5.0) is True
    assert death_mod.traded(death, 3.0) is False        # the killer died after the 3 s window


def test_no_trade_when_the_killer_survives():
    death = _p1(_build(kills=_kills(killer_death_tick=None)))
    assert death["killer_death_in"] is None and death["killer_killed_by"] is None
    assert death["killer_traded_by_teammate"] is False      # decided: nobody traded it
    assert death_mod.traded_state(death, 5.0) is False


def test_a_killer_that_dies_to_the_world_is_not_a_trade():
    kills = _kills()
    kills.loc[kills["victim_id"] == "s3", "attacker_id"] = None
    death = _p1(_build(kills=kills))
    assert death["killer_death_in"] == 4.0
    assert death["killer_traded_by_teammate"] is False
    assert death_mod.traded_state(death, 5.0) is False


def test_missing_rating_events_and_replay_are_none_not_guessed():
    death = _p1(_build(rating=pd.DataFrame(columns=["part", "steam_id", "tick", "delta"])))
    assert death["delta_wp"] is None
    assert _build(replay={}) is None
    assert _build(kills=pd.DataFrame()) is None


def test_deaths_of_players_outside_the_match_are_dropped():
    events = pd.concat([_kills(), pd.DataFrame([{
        "round_no": 1, "tick": 1100, "attacker_id": "s3", "victim_id": "999",
        "assister_id": None, "weapon": "ak47", "attacker_side": "T", "victim_side": "CT",
        "attacker_place": "A", "victim_place": "Mid", "post_match": False}])],
        ignore_index=True)
    labels = {d["label"] for d in _build(kills=events)}
    assert labels == {"P1", "P3"}            # the unknown victim is skipped; the kill of P3 stays


def test_summary_counts_zones_and_worst_deaths():
    rows = [
        {"label": "P1", "round_no": 1, "time_s": 10.0, "side": "CT", "place": "Mid",
         "coords": None, "nearest_teammate": "P2", "nearest_distance": 100.0,
         "teammates_alive": 3, "killer": "P3", "killer_death_in": 2.0,
         "killer_traded_by_teammate": True, "delta_wp": -0.1},
        {"label": "P1", "round_no": 2, "time_s": 20.0, "side": "CT", "place": "Mid",
         "coords": None, "nearest_teammate": "P2", "nearest_distance": 600.0,
         "teammates_alive": 1, "killer": None, "killer_death_in": None,
         "killer_traded_by_teammate": None, "delta_wp": -0.4},   # unlinkable killer (R142)
        {"label": "P1", "round_no": 3, "time_s": 30.0, "side": "T", "place": "B site",
         "coords": None, "nearest_teammate": None, "nearest_distance": None,
         "teammates_alive": 0, "killer": "P3", "killer_death_in": 9.0,
         "killer_traded_by_teammate": True, "delta_wp": None},
    ]
    out = death_mod.summarise(rows, player="P1", window_s=5.0)
    assert out["deaths"] == 3 and out["untraded"] == 1 and out["unknown"] == 1
    assert out["untraded_pct"] == 50.0                   # 1 of the 2 decidable deaths
    assert out["untraded_zones"][0] == {"zone": "B site", "untraded": 1}
    assert [d["round_no"] for d in out["worst_deaths"]] == [2, 1]   # biggest ΔWP loss first
    assert out["sides"]["CT"] == {"deaths": 2, "untraded": 0, "unknown": 1}
    assert out["sides"]["T"] == {"deaths": 1, "untraded": 1, "unknown": 0}
    assert [d["traded"] for d in out["worst_deaths"]] == [None, True]


def test_unknown_ids_are_null_not_counted_as_untraded():
    """A redaction rewrites ids to pseudonyms: nothing may be guessed (review R140/R142)."""
    replay = _replay()
    replay["meta"]["players"][1]["steam_id"] = "pseudo-teammate"
    death = _p1(_build(replay=replay, kills=_kills(killer_death_tick=None)))
    assert death["teammates_alive"] is None and death["nearest_teammate"] is None
    assert death["nearest_distance"] is None
    # the killer is known and survived -> decided (not traded); only the teammate is unknown
    summary = death_mod.summarise([death], player="P1", window_s=5.0)
    assert summary["deaths"] == 1 and summary["untraded"] == 1
    assert summary["unknown"] == 0 and summary["untraded_pct"] == 100.0
    assert summary["worst_deaths"][0]["traded"] is False


def test_an_unlinkable_killer_is_unknown():
    kills = _kills(killer_death_tick=None)
    kills.loc[kills["victim_id"] == "s1", "attacker_id"] = "pseudo-killer"
    death = _p1(_build(kills=kills))
    assert death["killer"] is None and death["killer_traded_by_teammate"] is None
    assert death_mod.traded_state(death, 5.0) is None
    summary = death_mod.summarise([death], player="P1", window_s=5.0)
    assert summary["untraded"] == 0 and summary["unknown"] == 1


def test_unknown_trader_means_traded_is_unknown():
    kills = _kills()
    kills.loc[kills["victim_id"] == "s3", "attacker_id"] = "pseudo-trader"
    death = _p1(_build(kills=kills))
    assert death["killer_death_in"] == 4.0        # the killer did die, 4 s later
    assert death["killer_traded_by_teammate"] is None
    assert death_mod.traded_state(death, 5.0) is None
    # but if the killer died after the window, the death is decided as untraded
    assert death_mod.traded_state(death, 2.0) is False


needs_bundles = pytest.mark.skipif(not BUNDLES.is_dir() or not GOLDEN.is_dir(),
                                   reason="needs data/bundles and data/golden (gitignored)")


@needs_bundles
def test_death_context_on_a_golden_match():
    data = MatchData.from_bundle(BUNDLES / STEM, you_label="P1")
    assert data.deaths, "the golden bundle has a replay, so deaths must be computed"
    p1 = data.player("P1")
    expected = len([k for k in data.kills if k["victim"] == p1["label"]])
    assert len([d for d in data.deaths if d["label"] == p1["label"]]) == expected
    rounds = {r["round_no"] for r in data.rounds}
    for death in data.deaths:
        assert death["round_no"] in rounds
        assert death["time_s"] is None or death["time_s"] >= 0
        assert death["nearest_distance"] is None or death["nearest_distance"] >= 0
    untraded = death_mod.summarise(data.deaths, player=p1["label"], window_s=5.0)["untraded"]
    untraded_4s = death_mod.summarise(data.deaths, player=p1["label"], window_s=4.0)["untraded"]
    assert untraded <= untraded_4s                      # a wider window can only trade more
    assert any(d["delta_wp"] is not None for d in data.deaths)
