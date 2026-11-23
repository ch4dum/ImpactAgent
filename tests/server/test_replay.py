"""The 2D replay payload (`server/iaserver/analysis/replay_view.py`, `GET /matches/{id}/replay/{n}`).

The pure builder is tested on hand-made frames so the column alignment, the kill window and the
utility pairing are checked without a bundle; the endpoint is tested through the local bundle
fixture (`StubReader`), like the other Parquet endpoints.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from iaserver.analysis.replay_view import build_round

LABELS = {"111": "P1", "222": "P2"}
PLAYERS = [{"label": "P1", "name": "Alpha", "team": "a", "redacted": False},
           {"label": "P2", "name": "Beta", "team": "b", "redacted": False}]
META = {"hz": 8, "step_ticks": 8, "scale_xyz": 0.5, "yaw_scale": 0.01,
        "players": [{"index": 0, "steam_id": "111", "name": "Alpha"},
                    {"index": 1, "steam_id": "222", "name": "Beta"}],
        "weapons": [{"id": 0, "name": None}, {"id": 3, "name": "ak47"}]}
ROUND = {"round_no": 2, "start_tick": 1000, "freeze_end_tick": 1200, "end_tick": 3000,
         "plant_tick": None, "defuse_tick": None, "plant_site": "A", "ct_team": "a",
         "t_team": "b", "winner_team": "a", "winner_side": "CT"}


def frame() -> pd.DataFrame:
    """Two ticks, 3 samples: P1 alive, P2 dies at tick 1008 (its position stops being sampled)."""
    rows = []
    for tick in (1000, 1008, 1016):
        rows.append({"tick": tick, "player": 0, "x": 100, "y": 200, "yaw": 9000,
                     "hp": 100, "armor": 100, "weapon": 3, "alive": 1, "flags": 0})
    rows.append({"tick": 1000, "player": 1, "x": 300, "y": 400, "yaw": -9000, "hp": 100,
                 "armor": 50, "weapon": 3, "alive": 1, "flags": 8})
    return pd.DataFrame(rows)


def build(**overrides) -> dict:
    kwargs = dict(round_meta=ROUND, replay_meta=META, replay_round=frame(), players=PLAYERS,
                  label_of=LABELS, tickrate=64.0, map_name="de_test")
    kwargs.update(overrides)
    return build_round(**kwargs)


def test_frames_are_columnar_and_a_dead_player_keeps_its_last_position():
    payload = build()
    frames = payload["frames"]
    assert frames["ticks"] == [1000, 1008, 1016]
    assert [p["label"] for p in frames["players"]] == ["P1", "P2"]
    p1, p2 = frames["players"]
    assert p1["alive"] == [1, 1, 1]
    assert p1["x"] == [50.0, 50.0, 50.0]          # 100 * 0.5, the tick % 5 never changes
    assert p2["alive"] == [1, 0, 0]
    # the dead player is not teleported to (0, 0): the last sampled position stays
    assert p2["x"] == [150.0, 150.0, 150.0]
    assert p2["yaw"][0] == -90                     # 0.01 degree steps
    assert p2["yaw"][1:] == [None, None]           # no sample: the client keeps the last angle
    assert p2["flags"][0] == 8                     # blind bit
    assert p1["team"] == "a" and p2["team"] == "b"


def test_r3_frames_carry_money_utility_and_the_spotted_mask():
    """replay-standard §5: money, utility, helmet / kit / airborne / spotted and the spot mask."""
    df = frame()
    df["z"] = 129.0
    df["pitch"] = 0
    df["money"] = [3400, 3400, 3400, 250, 250, 250][:len(df)]
    df["flash"] = 1
    df["smoke"] = 0
    df["he"] = 2
    df["molly"] = 0
    df["spotted_by"] = [4, 4, 4, 0, 0, 0][:len(df)]
    df["flags"] = [8 | 32 | 64 | 128 | 256] * len(df)      # blind, helmet, kit, airborne, spotted
    payload = build(replay_round=df)
    players = payload["frames"]["players"]
    p1 = players[0]
    assert p1["z"] == [64.5, 64.5, 64.5]                    # 129 * 0.5
    assert p1["money"] == [3400, 3400, 3400]
    assert p1["flash"] == [1, 1, 1] and p1["he"] == [2, 2, 2] and p1["smoke"] == [0, 0, 0]
    assert p1["spotted_by"][0] == 4
    flags = p1["flags"][0]
    for bit in (8, 32, 64, 128, 256):
        assert flags & bit
    assert flags & 1 == 0                                   # not ducking


def test_an_r2_frame_simply_has_no_new_columns():
    payload = build()                                       # the hand-made frame is r2-shaped
    p1 = payload["frames"]["players"][0]
    assert p1["money"] == [None, None, None]
    assert p1["spotted_by"] == [None, None, None]


def test_kills_use_labels_and_stay_inside_the_sampled_window():
    kills = pd.DataFrame([
        {"round_no": 2, "tick": 1008, "attacker_id": "111", "victim_id": "222",
         "assister_id": None, "weapon": "ak47", "headshot": True, "post_match": False,
         "is_team_kill": False, "victim_x": 301.0, "victim_y": 402.0},
        {"round_no": 2, "tick": 900, "attacker_id": "111", "victim_id": "222",
         "assister_id": None, "weapon": "ak47", "headshot": False, "post_match": False,
         "is_team_kill": False, "victim_x": 1.0, "victim_y": 2.0},          # before the window
        {"round_no": 3, "tick": 1008, "attacker_id": "111", "victim_id": "222",
         "assister_id": None, "weapon": "ak47", "headshot": False, "post_match": False,
         "is_team_kill": False},
    ])
    payload = build(kills=kills)
    assert len(payload["kills"]) == 1
    kill = payload["kills"][0]
    assert kill["attacker"] == "P1" and kill["victim"] == "P2"
    assert kill["headshot"] is True
    assert kill["x"] == 301.0 and kill["y"] == 402.0
    assert kill["time_s"] == round((1008 - 1200) / 64, 1)


def test_utility_layer_uses_real_paths_lifetimes_and_fire_points():
    """replay-standard §7.3: path + real start/end, smoke disc, molly footprint, burst, fallback."""
    detonations = pd.DataFrame([
        {"round_no": 2, "tick": 1300, "type": "smoke", "thrower_id": "111", "x": 10.0, "y": 20.0},
        {"round_no": 2, "tick": 1500, "type": "molotov", "thrower_id": "222", "x": 50.0, "y": 60.0},
        {"round_no": 9, "tick": 1600, "type": "he", "thrower_id": "222", "x": 0.0, "y": 0.0},
    ])
    grenades = pd.DataFrame([
        {"round_no": 2, "throw_tick": 1250, "thrower_id": "111", "weapon": "smokegrenade",
         "type": "smoke"},
        {"round_no": 2, "throw_tick": 1460, "thrower_id": "222", "weapon": "incgrenade",
         "type": "molotov"},
    ])
    paths = pd.DataFrame([
        {"round_no": 2, "tick": 1250, "entity_id": 7, "type": "smoke", "thrower_id": "111",
         "x": 100.0, "y": 200.0, "z": 0.0},
        {"round_no": 2, "tick": 1266, "entity_id": 7, "type": "smoke", "thrower_id": "111",
         "x": 105.0, "y": 210.0, "z": 20.0},
        {"round_no": 2, "tick": 1300, "entity_id": 7, "type": "smoke", "thrower_id": "111",
         "x": 10.0, "y": 20.0, "z": 0.0},
        {"round_no": 2, "tick": 1460, "entity_id": 8, "type": "molotov", "thrower_id": "222",
         "x": 300.0, "y": 400.0, "z": 0.0},
        {"round_no": 2, "tick": 1500, "entity_id": 8, "type": "molotov", "thrower_id": "222",
         "x": 50.0, "y": 60.0, "z": 0.0},
    ])
    smokes = pd.DataFrame([
        {"round_no": 2, "entity_id": 7, "detonate_tick": 1300, "expire_tick": 1500,
         "x": 10.0, "y": 20.0},
    ])
    damages = pd.DataFrame([
        {"round_no": 2, "tick": 1520, "weapon": "molotov", "victim_x": 51.0, "victim_y": 61.0},
        {"round_no": 2, "tick": 1560, "weapon": "molotov", "victim_x": 53.0, "victim_y": 63.0},
    ])
    blinds = pd.DataFrame([{"round_no": 2, "tick": 1405, "victim_id": "222", "thrower_id": "111",
                            "duration": 1.5}])
    payload = build(detonations=detonations, grenades=grenades, smokes=smokes, damages=damages,
                    grenade_paths=paths, blinds=blinds)
    utility = {item["kind"]: item for item in payload["utility"]}
    smoke = utility["smoke"]
    assert smoke["side"] == "a" and smoke["thrower"] == "P1"
    assert smoke["path"][0] == [1250, 100.0, 200.0, 0.0]    # real flight, world units
    assert smoke["path"][1] == [1266, 105.0, 210.0, 20.0]
    assert smoke["start"] == 1300 and smoke["end"] == 1500  # the stored smoke lifetime
    assert smoke["r"] == 144.0                              # world units
    molly = utility["molotov"]
    assert molly["side"] == "b"
    # §8.9: the shape is the flame field around the impact point, not the victims' positions
    assert (molly["x"], molly["y"]) == (50.0, 60.0)
    assert len(molly["flames"]) > 1 and molly["flame_r"] > 0
    assert all(51.0 != dx for dx, _ in molly["flames"])
    assert molly["start"] == 1500 and molly["end"] == 1500 + int(7.0 * 64)
    blind = payload["blinds"][0]
    assert blind["victim"] == "P2" and blind["thrower"] == "P1"
    assert blind["end"] == 1405 + int(1.5 * 64)


def test_a_detonation_without_a_path_keeps_the_straight_fallback():
    """Old bundles have no `grenade_paths`: the first replay's throw -> detonation line stays."""
    detonations = pd.DataFrame([
        {"round_no": 2, "tick": 1300, "type": "smoke", "thrower_id": "111", "x": 10.0, "y": 20.0},
    ])
    grenades = pd.DataFrame([
        {"round_no": 2, "throw_tick": 1250, "thrower_id": "111", "weapon": "smokegrenade",
         "type": "smoke"},
    ])
    payload = build(detonations=detonations, grenades=grenades)
    assert len(payload["utility"]) == 1
    item = payload["utility"][0]
    assert item["approx"] is True and item["kind"] == "smoke"
    assert item["throw_tick"] == 1250 and item["end"] == 1300


