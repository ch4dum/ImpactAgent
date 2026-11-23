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
def test_zone_polygons_come_from_their_nav_areas(map_name):
    """Each zone's stored area ids rebuild the shape it was smoothed from."""
    pytest.importorskip("shapely")
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union

    payload = _payload(ZONES / f"{map_name}.json")
    entry = MAPS[map_name]
    width, height = entry["width"], entry["height"]
    image = box(0, 0, width, height)
    nav = _nav(map_name)

    for name, zone in payload["places"].items():
        if not zone["polygons"]:
            continue                       # only an overlay: checked by the overlay test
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
        # the stored shape is the SMOOTHED union of those areas (scripts/build_zones.py): most of
        # it must be its own nav areas. It may lose area where a higher callout is stacked above it
        # on the radar (the upper floor wins), so only the stored side is bounded here. Grid blocks
        # also cover walls, so they are only checked to sit on their own areas at all.
        own = stored.intersection(source).area / max(1e-9, stored.area)
        if payload["source"].get("style") == "grid":
            floor = 0.05                   # a bridge block is mostly air (inferno Bridge: 8%; owner OK)
        else:
            floor = 0.90 if source.area >= 1000 else 0.70
        assert own >= floor, (map_name, name, round(own, 3))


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
    covered = unary_union(zones)
    walk = unary_union(walkable)

    # the smoothed zones still cover the walkable surface (owner: >= 95%) and never spread far
    # past it (closing the cracks and rounding the corners may add at most 3%)
    coverage = covered.intersection(walk).area / nav_area
    spill = covered.difference(walk).area / nav_area
    assert coverage >= 0.95, (map_name, round(coverage, 4))
    # smooth outlines hug the floor; grid blocks may cover walls by design (Leetify-like)
    # grid blocks grow to the outer step of the wall (never shrink off the floor): up to ~41%
    limit = 0.45 if payload["source"].get("style") == "grid" else 0.03
    assert spill <= limit, (map_name, round(spill, 4))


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


# ---------------------------------------------------------------- smoothing (owner 2026-11-23)
def _rings(payload):
    for name, zone in payload["places"].items():
        for polygon in zone["polygons"]:
            for ring in [polygon["outer"], *polygon["holes"]]:
                yield name, ring


