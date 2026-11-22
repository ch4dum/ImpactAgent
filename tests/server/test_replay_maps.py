"""The replay / Map Zones radar projection (replay-standard §8.1).

Three independent checks per map:

1. **Mesh anchors** - corners sampled from the real nav/collision geometry must re-project onto the
   exact stored pixel and that pixel must be opaque on the served image (proves image and transform
   belong together).
2. **Valve's own overview anchors** - `CTSpawn`, `TSpawn`, `bombA`, `bombB` come from
   `resource/overviews/<map>.txt` inside the same commit as the image; the stored fractions must sit
   on an opaque pixel inside the image.
3. **Real demo positions** - `tests/fixtures/radar_anchors.json` holds medians of real demo frames
   per in-game callout (spawns, sites, busiest places). Each spawn must project within 10% of the
   image from Valve's spawn icon and each site within 15% from the site icon, and every place must
   land on an opaque pixel. This is what caught the old Mirage offset (the projection put CT spawn
   outside the image).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from scripts.replay_maps import read_png, world_to_pixel

ROOT = Path(__file__).resolve().parents[2]
RADAR = ROOT / "web" / "public" / "radar"
BUNDLES = ROOT / "data" / "bundles"
MAPS = json.loads((RADAR / "maps.json").read_text(encoding="utf-8"))["maps"]
DEMO_ANCHORS = json.loads(
    (ROOT / "tests" / "fixtures" / "radar_anchors.json").read_text(encoding="utf-8"))["maps"]
LOWER_MAPS = {"de_nuke", "de_train", "de_vertigo"}
SPAWN_TOLERANCE = 0.10     # fraction of the image edge
SITE_TOLERANCE = 0.15


def _image(entry: dict, lower: bool = False) -> tuple[int, int, np.ndarray]:
    name = Path(entry["lower_image" if lower else "image"]).name
    return read_png(RADAR / name)


def test_every_map_has_the_overview_values_and_its_image():
    assert MAPS, "no radars built"
    for name, entry in MAPS.items():
        assert entry["scale"] > 0
        assert entry["width"] > 0 and entry["height"] > 0
        width, height, _rgba = _image(entry)
        assert (width, height) == (entry["width"], entry["height"]), name
        # de_cbble has no nav mesh in awpy-data, so only the overview anchors apply there
        assert entry["anchors"] or name in {"de_cbble", "de_eldorado"}, name


def test_the_index_was_built_from_the_pinned_assets():
    source = json.loads((RADAR / "maps.json").read_text(encoding="utf-8"))["source"]
    manifest = json.loads((ROOT / "docs" / "cs2-radars" / "manifest.json")
                          .read_text(encoding="utf-8"))
    assert source["commit"] == manifest["commit"]
    assert (ROOT / "web" / "public" / "radar" / "SOURCE.md").is_file()


def test_anchors_land_on_the_right_pixel_and_on_the_map():
    """A real world point -> the stored pixel -> opaque there (image and transform agree)."""
    for name, entry in MAPS.items():
        _width, _height, rgba = _image(entry)
        for anchor in entry["anchors"]:
            px, py = world_to_pixel(entry, anchor["world"][0], anchor["world"][1])
            assert abs(px - anchor["pixel"][0]) < 0.6, (name, anchor)
            assert abs(py - anchor["pixel"][1]) < 0.6, (name, anchor)
            assert rgba[int(py), int(px), 3] >= 128, (name, anchor, "transparent")


def test_overview_anchors_are_inside_the_image():
    """Valve's loading-screen icons sit on the image (they are not necessarily on a drawn floor)."""
    for name, entry in MAPS.items():
        _width, _height, rgba = _image(entry)
        if not entry["overview_anchors"]:
            continue             # the RadGen-rendered maps ship no spawn / site icons
        opaque = 0
        for key, (fx, fy) in entry["overview_anchors"].items():
            px, py = fx * entry["width"], fy * entry["height"]
            assert 0 <= px < entry["width"] and 0 <= py < entry["height"], (name, key)
            if rgba[int(py), int(px), 3] >= 128:
                opaque += 1
        # most icons sit on drawn floor; one can fall on a roof or a gap and that is fine
        assert opaque >= max(1, len(entry["overview_anchors"]) - 1), name