def test_bomb_events_are_labels_only():
    events = pd.DataFrame([
        {"round_no": 2, "tick": 2000, "type": "plant_start", "steam_id": "111", "has_kit": None},
        {"round_no": 2, "tick": 2100, "type": "defuse_start", "steam_id": "222", "has_kit": True},
    ])
    payload = build(bomb_events=events)
    assert payload["bomb_events"] == [
        {"tick": 2000, "type": "plant_start", "label": "P1", "has_kit": None},
        {"tick": 2100, "type": "defuse_start", "label": "P2", "has_kit": True},
    ]


def test_kills_carry_the_deathnotice_flags():
    kills = pd.DataFrame([{
        "round_no": 2, "tick": 1008, "attacker_id": "111", "victim_id": "222",
        "assister_id": None, "weapon": "ak47", "headshot": True, "wallbang": True,
        "through_smoke": True, "noscope": False, "attacker_blind": True,
        "post_match": False, "is_team_kill": False,
    }])
    kill = build(kills=kills)["kills"][0]
    assert kill["headshot"] and kill["wallbang"] and kill["through_smoke"]
    assert kill["attacker_blind"] and not kill["noscope"]

def test_shots_carry_the_shooter_label_and_the_weapon():
    """§8.5: one entry per bullet of the round, label only (no steam id), inside the frame window."""
    shots = pd.DataFrame([
        {"round_no": 2, "tick": 1008, "shooter_id": "111", "weapon": "ak47"},
        {"round_no": 2, "tick": 1010, "shooter_id": "222", "weapon": "usp"},
        {"round_no": 2, "tick": 5000, "shooter_id": "111", "weapon": "ak47"},   # outside the window
        {"round_no": 3, "tick": 1009, "shooter_id": "111", "weapon": "ak47"},   # other round
        {"round_no": 2, "tick": 1012, "shooter_id": "999", "weapon": "ak47"},   # unknown id
    ])
    payload = build(shots=shots)
    assert [(shot["tick"], shot["a"], shot["w"]) for shot in payload["shots"]] == [
        (1008, "P1", "ak47"), (1010, "P2", "usp")]
    assert all("steam_id" not in shot for shot in payload["shots"])


