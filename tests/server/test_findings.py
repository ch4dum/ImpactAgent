"""Deterministic findings / match brief (no LLM, no DB)."""

from __future__ import annotations

from iaserver.analysis.findings import all_findings, match_brief
from iaserver.coach.data import MatchData


def _player(steam: str, name: str, team: str, kills: int, deaths: int, **metrics) -> dict:
    return {
        "steam_id": steam,
        "name": name,
        "team": team,
        "rounds_played": 12,
        "kills": kills,
        "deaths": deaths,
        "assists": 2,
        "adr": 80.0,
        "kast_pct": 0.7,
        "hs_pct": 0.4,
        "impact": metrics.get("impact", 0.0),
        "metrics": {"all": {
            "hltv_rating": [metrics.get("rating", 1.0), None, None],
            "impact": [metrics.get("impact", 0.0), None, None],
            "adr": [80.0, 1, 1],
            "kast": [0.7, 1, 1],
            "hs_kill_pct": [0.4, 1, 1],
            "opening_success_pct": [metrics.get("opening", 0.4), 2, 5],
            "opening_attempt_pct": [0.3, 1, 1],
        }},
    }


def _data(site_labels: dict | None = None) -> MatchData:
    players = [
        _player("1", "Alpha", "a", 20, 10, rating=1.3, impact=5.0, opening=0.6),
        _player("2", "Bravo", "a", 10, 14, rating=0.8, impact=-2.0, opening=0.2),
        _player("3", "Charlie", "b", 14, 13, rating=1.0, impact=0.5, opening=0.4),
        _player("4", "Delta", "b", 8, 15, rating=0.7, impact=-1.0, opening=0.3),
    ]
    rounds = [{"round_no": i, "winner_side": "CT" if i < 8 else "T",
               "win_reason": "t_killed", "ct_team": "a", "plant_site": "180" if i == 6 else None,
               "ct_equip_value": 4000, "t_equip_value": 3000,
               "ct_buy_type": "full", "t_buy_type": "full"} for i in range(1, 13)]
    prs = []
    for i in range(1, 13):
        side = "CT" if i < 8 else "T"
        for label_steam, kills, deaths in (("1", 2, 1), ("2", 1, 2), ("3", 1, 1), ("4", 1, 1)):
            prs.append({"steam_id": label_steam, "round_no": i, "side": side, "kills": kills,
                        "deaths": deaths, "assists": 0, "damage": 100.0,
                        "survived": deaths == 0, "was_traded": False, "kast": True,
                        "equip_value": 4000, "rating": 0.1 if label_steam == "1" else -0.05})
    deaths = [
        {"label": "P1", "round_no": 6, "time_s": 34.0, "place": "Middle", "side": "CT",
         "nearest_teammate": "P2", "nearest_distance": 800.0, "teammates_alive": 3,
         "killer": "P3", "killer_traded_by_teammate": False, "killer_death_in": None,
         "delta_wp": -0.18},
        {"label": "P1", "round_no": 9, "time_s": 51.0, "place": "Connector", "side": "T",
         "nearest_teammate": "P2", "nearest_distance": 600.0, "teammates_alive": 2,
         "killer": "P4", "killer_traded_by_teammate": False, "killer_death_in": None,
         "delta_wp": -0.10},
        {"label": "P1", "round_no": 11, "time_s": 70.0, "place": "A site", "side": "T",
         "nearest_teammate": "P2", "nearest_distance": 200.0, "teammates_alive": 1,
         "killer": "P3", "killer_traded_by_teammate": True, "killer_death_in": 2.0,
         "delta_wp": -0.04},
    ]
    wp_rounds = [
        {"round_no": 6, "t_team": "b", "opening_wp": 0.8, "closing_wp": 0.1, "t_won": True},
        {"round_no": 9, "t_team": "a", "opening_wp": 0.3, "closing_wp": 0.9, "t_won": True},
    ]
    return MatchData.build(
        {"map": "de_mirage", "rounds_played": 12, "score_a": 8, "score_b": 4, "winner": "a"},
        players, rounds, prs, you_steam_id="2", deaths=deaths, wp_rounds=wp_rounds,
        site_labels={6: "A"} if site_labels is None else site_labels,    )


def test_three_findings_per_player_and_no_raw_site():
    data = _data()
    out = all_findings(data)
    assert set(out["players"]) == {"P1", "P2", "P3", "P4"}
    for player in out["players"].values():
        assert len(player["findings"]) == 3
        assert 1 <= len(player["suggestions"]) == 3
    p1 = out["players"]["P1"]
    assert p1["findings"][0]["id"] == "untraded"
    assert "untraded" in p1["findings"][0]["sentence"]
    assert p1["findings"][0]["value"].startswith("-2")
    assert any("round" in suggestion.lower() for suggestion in p1["suggestions"])
    # the raw demo id is replaced by A, never shown
    assert data.rounds[5]["plant_site"] == "A"
    assert all("180" not in finding["sentence"] for finding in p1["findings"])


def test_raw_site_is_dropped_when_it_cannot_be_resolved():
    """R152: no replay / no label mapping must not leak the demo's entity id to the coach."""
    data = _data({})
    assert data.rounds[5]["plant_site"] is None
    assert all(r["plant_site"] in (None, "A", "B") for r in data.rounds)


def test_you_is_the_signed_in_player():
    out = all_findings(_data())
    assert out["you"] == "P2"
    assert out["mvp"] == "P1"


def test_brief_orders_deaths_by_real_delta_wp():
    brief = match_brief(_data(), "P1")
    deltas = [death["delta_wp_pp"] for death in brief["worst_deaths"]]
    assert deltas == sorted(deltas)
    assert brief["worst_deaths"][0]["round_no"] == 6
    assert brief["worst_deaths"][0]["delta_wp_pp"] == -18.0
    # swings are from this player's team, not always the T side
    swings = {row["round_no"]: row for row in brief["swing_rounds"]}
    assert swings[6]["swing_pp"] == 70.0       # team a was CT: 20% -> 90%
    assert swings[9]["swing_pp"] == 60.0       # team a was T: 30% -> 90%