def test_multi_level_maps_have_a_lower_radar_and_a_real_altitude_split():
    for name in LOWER_MAPS:
        entry = MAPS[name]
        assert entry["lower_image"], name
        assert entry["lower_z"] is not None, name
        assert abs(entry["lower_z"]) < 20000, name
        lower_width, lower_height, _rgba = _image(entry, lower=True)
        assert (lower_width, lower_height) == (entry["width"], entry["height"])
        assert entry["lower_anchors"], name
    for name, entry in MAPS.items():
        if name in LOWER_MAPS:
            continue
        assert entry["lower_z"] is None, name


def test_nuke_split_is_the_game_s_altitude_band():
    assert MAPS["de_nuke"]["lower_z"] == -495.0      # verticalsections.lower.AltitudeMax


@pytest.mark.parametrize("map_name", sorted(DEMO_ANCHORS))
def test_real_demo_places_project_where_valve_says(map_name):
    """The §8.1 acceptance test: real spawns / sites / callouts from our demos."""
    entry = MAPS[map_name]
    fixtures = DEMO_ANCHORS[map_name]
    _width, _height, rgba = _image(entry)
    width, height = entry["width"], entry["height"]
    for place, (x, y) in fixtures["spawns"].items():
        px, py = world_to_pixel(entry, x, y)
        assert 0 <= px < width and 0 <= py < height, (map_name, place, px, py)
        assert rgba[int(py), int(px), 3] >= 128, (map_name, place, "spawn not on the map image")
        icon = entry["overview_anchors"][place]
        error = math.hypot(px - icon[0] * width, py - icon[1] * height)
        assert error <= SPAWN_TOLERANCE * max(width, height), (map_name, place, round(error))
    for site, (x, y) in fixtures["sites"].items():
        px, py = world_to_pixel(entry, x, y)
        assert 0 <= px < width and 0 <= py < height, (map_name, site, px, py)
        icon = entry["overview_anchors"][f"bomb{site}"]
        error = math.hypot(px - icon[0] * width, py - icon[1] * height)
        assert error <= SITE_TOLERANCE * max(width, height), (map_name, site, round(error))
    for place, (x, y, _z) in fixtures["places"].items():
        px, py = world_to_pixel(entry, x, y)
        assert 0 <= px < width and 0 <= py < height, (map_name, place, px, py)
        # a callout can sit under a roof the radar draws as a transparent gap: allow that when the
        # map content is right next to it, but never a wild projection
        alpha = rgba[int(py), int(px), 3]
        if alpha < 128:
            window = rgba[max(0, int(py) - 16):int(py) + 17, max(0, int(px) - 16):int(px) + 17, 3]
            assert (window >= 128).any(), (map_name, place, "callout far from the map content")


def test_no_map_falls_back_to_a_mesh_drawing():
    """§8.1: mesh drawing is removed; every map the product lists has a real radar image."""
    assert len(MAPS) >= 16
    for name, entry in MAPS.items():
        assert (RADAR / Path(entry["image"]).name).is_file(), name
        assert entry["source"] in ("valve", "radgen"), name
    # the three community maps we used to fall back on now ship a radar too
    for name in ("de_cbble", "de_debris", "de_eldorado", "de_poseidon"):
        assert name in MAPS, name


@pytest.mark.parametrize("map_name,bundle_prefix", [
    ("de_mirage", "003850878442929127864"),
    ("de_dust2", "003849547149096255807"),
])
def test_positions_from_a_real_match_project_inside_the_radar(map_name, bundle_prefix):
    """Real kill positions from our own bundle, not synthetic points."""
    import pandas as pd

    bundles = [p for p in BUNDLES.glob(f"{bundle_prefix}*") if (p / "manifest.json").is_file()]
    if not bundles:
        pytest.skip("bundle not on this machine")
    manifest = json.loads((bundles[0] / "manifest.json").read_text(encoding="utf-8"))
    prefix = manifest["layers"]["events"]["prefix"]
    kills = pd.read_parquet(bundles[0] / prefix / "kills.parquet")
    points = kills[["attacker_x", "attacker_y"]].dropna().to_numpy()
    assert len(points) > 20
    entry = MAPS[map_name]
    width, height, rgba = _image(entry)
    inside = opaque = 0
    for x, y in points:
        px, py = world_to_pixel(entry, float(x), float(y))
        if 0 <= px < width and 0 <= py < height:
            inside += 1
            if rgba[int(py), int(px), 3] >= 128:
                opaque += 1
    assert inside / len(points) > 0.98
    assert opaque / max(inside, 1) > 0.95