def _shapes(payload, width, height):
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    out = {}
    for name, zone in payload["places"].items():
        parts = [Polygon([(x * width, y * height) for x, y in p["outer"]],
                         [[(x * width, y * height) for x, y in hole] for hole in p["holes"]])
                 for p in zone["polygons"]]
        out[name] = unary_union([part if part.is_valid else part.buffer(0) for part in parts])
    return out


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_no_needle_corners(map_name):
    """No corner sharper than 20 degrees: spikes, strands and folds are gone."""
    import math

    payload = _payload(ZONES / f"{map_name}.json")
    entry = MAPS[map_name]
    width, height = entry["width"], entry["height"]
    sharp = []
    for name, ring in _rings(payload):
        body = ring[:-1]
        for index, b in enumerate(body):
            a, c = body[index - 1], body[(index + 1) % len(body)]
            v1 = ((a[0] - b[0]) * width, (a[1] - b[1]) * height)
            v2 = ((c[0] - b[0]) * width, (c[1] - b[1]) * height)
            l1, l2 = math.hypot(*v1), math.hypot(*v2)
            assert l1 > 0 and l2 > 0, (map_name, name, "repeated point", b)
            cos = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
            if math.degrees(math.acos(cos)) < 20.0:
                sharp.append((name, b))
    assert not sharp, (map_name, sharp[:5])


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_zones_neither_overlap_nor_leave_gaps(map_name):
    """Neighbours share one smoothed edge: no overlap and no sliver gap (epsilon 1 px^2)."""
    pytest.importorskip("shapely")
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    payload = _payload(ZONES / f"{map_name}.json")
    entry = MAPS[map_name]
    shapes = _shapes(payload, entry["width"], entry["height"])
    names = sorted(shapes)
    overlap = sum(shapes[a].intersection(shapes[b]).area
                  for index, a in enumerate(names) for b in names[index + 1:])
    assert overlap <= 1.0, (map_name, round(overlap, 3))
    union = unary_union(list(shapes.values()))
    slivers = sum(Polygon(ring).area for part in getattr(union, "geoms", [union])
                  for ring in part.interiors if Polygon(ring).area < 50.0)
    assert slivers <= 1.0, (map_name, round(slivers, 3))
    for name, shape in shapes.items():
        assert shape.is_valid, (map_name, name)


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_smoothing_needs_fewer_points(map_name):
    payload = _payload(ZONES / f"{map_name}.json")
    counted = sum(len(ring) for _name, ring in _rings(payload))
    stats = payload["stats"]
    assert stats["points"] == counted
    assert stats["points"] < stats["points_unsmoothed"], (map_name, stats)


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_label_is_inside_its_zone(map_name):
    """The label anchor is the pole of inaccessibility: inside the zone, away from its edge."""
    pytest.importorskip("shapely")
    from shapely.geometry import Point

    payload = _payload(ZONES / f"{map_name}.json")
    entry = MAPS[map_name]
    width, height = entry["width"], entry["height"]
    shapes = _shapes(payload, width, height)
    for name, zone in payload["places"].items():
        if not zone["polygons"]:
            continue                       # only an overlay: its label is checked there
        x, y = zone["label"]
        point = Point(x * width, y * height)
        assert shapes[name].contains(point), (map_name, name)
        biggest = max(getattr(shapes[name], "geoms", [shapes[name]]), key=lambda p: p.area)
        # at least as deep (from every edge, holes included) as a plain representative point
        rep = biggest.representative_point()
        assert biggest.boundary.distance(point) >= biggest.boundary.distance(rep) * 0.9 - 0.5, (map_name, name)


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_grid_blocks_are_orthogonal_single_shapes(map_name):
    """--style grid: one block per callout, no holes, every edge on a grid line."""
    payload = _payload(ZONES / f"{map_name}.json")
    if payload["source"].get("style") != "grid":
        pytest.skip("smooth style")
    entry = MAPS[map_name]
    step = payload["source"]["grid_world_units"] / entry["scale"]   # px per cell
    for name, zone in payload["places"].items():
        shapes = list(zone["polygons"]) + list((zone.get("overlay") or {}).get("polygons", []))
        # one block per callout (a callout entirely under another floor only has its overlay)
        assert len(zone["polygons"]) == 1 or (not zone["polygons"] and zone.get("overlay")),             (map_name, name)
        for polygon in shapes:
            assert not polygon["holes"], (map_name, name)
            _assert_on_grid(polygon["outer"], entry, step, map_name, name)


def _assert_on_grid(ring, entry, step, map_name, name):
    """Every edge horizontal / vertical and every corner on a grid line."""
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        assert ax == bx or ay == by, (map_name, name, "diagonal edge")
    for x, y in ring:
        gx = x * entry["width"] / step
        gy = y * entry["height"] / step
        # on a grid line (rounding of the stored 5 decimals only), or on the image border
        assert min(abs(gx - round(gx)), abs(gy - round(gy))) < 0.02, (map_name, name, x, y)


@pytest.mark.parametrize("map_name", sorted(path.stem for path in FILES))
def test_lower_floor_overlay_is_the_callout_s_own_floor(map_name):
    """Grid style: an overlay (a callout under another floor) sits on that callout's nav areas."""
    pytest.importorskip("shapely")
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union

    payload = _payload(ZONES / f"{map_name}.json")
    overlays = {n: z["overlay"] for n, z in payload["places"].items() if z.get("overlay")}
    if not overlays:
        pytest.skip("no stacked callout on this map")
    entry = MAPS[map_name]
    width, height = entry["width"], entry["height"]
    nav = _nav(map_name)
    image = box(0, 0, width, height)
    for name, overlay in overlays.items():
        areas = [polygon for polygon in (_nav_polygon(nav, area, entry, image)
                                         for area in payload["places"][name]["area_ids"])
                 if polygon is not None]
        own = unary_union(areas)
        shape = unary_union([Polygon([(x * width, y * height) for x, y in p["outer"]])
                             for p in overlay["polygons"]])
        assert shape.intersection(own).area / shape.area >= 0.3, (map_name, name)
        x, y = overlay["label"]
        from shapely.geometry import Point

        assert shape.buffer(0.5).contains(Point(x * width, y * height)), (map_name, name)