def test_a_molotov_burns_for_the_interval_the_game_reported():
    """§8.5: start/end come from `fires` (startburn -> inferno_expire), not from the last damage."""
    paths = pd.DataFrame([
        {"round_no": 2, "tick": 1000, "entity_id": 7, "segment": 0, "type": "molotov",
         "thrower_id": "111", "x": 100.0, "y": 100.0, "z": 0.0},
        {"round_no": 2, "tick": 1030, "entity_id": 7, "segment": 0, "type": "molotov",
         "thrower_id": "111", "x": 400.0, "y": 400.0, "z": 0.0},
    ])
    detonations = pd.DataFrame([
        {"round_no": 2, "tick": 1030, "type": "molotov", "entity_id": 7,
         "thrower_id": "111", "x": 400.0, "y": 400.0, "z": 0.0},
    ])
    fires = pd.DataFrame([
        {"round_no": 2, "entity_id": 7, "thrower_id": "111", "start_tick": 1030,
         "expire_tick": 1030 + 64 * 6, "x": 400.0, "y": 400.0, "z": 0.0},
    ])
    damages = pd.DataFrame([
        {"round_no": 2, "tick": 1100, "weapon": "inferno", "victim_x": 420.0, "victim_y": 410.0},
        {"round_no": 2, "tick": 1230, "weapon": "inferno", "victim_x": 430.0, "victim_y": 415.0},
    ])
    payload = build(grenade_paths=paths, detonations=detonations, fires=fires, damages=damages)
    molotov = next(item for item in payload["utility"] if item["kind"] == "molotov")
    assert molotov["start"] == 1030
    assert molotov["end"] == 1030 + 64 * 6                  # 6 s of fire, not 2 s of damage
    assert molotov["end"] - molotov["start"] > 64 * 3
    # 8.9: the shape is the flame field around the impact point, never the victims
    assert len(molotov["flames"]) > 1
    assert (molotov["x"], molotov["y"]) == (400.0, 400.0)
    assert molotov["flame_r"] > 0
    moved = damages.assign(victim_x=damages["victim_x"] + 900)
    other = build(grenade_paths=paths, detonations=detonations, fires=fires, damages=moved)
    again = next(item for item in other["utility"] if item["kind"] == "molotov")
    assert again["flames"] == molotov["flames"], "the fire shape must not depend on who burned"


