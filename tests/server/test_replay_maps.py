"""The replay radar projection (replay-standard §7.1).

Per map: the game's overview values (awpy map_data) turn world coordinates into radar pixels.
The anchors were sampled from the real collision mesh, so re-projecting them must land on the
exact stored pixel and that pixel must be opaque on the served radar image. A second test uses
real positions from our own bundles (kills) for the maps we have demos for.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from scripts.replay_maps import read_png, world_to_pixel

ROOT = Path(__file__).resolve().parents[2]
RADAR = ROOT / "web" / "public" / "radar"
BUNDLES = ROOT / "data" / "bundles"
MAPS = json.loads((RADAR / "maps.json").read_text(encoding="utf-8"))["maps"]
LOWER_MAPS = {"de_nuke", "de_train", "de_vertigo"}


def test_every_map_has_the_overview_values_and_its_image():
    assert MAPS, "no radars built"
    for name, entry in MAPS.items():
        assert entry["scale"] > 0
        assert entry["width"] > 0 and entry["height"] > 0
        image = RADAR / Path(entry["image"]).name
        width, height, _rgba = read_png(image)
        assert (width, height) == (entry["width"], entry["height"]), name
        assert entry["anchors"], f"{name}: no anchors from the mesh"


def test_anchors_land_on_the_right_pixel_and_on_the_map():
    """The per-map acceptance test: a real world point -> the stored pixel -> opaque there."""
    for name, entry in MAPS.items():
        _width, _height, rgba = read_png(RADAR / Path(entry["image"]).name)
        for anchor in entry["anchors"]:
            px, py = world_to_pixel(entry, anchor["world"][0], anchor["world"][1])
            assert abs(px - anchor["pixel"][0]) < 0.6, (name, anchor)
            assert abs(py - anchor["pixel"][1]) < 0.6, (name, anchor)
            assert rgba[int(py), int(px), 3] >= 128, (name, anchor, "transparent")


def test_multi_level_maps_have_a_lower_radar_and_a_real_altitude_split():
    for name in LOWER_MAPS:
        entry = MAPS[name]
        assert entry["lower_image"], name
        assert entry["lower_z"] is not None, name           # the altitude band boundary\n        assert entry["lower_z"] < 10000, name                  # below the default section max
        lower = RADAR / Path(entry["lower_image"]).name
        width, height, _rgba = read_png(lower)
        assert (width, height) == (entry["width"], entry["height"])
        assert entry["lower_anchors"], name
    for entry in MAPS.values():
        if entry["image"].split("/")[-1].replace(".png", "") in LOWER_MAPS:
            continue
        assert entry["lower_z"] is None


def test_nuke_split_is_the_game_s_altitude_band():
    assert MAPS["de_nuke"]["lower_z"] == -495.0      # verticalsections.lower.AltitudeMax


@pytest.mark.parametrize("map_name,bundle_prefix", [
    ("de_mirage", "003850878442929127864"),
    ("de_dust2", "003849547149096255807"),
])
def test_positions_from_a_real_match_project_inside_the_radar(map_name, bundle_prefix):
    """Real kill positions from our own bundle, not synthetic points."""
    bundles = [p for p in BUNDLES.glob(f"{bundle_prefix}*") if (p / "manifest.json").is_file()]
    if not bundles:
        pytest.skip("bundle not on this machine")
    manifest = json.loads((bundles[0] / "manifest.json").read_text(encoding="utf-8"))
    prefix = manifest["layers"]["events"]["prefix"]
    kills = pd.read_parquet(bundles[0] / prefix / "kills.parquet")
    points = kills[["attacker_x", "attacker_y"]].dropna().to_numpy()
    assert len(points) > 20
    entry = MAPS[map_name]
    width, height, rgba = read_png(RADAR / Path(entry["image"]).name)
    inside = 0
    opaque = 0
    for x, y in points:
        px, py = world_to_pixel(entry, float(x), float(y))
        if 0 <= px < width and 0 <= py < height:
            inside += 1
            if rgba[int(py), int(px), 3] >= 128:
                opaque += 1
    assert inside / len(points) > 0.98
    assert opaque / max(inside, 1) > 0.95
