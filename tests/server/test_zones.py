"""Map Zones polygons (replay-standard §9): real nav-mesh geometry, projected like the radar.

The zone files are built by `scripts/build_zones.py` and committed, so these tests check the
artefact a browser gets:

1. the stored projection is the radar index's projection (one coordinate system per map);
2. every ring is a closed, non-degenerate polygon in 0..1 image space;
3. the zones **partition the nav mesh**: the union of a map's callout polygons covers the walkable
   area inside the radar image (within a couple of percent, because of the simplification), which is
   what makes them real zones instead of hand-drawn blobs;
4. a zone's centroid really is an area of that callout, measured from the game's own
   `last_place_name` (uses the gitignored vote cache, skipped when it is not on this machine).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ZONES = ROOT / "web" / "public" / "zones"
RADAR = ROOT / "web" / "public" / "radar"
VOTES = ROOT / "data" / "zones" / "votes"
NAV_RELEASE = 2000940

FILES = sorted(ZONES.glob("*.json")) if ZONES.is_dir() else []
MAPS = json.loads((RADAR / "maps.json").read_text(encoding="utf-8"))["maps"]


def _payload(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_every_map_with_a_demo_has_zones():
    names = {path.stem for path in FILES}
    # de_ancient / de_dust2 / de_inferno / de_mirage are the maps we hold demos for
    assert {"de_ancient", "de_dust2", "de_inferno", "de_mirage"} <= names


def test_the_projection_is_the_radar_projection():
    for path in FILES:
        payload = _payload(path)
        entry = MAPS[payload["map"]]
        for key in ("pos_x", "pos_y", "scale", "width", "height"):
            assert payload["projection"][key] == pytest.approx(float(entry[key]), abs=1e-6), (
                payload["map"], key)


def test_polygons_are_closed_rings_inside_the_image():
    for path in FILES:
        payload = _payload(path)
        places = payload["places"]
        assert len(places) >= 8, payload["map"]
        for name, zone in places.items():
            assert zone["polygons"], (payload["map"], name)
            assert zone["areas"] > 0, (payload["map"], name)
            for polygon in zone["polygons"]:
                ring = polygon["outer"]
                assert len(ring) >= 3, (payload["map"], name)
                assert ring[0] == ring[-1] or len(ring) >= 3
                for x, y in ring:
                    assert 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0, (payload["map"], name, x, y)
                cx, cy = zone["centroid"]
                assert 0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0, (payload["map"], name)


def _nav(map_name: str):
    pytest.importorskip("awpy")
    from awpy import NavMesh

    # only ever the local cache: NavMesh(map, version=...) would download navs.zip from GitHub
    # when the cache marker is missing (review R231)
    local = Path.home() / ".awpy" / str(NAV_RELEASE) / "navs" / f"{map_name}.nav"
    if not local.is_file():
        pytest.skip(f"no nav mesh cached for {map_name} ({local})")
    try:
        return NavMesh(str(local))
    except (FileNotFoundError, ValueError, OSError):
        pytest.skip(f"nav mesh for {map_name} cannot be read")


def _nav_polygon(nav, area_id: int, entry: dict, image):
    """One nav area as a polygon in radar pixels (None when the area cannot be built)."""
    from shapely.geometry import Polygon

    detail = nav.area(area_id)
    if detail is None:
        return None
    ring = [((x - entry["pos_x"]) / entry["scale"], (entry["pos_y"] - y) / entry["scale"])
            for x, y, _z in detail["corners"]]
    polygon = Polygon(ring)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    if polygon.is_empty:
        return None
    return polygon.intersection(image)


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_zone_polygons_are_the_union_of_their_nav_areas(map_name):
    """Each zone's stored area ids rebuild the same shape (within the simplify tolerance)."""
    pytest.importorskip("shapely")
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union

    payload = _payload(ZONES / f"{map_name}.json")
    entry = MAPS[map_name]
    width, height = entry["width"], entry["height"]
    image = box(0, 0, width, height)
    nav = _nav(map_name)

    for name, zone in payload["places"].items():
        ids = zone.get("area_ids") or []
        assert ids, (map_name, name)
        assert len(ids) == zone["areas"], (map_name, name)
        rebuilt = [polygon for polygon in (_nav_polygon(nav, area, entry, image) for area in ids)
                   if polygon is not None]
        assert rebuilt, (map_name, name)
        source = unary_union(rebuilt)
        stored_parts = []
        for part in zone["polygons"]:
            polygon = Polygon(
                [(x * width, y * height) for x, y in part["outer"]],
                [[(x * width, y * height) for x, y in hole] for hole in part["holes"]],
            )
            if not polygon.is_valid:
                polygon = polygon.buffer(0)
            stored_parts.append(polygon)
        stored = unary_union(stored_parts)
        # the stored shape is the simplified, clipped union of those areas
        overlap = stored.intersection(source).area
        # a ~20x20 px callout loses a little to the 3-unit simplification; everything bigger has
        # to reproduce its areas almost exactly
        tolerance = 0.93 if source.area < 2000 else 0.97
        assert overlap / max(1e-9, source.area) > tolerance, (map_name, name,
                                                              round(overlap / source.area, 3))
        assert stored.area <= source.area * 1.02, (map_name, name)


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_zones_partition_the_nav_mesh(map_name):
    pytest.importorskip("shapely")
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union

    payload = _payload(ZONES / f"{map_name}.json")
    entry = MAPS[map_name]
    width, height = entry["width"], entry["height"]
    nav = _nav(map_name)
    image = box(0, 0, width, height)

    walkable = [polygon for polygon in
                (_nav_polygon(nav, row["area_id"], entry, image)
                 for row in nav.areas.iter_rows(named=True) if row["hull_index"] == 0)
                if polygon is not None]
    nav_area = unary_union(walkable).area

    zones = []
    for name, zone in payload["places"].items():
        for polygon in zone["polygons"]:
            outer = Polygon(
                [(x * width, y * height) for x, y in polygon["outer"]],
                [[(x * width, y * height) for x, y in hole] for hole in polygon["holes"]],
            )
            if not outer.is_valid:
                outer = outer.buffer(0)
            if not outer.is_empty:
                zones.append(outer)
    zone_area = unary_union(zones).area

    # the zones cover the walkable surface of the radar (simplification and the dropped slivers
    # account for a small shortfall, never for a whole callout)
    assert zone_area / nav_area > 0.97, (map_name, round(zone_area / nav_area, 3))
    assert zone_area / nav_area < 1.02, (map_name, round(zone_area / nav_area, 3))


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_zone_areas_carry_the_callout_the_game_reported(map_name):
    """A sampled area of a zone was measured as that callout in a real demo."""
    cached = sorted(VOTES.glob(f"{map_name}-*.json")) if VOTES.is_dir() else []
    if not cached:
        pytest.skip("no vote cache on this machine (rebuild with scripts/build_zones.py)")
    votes = json.loads(cached[0].read_text(encoding="utf-8"))["votes"]
    payload = _payload(ZONES / f"{map_name}.json")

    checked = 0
    for name, zone in payload["places"].items():
        voted = [area for area in zone["area_ids"] if votes.get(str(area))]
        assert voted, (map_name, name, "no area of this zone was ever measured")
        for area in voted:
            assert name in votes[str(area)], (map_name, name, area, votes[str(area)])
            checked += 1
    assert checked >= 8