def test_payload_has_no_steam_ids_and_carries_the_round_and_map():
    payload = build()
    text = json.dumps(payload)
    for steam_id in LABELS:
        assert steam_id not in text
    assert payload["round"]["round_no"] == 2
    assert payload["round"]["tickrate"] == 64.0
    assert payload["map_name"] == "de_test"
    assert {p["label"] for p in payload["players"]} == {"P1", "P2"}


def test_label_map_follows_a_redacted_id_to_its_pseudonym():
    """A redact job rewrites the bundle's ids, so the replay must map both ids to one label."""
    from iaserver.analysis.replay_view import label_map

    rows = [{"steam_id": "111", "name": "Alpha", "team": "a", "kills": 9, "redacted": False},
            {"steam_id": "222", "name": "Beta", "team": "b", "kills": 3, "redacted": True}]
    mapping = label_map(rows, {"222": "redacted-abc123"})
    assert mapping["111"] == "P1" and mapping["222"] == "P2"
    assert mapping["redacted-abc123"] == "P2"
    # without a recorded pseudonym only the ids the bundle still holds are mapped
    assert "redacted-abc123" not in label_map(rows, {})


# --------------------------------------------------------------------------- API
@pytest.mark.integration
def test_replay_endpoint_serves_one_round(app_env, pg, bundle_dir):
    from .apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    try:
        response = app_env.client.get(f"/matches/{match_id}/replay/1")
        assert response.status_code == 200
        body = response.json()
        assert body["round"]["round_no"] == 1
        assert body["frames"]["ticks"] == sorted(body["frames"]["ticks"])
        assert len(body["frames"]["players"]) == len(payload["players"])
        assert {p["label"] for p in body["players"]} == {f"P{i}" for i in range(1, 11)}
        assert {p["label"] for p in body["frames"]["players"]} == {
            f"P{i}" for i in range(1, 11)}
        stealth = [str(p["steam_id"]) for p in payload["players"]]
        text = response.text
        assert all(sid not in text for sid in stealth)
        # one round only: no other round's kills or bomb path
        assert all(kill["tick"] >= body["frames"]["ticks"][0] for kill in body["kills"])
        assert (body["map_name"] or "").startswith("de_")
        # r3 (replay-standard §5): the HUD data is in the frames, one value per tick
        frame = body["frames"]["players"][0]
        ticks = body["frames"]["ticks"]
        for key in ("money", "flash", "smoke", "he", "molly", "spotted_by", "z", "pitch"):
            assert key in frame, key
            assert len(frame[key]) == len(ticks), key
        assert any(value for value in frame["money"] if value)
        # §7.5: the zone-control circles are gone from the replay
        assert "zones" not in body
        # §7.3 / §7.4: utility objects and the kill flags the feed needs
        assert isinstance(body["utility"], list)
        for item in body["utility"]:
            assert {"kind", "side", "start", "end", "path", "x", "y"} <= set(item)
            assert item["path"] and all(len(point) == 4 for point in item["path"])
        assert isinstance(body["bomb_events"], list)
        for kill in body["kills"]:
            assert {"headshot", "wallbang", "through_smoke", "noscope",
                    "attacker_blind"} <= set(kill)
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


@pytest.mark.integration
def test_replay_unknown_round_and_missing_layer(app_env, pg, bundle_dir):
    from .apibase import seed_match

    payload, match_id = seed_match(pg, bundle_dir)
    try:
        rounds = app_env.client.get(f"/matches/{match_id}/rounds").json()["rounds"]
        last = max(r["round_no"] for r in rounds)
        assert app_env.client.get(f"/matches/{match_id}/replay/{last + 1}").status_code == 404
        assert app_env.client.get(f"/matches/{match_id}/replay/0").status_code == 422
        pg.execute("delete from match_artifacts where match_id = %s and layer = 'replay'",
                   (match_id,))
        response = app_env.client.get(f"/matches/{match_id}/replay/1")
        assert response.status_code == 404
        assert "replay" in response.json()["detail"]
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


@pytest.mark.integration
def test_replay_keeps_a_redacted_player_after_the_redact_job(app_env, pg, worker_conn, bundle_dir,
                                                             tmp_path):
    """The redact job rewrites the bundle ids; the replay must still show all ten players (R160).

    The API does not hold `REDACTION_SALT`: the worker records the id -> hash mapping through
    `register_redacted_pseudonyms`, and the API reads it back (R161).
    """
    import shutil

    from psycopg.types.json import Jsonb

    from iaserver.core.db import rpc
    from iaserver.pipeline.bundle import read_bundle
    from iaserver.pipeline.redact import pseudonym, redact_bundle

    from .apibase import StubReader, seed_match

    bundle = read_bundle(bundle_dir, layers=("events",))
    steam_id = str(bundle["events"]["players"]["steam_id"][0])
    kills = bundle["events"]["kills"]
    involved = sorted({int(r) for r, a, v in zip(kills["round_no"], kills["attacker_id"],
                                                 kills["victim_id"])
                       if str(a) == steam_id or str(v) == steam_id})
    round_no = involved[0] if involved else 1
    copy = tmp_path / "bundle"
    shutil.copytree(bundle_dir, copy)
    salt = app_env.settings.redaction_salt.get_secret_value()
    assert redact_bundle(copy, [steam_id], salt)
    app_env.app.state.reader = StubReader(copy)
    # what the worker does after rewriting a bundle: record the hash (as worker_role)
    hidden_hash = pseudonym(steam_id, salt)
    rpc(worker_conn, "register_redacted_pseudonyms", Jsonb({steam_id: hidden_hash}))
    worker_conn.execute("reset role")        # the fixture leaves the shared connection as worker
    # the row is flagged by the redaction (finish_job reads the `redactions` table), which is what
    # makes match_players.redacted true
    pg.execute("insert into redactions (steam_id) values (%s) on conflict do nothing", (steam_id,))
    payload, match_id = seed_match(pg, bundle_dir, redacted_steam_ids=[steam_id])
    try:
        response = app_env.client.get(f"/matches/{match_id}/replay/{round_no}")
        assert response.status_code == 200
        body = response.json()
        assert len(body["players"]) == len(payload["players"]) == 10
        assert {p["label"] for p in body["players"]} == {f"P{i}" for i in range(1, 11)}
        assert all(p["team"] in ("a", "b") for p in body["players"])
        assert len(body["frames"]["players"]) == 10
        assert all(player["label"] for player in body["frames"]["players"])
        assert all(player["team"] in ("a", "b") for player in body["frames"]["players"])
        # after the redaction every id in the bundle is the pseudonym: the kill feed must still
        # name that player by label in a round they were involved in
        hidden_label = next(p["label"] for p in body["players"] if p["name"].startswith("Player"))
        if involved:
            assert any(hidden_label in (kill["attacker"], kill["victim"], kill["assister"])
                       for kill in body["kills"])
        assert body["kills"], "the round has a kill feed"
        # the pseudonym, the real id and the real name must not surface
        hidden_name = next(p["name"] for p in payload["players"] if str(p["steam_id"]) == steam_id)
        assert steam_id not in response.text
        assert hidden_hash not in response.text
        assert hidden_name not in response.text
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from redactions where steam_id = %s", (steam_id,))
        pg.execute("delete from redacted_pseudonyms where steam_id = %s", (steam_id,))
        app_env.app.state.reader = StubReader(bundle_dir)


@pytest.mark.integration
def test_the_mesh_map_plan_endpoints_are_gone(app_env):
    """§8.1 removed the mesh drawing: the replay uses web/public/radar, not the API."""
    assert app_env.client.get("/maps/de_mirage").status_code == 404
    assert app_env.client.get("/maps/de_mirage/meta").status_code == 404
    assert app_env.client.get("/maps").status_code == 404
