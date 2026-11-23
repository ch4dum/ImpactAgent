"""Build the Map Zones polygons (replay-standard §9): real nav-mesh areas per in-game callout.

    python scripts/build_zones.py                 # every map that has a demo on this machine
    python scripts/build_zones.py --map de_dust2  # one map
    python scripts/build_zones.py --check         # verify the committed files

A zone is not a bubble around a callout centroid: it is the union of the CS2 nav-mesh areas that the
game reports as that callout, simplified and projected with the same overview values as the radar
(`web/public/radar/maps.json`). Two inputs:

1. **Geometry** - `awpy.NavMesh` reads the `.nav` file of the pinned awpy-data release (2000940, the
   format awpy 3.1.1 ships: version 36, hull 0 = player hull). Two things to know about that format,
   verified against the game's own `maps/<map>.nav` and ValveResourceFormat's reader:
   - CS2 navs store **no place names** (`placeCount == 0` in every shipped file) and awpy does not
     expose a per-area place, so the place of an area cannot be read from the file.
   - each area is a convex polygon with its neighbours, which is all the geometry we need.
2. **Place labels** - measured from real demos: for every sampled player frame we take the game's own
   `last_place_name` and the nav area the player stands in (`NavMesh.find_area`). Votes per area are
   near-unanimous (a nav area belongs to one callout), then unlabelled areas that are surrounded by
   a single callout adopt it (bounded flood fill), so a zone does not end at the last sampled step.

Output `web/public/zones/<map>.json`: per callout the polygons in 0..1 image coordinates (the same
space as `web/public/radar/maps.json` pixels), the centroid for the label, and the area count.
"""

from __future__ import annotations

import argparse
import bz2
import gzip
import hashlib
import json
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "web" / "public" / "zones"
RADAR = ROOT / "web" / "public" / "radar"
VOTES = ROOT / "data" / "zones" / "votes"
NAV_RELEASE = 2000940

#: Demos we have locally, per map. A demo whose header names another map is skipped.
DEMOS: dict[str, list[str]] = {
    "de_dust2": ["scripts/demos/003849547149096255807_0663000482.dem.bz2",
                 "scripts/demos/dust2win.dem"],
    "de_mirage": ["scripts/demos/003850878442929127864_1489073941.dem.bz2"],
    "de_inferno": ["scripts/demos/003852158461294936246_0991785667.dem.bz2"],
    "de_ancient": ["scripts/demos/ancient.dem"],
}
SAMPLE_STEP = 16          # ticks between samples per player

# --- smoothing (owner 2026-11-23: no spikes, thin strands, stair steps or pin holes) -----------
# Every value is in world (Hammer) units, so it means the same on every map; at the usual radar
# scale of ~5 units/px, 10 units is 2 px.
#: closing radius: the nav areas of one callout meet with cracks of a few units (hull steps, stair
#: lips, areas that end 1-8 units apart); buffer(+8).buffer(-8) seals cracks up to 16 units wide
#: without bridging two rooms (a wall between two rooms is thicker than that).
CLOSE_WORLD = 8.0
#: opening radius: buffer(-8).buffer(+8) removes everything narrower than 16 units. The player
#: hull is 32 units wide, so a strip that thin is never floor a player can stand on - it is a nav
#: artefact (a ledge, a door frame, a corner spike) that only made the outline spiky.
OPEN_WORLD = 8.0
#: Douglas-Peucker per edge before rounding: 6 units (~1 px) removes the stair steps of the area grid.
SIMPLIFY_WORLD = 6.0
#: holes smaller than a 48 x 48 pillar are noise at radar scale (~10 x 10 px) and are filled.
MIN_HOLE_WORLD = 48.0 * 48.0
#: detached pieces smaller than 40 x 40 (one crouch spot) are dropped.
MIN_PART_WORLD = 40.0 * 40.0
#: Chaikin corner cutting: 2 passes, each cut 25% of an edge but never more than 8 units, so a
#: corner gets a small round and a long wall stays straight.
CHAIKIN_PASSES = 2
CHAIKIN_MAX_CUT_WORLD = 8.0
#: after Chaikin: 3 units (0.6 px) removes the extra points of nearly straight runs only.
POST_SIMPLIFY_WORLD = 3.0
#: no corner of the output may be sharper than this (owner: "no spikes"); see drop_spikes.
MIN_CORNER_DEG = 20.0
#: a needle that lies along a neighbour's edge is cut from its own ring when its triangle is at
#: most 3 px^2 - the gap / overlap that leaves is far below anything visible (tests: epsilon).
SLIVER_AREA_PX = 3.0
#: seams: a gap piece within this distance of two zones is a seam left by the smoothing.
SEAM_TOUCH_WORLD = 0.5
#: --style grid (Leetify-like blocks): cell size and the walkable share a cell needs to count.
#: 48 units = 1.5 player hulls (~10 px at scale 5): coarse enough to read as blocks, fine enough
#: that a corridor still gets its own cells.
GRID_WORLD = 48.0
#: a cell with less than 20% walkable surface (a wall corner, a ledge) stays empty.
GRID_MIN_FILL = 0.20
#: straightening, in cells: teeth / notches up to 2 cells wide go, a shared boundary that wanders
#: by at most 2 cells becomes one straight grid line.
GRID_TOOTH_CELLS = 2
GRID_STEP_CELLS = 2
#: a callout that keeps under half of the cells it would fill on its own lies under another floor
#: and gets an overlay (its own blocks, drawn dashed on top by the page).
GRID_STACKED_KEEP = 0.5
#: label anchor: pole of inaccessibility (shapely polylabel), precise to 2 units.
POLE_TOLERANCE_WORLD = 2.0


# --------------------------------------------------------------------------- demos
def open_demo(path: Path):
    if path.suffix.lower() == ".dem":
        return path, lambda: None
    opener = {".bz2": bz2.open, ".gz": gzip.open}.get(path.suffix.lower())
    if opener is None:
        raise SystemExit(f"{path.name}: unsupported compression")
    tmp = tempfile.NamedTemporaryFile(suffix=".dem", delete=False)
    with opener(path, "rb") as source:
        while chunk := source.read(1 << 22):
            tmp.write(chunk)
    tmp.close()
    return Path(tmp.name), lambda: Path(tmp.name).unlink(missing_ok=True)


def vote_from_demo(map_name: str, demo: Path, nav, votes: dict[int, Counter]) -> tuple[str, int]:
    """Sample one demo: (map in header, number of sampled frames)."""
    from demoparser2 import DemoParser

    path, cleanup = open_demo(demo)
    try:
        parser = DemoParser(str(path))
        header = parser.parse_header()
        if header["map_name"] != map_name:
            return header["map_name"], 0
        max_tick = int(parser.parse_event("round_end")["tick"].max())
        ticks = parser.parse_ticks(["X", "Y", "Z", "last_place_name"],
                                   ticks=list(range(0, max_tick, SAMPLE_STEP)))
    finally:
        cleanup()
    frames = 0
    for x, y, z, place in zip(ticks["X"].to_numpy(), ticks["Y"].to_numpy(),
                              ticks["Z"].to_numpy(), ticks["last_place_name"].to_list()):
        if place is None or x != x or y != y or z != z:
            continue
        area = nav.find_area((float(x), float(y), float(z)))
        if area is None:
            continue
        votes[area][place] += 1
        frames += 1
    return map_name, frames


def collect_votes(map_name: str, nav, demos: list[Path], salt: str) -> dict[int, Counter]:
    """Votes per nav area, cached under data/zones/votes so a rebuild does not re-parse demos."""
    VOTES.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(("|".join(sorted(d.name for d in demos)) + salt).encode()).hexdigest()[:16]
    cache = VOTES / f"{map_name}-{key}.json"
    if cache.is_file():
        raw = json.loads(cache.read_text(encoding="utf-8"))
        return {int(area): Counter(places) for area, places in raw["votes"].items()}
    votes: dict[int, Counter] = defaultdict(Counter)
    used: list[str] = []
    for demo in demos:
        header_map, frames = vote_from_demo(map_name, demo, nav, votes)
        if frames:
            used.append(f"{demo.name}: {frames} frames")
            print(f"  {demo.name}: {frames} frames")
        else:
            print(f"  skip {demo.name}: header says {header_map} / no frames")
    cache.write_text(json.dumps({"map": map_name, "demos": used,
                                 "votes": {str(k): dict(v) for k, v in votes.items()}},
                                indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return votes


# --------------------------------------------------------------------------- zones
def assign_places(nav, votes: dict[int, Counter]) -> dict[int, str]:
    """Area -> place: the majority vote, then a bounded flood fill for unvisited areas.

    Pass 1 only fills an area when **all** of its labelled neighbours agree (safe). On a zone border
    that never happens, so pass 2 adopts the majority of the labelled neighbours (>= 60%) for the
    areas still free - otherwise those border slivers would leave visible holes between zones. An
    area with no labelled neighbour at all stays unassigned and is simply not drawn.
    """
    places: dict[int, str] = {}
    for area, counter in votes.items():
        place, count = counter.most_common(1)[0]
        total = sum(counter.values())
        if count / max(1, total) >= 0.5:
            places[area] = place
    neighbours = {area: nav.neighbors(area) for area in nav.areas["area_id"].to_list()}
    for strict in [True] + [False] * 6:
        additions: dict[int, str] = {}
        for area, near in neighbours.items():
            if area in places:
                continue
            labels = Counter(places[other] for other in near if other in places)
            if not labels:
                continue
            place, count = labels.most_common(1)[0]
            share = count / sum(labels.values())
            if (strict and len(labels) == 1) or (not strict and share >= 0.6):
                additions[area] = place
        if not additions:
            break
        places.update(additions)
    return places


def build_map(map_name: str, demos: list[str], verbose: bool = True,
              style: str = "grid") -> dict | None:
    from awpy import NavMesh
    from shapely.geometry import Polygon, box
    from shapely.ops import polylabel, unary_union

    index = json.loads((RADAR / "maps.json").read_text(encoding="utf-8"))["maps"]
    entry = index.get(map_name)
    if entry is None:
        print(f"{map_name}: no radar, skipping")
        return None
    paths = [ROOT / demo for demo in demos if (ROOT / demo).is_file()]
    if not paths:
        print(f"{map_name}: no demo on this machine, skipping")
        return None
    nav = NavMesh(map_name, version=NAV_RELEASE)
    if verbose:
        print(f"{map_name}: {len(nav)} nav areas, {len(paths)} demo(s)")
    votes = collect_votes(map_name, nav, paths, salt=f"v1-{SAMPLE_STEP}")
    places = assign_places(nav, votes)
    if not places:
        print(f"{map_name}: no places measured")
        return None

    width, height = entry["width"], entry["height"]
    # world-space box of the radar image: the zones are clipped to it, never dropped at the border
    image_box = box(entry["pos_x"], entry["pos_y"] - height * entry["scale"],
                    entry["pos_x"] + width * entry["scale"], entry["pos_y"])
    grouped: dict[str, list] = defaultdict(list)
    area_ids: dict[str, list[int]] = defaultdict(list)
    heights: dict[str, list[tuple[float, float]]] = defaultdict(list)
    skipped = 0
    for area_id, place in places.items():
        detail = nav.area(area_id)
        if detail is None or detail["hull_index"] != 0:
            skipped += 1
            continue
        ring = [(x, y) for x, y, _z in detail["corners"]]
        if len(ring) < 3:
            skipped += 1
            continue
        polygon = Polygon(ring)
        if not polygon.is_valid:
            polygon = polygon.buffer(0)
        if polygon.is_empty:
            continue
        clipped = polygon.intersection(image_box)
        if clipped.is_empty:
            continue
        grouped[place].append(clipped)
        area_ids[place].append(int(area_id))
        zs = [z for _x, _y, z in detail["corners"]]
        heights[place].append((clipped, sum(zs) / len(zs)))

    raw = {place: unary_union(polygons) for place, polygons in sorted(grouped.items())}
    # where two floors overlap on the radar, the upper one is the floor the radar image shows: every
    # nav area keeps its height so a face can be given to the callout that is on top THERE
    smooth, overlays = (grid_zones(raw, image_box, heights) if style == "grid"
                        else (smooth_zones(raw, image_box, heights), {}))
    # the point count the unsmoothed outline needs (the pre-2026-11-23 output: union simplified at
    # 3 units), so the test can show that the smoothing also made the files lighter
    unsmoothed_points = sum(
        len(part.exterior.coords) + sum(len(ring.coords) for ring in part.interiors)
        for shape in raw.values()
        for part in _parts(shape.simplify(3.0, preserve_topology=True))
        if part.area >= 100.0)
    out_places: dict[str, dict] = {}

    def project(coords):
        # world -> 0..1 of the image, y down, the radar's own projection
        return [[round((x - entry["pos_x"]) / entry["scale"] / width, 5),
                 round((entry["pos_y"] - y) / entry["scale"] / height, 5)]
                for x, y in coords]

    projected: dict[str, list[dict]] = {}
    for place in sorted(smooth):
        parts = [part for part in _parts(smooth[place]) if not part.is_empty]
        if parts:
            projected[place] = [{"outer": project(part.exterior.coords),
                                 "holes": [project(ring.coords) for ring in part.interiors]}
                                for part in parts]
    # needles left where smoothed edges were noded together: removed from every ring at once
    all_rings = [ring for entries in projected.values() for entry in entries
                 for ring in [entry["outer"], *entry["holes"]]]
    spikes = 0
    for _ in range(3):                   # a cut sliver can leave a new needle next to it
        found = drop_spikes(all_rings, sliver_area=SLIVER_AREA_PX / (width * height),
                            pixel=1.0 / max(width, height))
        spikes += found
        if not found:
            break
    if verbose and spikes:
        print(f"{map_name}: {spikes} needle corners fixed")
    for place, entries in projected.items():
        # a ring that collapsed to < 3 distinct points (or a sliver hole) is not a shape
        projected[place] = [{"outer": entry["outer"],
                             "holes": [hole for hole in entry["holes"] if len(hole) >= 5]}
                            for entry in entries if len(entry["outer"]) >= 4]

    for place in sorted(projected):
        parts = [part for part in _parts(smooth[place]) if not part.is_empty]
        entries = projected[place]
        biggest = max(parts, key=lambda part: part.area)
        pole = polylabel(biggest, tolerance=POLE_TOLERANCE_WORLD)
        if not biggest.contains(pole):
            pole = biggest.representative_point()
        anchor = project([(pole.x, pole.y)])[0]
        out_places[place] = {
            "polygons": entries,
            # the label sits at the pole of inaccessibility: the deepest point of the zone
            "label": anchor,
            "centroid": anchor,
            "areas": len(area_ids[place]),
            "area_ids": sorted(area_ids[place]),
        }
    for place, shape in sorted(overlays.items()):
        pole = polylabel(shape, tolerance=POLE_TOLERANCE_WORLD)
        if not shape.contains(pole):
            pole = shape.representative_point()
        overlay = {
            "polygons": [{"outer": project(shape.exterior.coords), "holes": []}],
            "label": project([(pole.x, pole.y)])[0],
        }
        if place in out_places:
            out_places[place]["overlay"] = overlay
        else:
            # entirely under another floor: the overlay is the only shape it has
            out_places[place] = {"polygons": [], "label": overlay["label"],
                                 "centroid": overlay["label"], "areas": len(area_ids[place]),
                                 "area_ids": sorted(area_ids[place]), "overlay": overlay}

    payload = {
        "map": map_name,
        "source": {
            "built_by": "scripts/build_zones.py",
            "geometry": f"awpy NavMesh (awpy-data release {NAV_RELEASE}, .nav version 36, hull 0)",
            "places": "measured from demo frames: last_place_name x NavMesh.find_area",
            "style": style,
            "grid_world_units": GRID_WORLD if style == "grid" else None,
            "smoothing_world_units": {
                "close": CLOSE_WORLD, "open": OPEN_WORLD, "simplify": SIMPLIFY_WORLD,
                "min_hole_area": MIN_HOLE_WORLD, "min_part_area": MIN_PART_WORLD,
                "chaikin_passes": CHAIKIN_PASSES, "chaikin_max_cut": CHAIKIN_MAX_CUT_WORLD,
            },
            "sample_step_ticks": SAMPLE_STEP,
        },
        "projection": {key: entry[key] for key in ("pos_x", "pos_y", "scale", "width", "height")},
        "stats": {
            "points": sum(len(entry["outer"]) + sum(len(hole) for hole in entry["holes"])
                          for zone in out_places.values() for entry in zone["polygons"]),
            "points_unsmoothed": unsmoothed_points,
        },
        "places": out_places,
        "skipped_areas": skipped,
        "occupied_note": "callouts with no measured area are absent, so they are never drawn",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{map_name}.json"
    target.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    size = target.stat().st_size
    print(f"{map_name}: {len(out_places)} callouts, {len(places)} labelled areas, "
          f"{size // 1024} KiB -> {target.relative_to(ROOT)}")
    return payload


# --------------------------------------------------------------------------- smoothing
def _parts(geometry) -> list:
    """Every Polygon inside a geometry (Polygon / MultiPolygon / GeometryCollection)."""
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [geometry]
    out = []
    for part in getattr(geometry, "geoms", []):
        out.extend(_parts(part))
    return out


def _polygons_only(geometry):
    from shapely.geometry import MultiPolygon

    parts = [part for part in _parts(geometry) if part.area > 1e-6]
    if not parts:
        return MultiPolygon()
    return parts[0] if len(parts) == 1 else MultiPolygon(parts)


def chaikin_ring(coords, passes: int = CHAIKIN_PASSES,
                 max_cut: float = CHAIKIN_MAX_CUT_WORLD) -> list[tuple[float, float]]:
    """Closed-ring Chaikin corner cutting, the cut capped in world units (long walls stay)."""
    import math

    ring = [tuple(point) for point in coords]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    for _ in range(passes):
        if len(ring) < 3:
            break
        out = []
        for index, (ax, ay) in enumerate(ring):
            bx, by = ring[(index + 1) % len(ring)]
            length = math.hypot(bx - ax, by - ay)
            if length <= 1e-9:
                continue
            cut = min(0.25, max_cut / length)
            out.append((ax + (bx - ax) * cut, ay + (by - ay) * cut))
            out.append((bx - (bx - ax) * cut, by - (by - ay) * cut))
        ring = out
    return ring + ring[:1]


def smooth_one(geometry, image_box):
    """One callout: close -> open -> simplify -> drop small holes / pieces -> Chaikin."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    from shapely.validation import make_valid

    mitre = {"join_style": "mitre", "mitre_limit": 2.0}
    shape = geometry.buffer(CLOSE_WORLD, **mitre).buffer(-CLOSE_WORLD, **mitre)
    shape = shape.buffer(-OPEN_WORLD, **mitre).buffer(OPEN_WORLD, **mitre)
    shape = shape.intersection(image_box)
    shape = shape.simplify(SIMPLIFY_WORLD, preserve_topology=True)
    parts = []
    for part in _parts(shape):
        if part.area < MIN_PART_WORLD:
            continue
        holes = [ring for ring in part.interiors if Polygon(ring).area >= MIN_HOLE_WORLD]
        rounded = Polygon(chaikin_ring(part.exterior.coords),
                          [chaikin_ring(ring.coords) for ring in holes])
        if not rounded.is_valid:
            rounded = make_valid(rounded)
        parts.extend(piece for piece in _parts(rounded) if piece.area >= MIN_PART_WORLD)
    return _polygons_only(unary_union(parts)) if parts else _polygons_only(None)


def chaikin_line(coords, passes: int = CHAIKIN_PASSES,
                 max_cut: float = CHAIKIN_MAX_CUT_WORLD) -> list[tuple[float, float]]:
    """Open-polyline Chaikin: the two end points (junctions of the coverage) never move."""
    import math

    line = [tuple(point) for point in coords]
    for _ in range(passes):
        if len(line) < 3:
            break
        out = [line[0]]
        last = len(line) - 2
        for index in range(len(line) - 1):
            (ax, ay), (bx, by) = line[index], line[index + 1]
            length = math.hypot(bx - ax, by - ay)
            if length <= 1e-9:
                continue
            cut = min(0.25, max_cut / length)
            if index > 0:
                out.append((ax + (bx - ax) * cut, ay + (by - ay) * cut))
            if index < last:
                out.append((bx - (bx - ax) * cut, by - (by - ay) * cut))
        out.append(line[-1])
        line = out
    return line


def _smooth_domain(walkable, image_box):
    """The walkable outline once, for every zone together: close -> open -> holes / pieces."""
    from shapely.geometry import Polygon

    mitre = {"join_style": "mitre", "mitre_limit": 2.0}
    shape = walkable.buffer(CLOSE_WORLD, **mitre).buffer(-CLOSE_WORLD, **mitre)
    shape = shape.buffer(-OPEN_WORLD, **mitre).buffer(OPEN_WORLD, **mitre)
    shape = shape.intersection(image_box)
    parts = []
    for part in _parts(shape):
        if part.area < MIN_PART_WORLD:
            continue
        holes = [ring for ring in part.interiors if Polygon(ring).area >= MIN_HOLE_WORLD]
        parts.append(Polygon(part.exterior.coords, [ring.coords for ring in holes]))
    from shapely.ops import unary_union

    return _polygons_only(unary_union(parts)) if parts else _polygons_only(None)


def _longest_border(piece, zones: dict, exclude: str | None = None) -> str | None:
    """The zone sharing the longest border with `piece` (ties: name order); else the nearest."""
    best = None
    for name in sorted(zones):
        shape = zones[name]
        if name == exclude or shape.is_empty or shape.distance(piece) > SEAM_TOUCH_WORLD:
            continue
        shared = piece.boundary.intersection(shape.buffer(SEAM_TOUCH_WORLD)).length
        if shared > 0 and (best is None or shared > best[0]):
            best = (shared, name)
    if best is not None:
        return best[1]
    near = [(zones[name].distance(piece), name) for name in sorted(zones)
            if name != exclude and not zones[name].is_empty]
    return min(near)[1] if near else None


def _local_height(heights: dict | None, name: str, face) -> float:
    """Area-weighted floor height of `name`'s nav areas under `face` (-inf when none touch it)."""
    total = weight = 0.0
    for polygon, height in (heights or {}).get(name, []):
        if not polygon.intersects(face):
            continue
        overlap = polygon.intersection(face).area
        total += height * overlap
        weight += overlap
    return total / weight if weight > 0 else float("-inf")


def smooth_zones(raw: dict, image_box, heights: dict | None = None) -> dict:
    """Smooth the callouts as ONE coverage, so neighbours can never overlap or leave a gap.

    1. Domain: the walkable outline of all callouts together, closed (cracks), opened (spikes and
       strands narrower than 2 x OPEN_WORLD), small holes filled, small pieces dropped.
    2. Assignment: every callout keeps its own nav areas after an opening (its spikes go away);
       whatever of the domain is left goes to the callout sharing its longest border, and a
       callout piece smaller than MIN_PART_WORLD goes to its neighbour the same way.
    3. Stacked floors: where two callouts overlap on the radar (one above the other), the face goes
       to the callout whose nav areas under that face are higher - the floor the radar draws.
    4. Edges: every boundary of the coverage is split into arcs between junctions; each arc is
       simplified and Chaikin-rounded ONCE with its end points fixed, and the arcs are polygonized
       back into faces. Two neighbours therefore share the very same smoothed edge.
    """
    from shapely.ops import linemerge, polygonize, unary_union

    names = sorted(raw)
    mitre = {"join_style": "mitre", "mitre_limit": 2.0}
    walkable = unary_union(list(raw.values())).intersection(image_box)
    domain = _smooth_domain(walkable, image_box)

    zones = {}
    for name in names:
        opened = raw[name].buffer(-OPEN_WORLD, **mitre).buffer(OPEN_WORLD, **mitre)
        zones[name] = _polygons_only(opened.intersection(raw[name]).intersection(domain))
    covered = unary_union([shape for shape in zones.values() if not shape.is_empty])
    leftovers = sorted(_parts(domain.difference(covered)), key=lambda p: (-p.area, p.wkt[:80]))
    for piece in leftovers:
        if piece.area <= 1e-6:
            continue
        owner = _longest_border(piece, zones)
        if owner is not None:
            zones[owner] = _polygons_only(unary_union([zones[owner], piece]))
    for name in names:
        for part in sorted(_parts(zones[name]), key=lambda p: p.area):
            if part.area >= MIN_PART_WORLD or len(_parts(zones[name])) <= 1:
                continue
            owner = _longest_border(part, zones, exclude=name)
            if owner is None:
                continue
            zones[name] = _polygons_only(zones[name].difference(part))
            zones[owner] = _polygons_only(unary_union([zones[owner], part]))

    # 3. one smoothing per shared edge
    edges = unary_union([shape.boundary for shape in zones.values() if not shape.is_empty])
    merged = linemerge(edges)
    lines = list(getattr(merged, "geoms", [merged]))
    from shapely.geometry import LineString

    smoothed = []
    for line in lines:
        simple = line.simplify(SIMPLIFY_WORLD, preserve_topology=False)
        coords = list(simple.coords)
        if line.is_ring and len(coords) >= 4:
            coords = chaikin_ring(coords)
        else:
            coords = chaikin_line(coords)
        if len(coords) >= 2:
            # Chaikin doubles the points per pass: a light simplify keeps the curve, drops the rest
            coords = list(LineString(coords).simplify(POST_SIMPLIFY_WORLD,
                                                      preserve_topology=False).coords)
            smoothed.append(coords)
    from shapely.geometry import LineString

    noded = unary_union([LineString(coords) for coords in smoothed])
    faces = list(polygonize(noded))
    out: dict[str, list] = {name: [] for name in names}
    for face in faces:
        point = face.representative_point()
        # two floors stacked on the radar (raw callouts overlap in 2D): the upper floor wins
        inside = [name for name in names if zones[name].contains(point)]
        owner = (max(inside, key=lambda n: (_local_height(heights, n, face), -names.index(n)))
                 if len(inside) > 1 else (inside[0] if inside else None))
        if owner is None:
            hits = [(zones[name].intersection(face).area, name) for name in names
                    if not zones[name].is_empty]
            area, owner = max(hits) if hits else (0.0, None)
            if owner is None or area < face.area * 0.5:
                continue                 # a hole of the domain, or outside it
        out[owner].append(face)
    return {name: _polygons_only(unary_union(faces)) for name, faces in out.items() if faces}


def _angle(a, b, c) -> float:
    import math

    v1 = (a[0] - b[0], a[1] - b[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    l1, l2 = math.hypot(*v1), math.hypot(*v2)
    if l1 < 1e-12 or l2 < 1e-12:
        return 180.0                     # a repeated point is not a corner
    cos = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
    return math.degrees(math.acos(cos))


def drop_spikes(rings: list[list[list[float]]], limit: float = MIN_CORNER_DEG,
                sliver_area: float = 0.0, pixel: float = 0.0) -> int:
    """Remove needle corners (< `limit` degrees) from closed rings, IN PLACE, keeping the
    coverage exact. -> vertices fixed.

    - A vertex whose every ring has the same two neighbours (an outline vertex, or a seam vertex
      shared by two zones) is dropped from all of them together, so a shared edge stays shared.
    - A junction of 3+ zones cannot be dropped without opening a gap: the point is MOVED towards
      the midpoint of the needle's neighbours until the corner opens, and because every ring holds
      the same point it moves in all of them at once (no gap, no overlap). It only moves when no
      other ring gets a corner sharper than `limit` there.
    """
    import math

    def dedupe() -> None:
        for ring in rings:               # moved / dropped points can repeat: keep one of each
            body = [p for index, p in enumerate(ring[:-1]) if index == 0 or p != ring[index - 1]]
            if len(body) > 1 and body[-1] == body[0]:
                body.pop()
            # a spur x -> b -> x (out and straight back) is a zero-width needle: fold it away
            changed = True
            while changed and len(body) > 4:
                changed = False
                for index in range(len(body)):
                    if body[index - 1] == body[(index + 1) % len(body)]:
                        drop_at = sorted({index, (index + 1) % len(body)}, reverse=True)
                        for at in drop_at:
                            body.pop(at)
                        changed = True
                        break
            ring[:] = body + body[:1]

    fixed = 0
    for _ in range(12):
        dedupe()
        uses: dict[tuple, list] = {}
        for ring in rings:
            body = ring[:-1]
            for index, point in enumerate(body):
                prev = tuple(body[index - 1])
                nxt = tuple(body[(index + 1) % len(body)])
                uses.setdefault(tuple(point), []).append((ring, frozenset((prev, nxt)), prev, nxt))
        drop, move = set(), {}
        for point, refs in uses.items():
            if any(len(ring) <= 5 for ring, *_ in refs):
                continue
            sharp = [(prev, nxt) for _, _, prev, nxt in refs if _angle(prev, point, nxt) < limit]
            if not sharp:
                continue
            if len({pair for _, pair, _, _ in refs}) == 1:
                drop.add(point)
                continue
            done = False
            for prev, nxt in sharp:
                mid = ((prev[0] + nxt[0]) / 2, (prev[1] + nxt[1]) / 2)
                for step in (0.25, 0.5, 0.75, 1.0):
                    cand = (round(point[0] + (mid[0] - point[0]) * step, 5),
                            round(point[1] + (mid[1] - point[1]) * step, 5))
                    if cand in uses:
                        continue
                    if all(_angle(p0, cand, p1) >= limit for _, _, p0, p1 in refs):
                        move[point] = cand
                        done = True
                        break
                if done:
                    break
            if not done and pixel > 0:
                # a nudge of 0.5-2 px in any of 8 directions, again for every ring at once
                for radius in (0.5, 1.0, 1.5, 2.0):
                    for k in range(8):
                        angle = k * math.pi / 4
                        cand = (round(point[0] + math.cos(angle) * radius * pixel, 5),
                                round(point[1] + math.sin(angle) * radius * pixel, 5))
                        if cand in uses:
                            continue
                        if all(_angle(p0, cand, p1) >= limit for _, _, p0, p1 in refs):
                            move[point] = cand
                            done = True
                            break
                    if done:
                        break
        if not drop and not move:
            break
        for ring in rings:
            body = [list(move.get(tuple(p), tuple(p))) for p in ring[:-1] if tuple(p) not in drop]
            if len(body) >= 3:
                ring[:] = body + [body[0]]
        fixed += len(drop) + len(move)
    dedupe()
    # last resort: a needle that runs along a neighbour's edge (it can neither be dropped nor
    # moved for every ring) is cut from its own ring when its triangle is a sliver (<= sliver_area)
    for ring in rings:
        body = ring[:-1]
        index = 0
        while index < len(body) and len(body) > 4:
            a, b, c = tuple(body[index - 1]), tuple(body[index]), tuple(body[(index + 1) % len(body)])
            twice = abs((a[0] - b[0]) * (c[1] - b[1]) - (c[0] - b[0]) * (a[1] - b[1]))
            if _angle(a, b, c) < limit and twice / 2 <= sliver_area:
                body.pop(index)
                fixed += 1
                index = max(0, index - 1)
                continue
            index += 1
        ring[:] = body + body[:1]
    return fixed


# --------------------------------------------------------------------------- grid style
def _straighten(owner: dict, names: list[str], rows: tuple[int, int],
                cols: tuple[int, int]) -> dict:
    """Big calm blocks out of the raw cell map (owner 2026-11-23: "jigsaw edges"). In cell units:

    1. teeth and notches: per callout an opening then a closing with a 3x3 block, i.e. a tooth or a
       notch up to GRID_TOOTH_CELLS (2) cells wide goes. A callout that would lose more than 40% of
       its cells (a corridor two cells wide) keeps its cells - it must not vanish;
    2. staircases: where two callouts (or a callout and the empty outside) meet along a boundary
       that wanders by at most GRID_STEP_CELLS (2) cells, the boundary becomes ONE straight grid
       line - at the median between two callouts, at the outer step against the outside (a block
       never shrinks off the floor, it may cover a wall) - rows for a vertical boundary, columns
       for a horizontal one.
    Everything happens on one label grid, so neighbours still meet exactly (no overlap, no gap).
    """
    import numpy as np
    from scipy import ndimage

    r0, r1 = rows
    c0, c1 = cols
    index = {name: i for i, name in enumerate(names)}
    grid = np.full((r1 - r0, c1 - c0), -1, dtype=int)
    for (row, col), name in owner.items():
        grid[row - r0, col - c0] = index[name]
    block = np.ones((GRID_TOOTH_CELLS + 1, GRID_TOOTH_CELLS + 1), dtype=bool)

    # 1. teeth / notches
    opened = {}
    for k in range(len(names)):
        mask = grid == k
        if not mask.any():
            continue
        cleaned = ndimage.binary_opening(mask, structure=block)
        opened[k] = cleaned if cleaned.sum() >= 0.6 * mask.sum() else mask
    base = np.full_like(grid, -1)
    for k, mask in opened.items():
        base[mask] = k
    closed = {k: ndimage.binary_closing(mask, structure=block, iterations=1) & ~mask
              for k, mask in opened.items()}
    result = base.copy()
    free = np.argwhere(base < 0)
    for row, col in free:
        claims = [k for k, add in closed.items() if add[row, col]]
        if not claims and grid[row, col] >= 0:
            # a removed tooth: the neighbour around it takes it, else it stays where it was
            window = base[max(0, row - 1):row + 2, max(0, col - 1):col + 2]
            around = [int(v) for v in window.ravel() if v >= 0]
            claims = [max(set(around), key=lambda v: (around.count(v), -v))] if around \
                else [int(grid[row, col])]
        if claims:
            window = base[max(0, row - 1):row + 2, max(0, col - 1):col + 2]
            result[row, col] = max(claims, key=lambda k: (int((window == k).sum()), -k))

    # 2. shared staircases -> straight lines (both orientations)
    def straighten(lab: np.ndarray) -> np.ndarray:
        out = lab.copy()
        height, width = out.shape
        runs: dict[tuple[int, int], list[tuple[int, int]]] = {}
        for row in range(height):
            for col in range(1, width):
                a, b = int(out[row, col - 1]), int(out[row, col])
                # zone | zone and zone | empty (the outline) are both straightened
                if a != b and (a >= 0 or b >= 0):
                    runs.setdefault((a, b), []).append((row, col))
        for (a, b), points in runs.items():
            points.sort()
            group: list[tuple[int, int]] = []

            def flush(group=group, a=a, b=b):
                if len(group) >= 2:
                    cols_at = [c for _r, c in group]
                    if b < 0:                 # zone | outside: the zone grows to the outer step
                        target = max(cols_at)
                    elif a < 0:               # outside | zone: same, mirrored
                        target = min(cols_at)
                    else:                     # zone | zone: the median, one straight seam
                        target = int(round(float(np.median(cols_at))))
                    for row, col in group:
                        if col < target:          # b reaches too far left: those cells become a
                            span = out[row, col:target]
                            if (span == b).all():
                                out[row, col:target] = a
                        elif col > target:        # a reaches too far right: those cells become b
                            span = out[row, target:col]
                            if (span == a).all():
                                out[row, target:col] = b
                group.clear()

            for row, col in points:
                if group and (row != group[-1][0] + 1
                              or max(c for _r, c in group + [(row, col)])
                              - min(c for _r, c in group + [(row, col)]) > GRID_STEP_CELLS):
                    flush()
                group.append((row, col))
            flush()
        return out

    result = straighten(result)
    result = straighten(result.T).T
    out = {}
    for (row, col), value in np.ndenumerate(result):
        if value >= 0:
            out[(row + r0, col + c0)] = names[int(value)]
    return out


def grid_zones(raw: dict, image_box, heights: dict) -> tuple[dict, dict]:
    """Leetify-style blocks: one orthogonal shape per callout on a coarse grid.

    Every GRID_WORLD x GRID_WORLD cell (aligned to the radar image's top-left corner) belongs to the
    callout with the most nav-area surface in it; a cell with less walkable surface than
    GRID_MIN_FILL of the cell is empty. Edges follow the grid lines, so neighbours meet exactly and
    a block may cover a wall - the shape is a reading aid, not a floor plan. Then:
    - one shape per callout: every block but the biggest goes to the neighbour sharing the most
      cell edges with it (or becomes empty when it touches no callout);
    - no holes: an empty cell enclosed by one callout is filled by it.
    -> (shapes, overlays): overlays are the own blocks of callouts that lie under another floor.
    """
    import math
    from collections import Counter, deque

    import numpy as np
    import shapely
    from shapely.geometry import box
    from shapely.ops import unary_union

    names = sorted(raw)
    minx, _miny, _maxx, maxy = image_box.bounds
    walk = unary_union(list(raw.values()))
    wx0, wy0, wx1, wy1 = walk.bounds
    col0 = int(math.floor((wx0 - minx) / GRID_WORLD))
    col1 = int(math.ceil((wx1 - minx) / GRID_WORLD))
    row0 = int(math.floor((maxy - wy1) / GRID_WORLD))
    row1 = int(math.ceil((maxy - wy0) / GRID_WORLD))

    polys, owners, zs = [], [], []
    for name in names:
        for polygon, height in heights.get(name, []):
            polys.append(polygon)
            owners.append(name)
            zs.append(height)
    tree = shapely.STRtree(polys)
    polys_arr = np.array(polys, dtype=object)

    def cell_box(row: int, col: int):
        x = minx + col * GRID_WORLD
        y = maxy - row * GRID_WORLD
        return box(x, y - GRID_WORLD, x + GRID_WORLD, y)

    cell_area = GRID_WORLD * GRID_WORLD
    owner: dict[tuple[int, int], str] = {}
    alone: dict[str, set[tuple[int, int]]] = {}     # cells each callout would fill on its own
    for row in range(row0, row1):
        for col in range(col0, col1):
            cell = cell_box(row, col)
            hits = tree.query(cell, predicate="intersects")
            if not len(hits):
                continue
            pieces = shapely.intersection(polys_arr[hits], cell)
            areas = shapely.area(pieces)
            if shapely.area(shapely.union_all(pieces)) < GRID_MIN_FILL * cell_area:
                continue
            score: dict[str, list[float]] = {}
            for index, area in zip(hits, areas):
                if area <= 0:
                    continue
                entry = score.setdefault(owners[index], [0.0, 0.0])
                entry[0] += area
                entry[1] += area * zs[index]
            if not score:
                continue
            for name_here, (area_here, _z) in score.items():
                if area_here >= GRID_MIN_FILL * cell_area:
                    alone.setdefault(name_here, set()).add((row, col))
            # most surface; a tie goes to the upper floor (the one the radar draws), then the name
            owner[(row, col)] = max(score, key=lambda n: (round(score[n][0], 3),
                                                          score[n][1] / score[n][0], n))

    owner = _straighten(owner, names, (row0, row1), (col0, col1))

    steps = ((1, 0), (-1, 0), (0, 1), (0, -1))

    def components(name: str) -> list[list[tuple[int, int]]]:
        cells = {cell for cell, who in owner.items() if who == name}
        out = []
        while cells:
            start = cells.pop()
            block, queue = [start], deque([start])
            while queue:
                r, c = queue.popleft()
                for dr, dc in steps:
                    nxt = (r + dr, c + dc)
                    if nxt in cells:
                        cells.remove(nxt)
                        block.append(nxt)
                        queue.append(nxt)
            out.append(sorted(block))
        return sorted(out, key=lambda block: (-len(block), block[0]))

    # one shape per callout: stray blocks join the neighbour they share the most edges with
    for _ in range(6):
        changed = False
        for name in names:
            for block in components(name)[1:]:
                votes = Counter(owner.get((r + dr, c + dc)) for r, c in block for dr, dc in steps)
                votes.pop(name, None)
                votes.pop(None, None)
                new = max(votes, key=lambda n: (votes[n], n)) if votes else None
                for cell in block:
                    if new is None:
                        owner.pop(cell, None)
                    else:
                        owner[cell] = new
                changed = True
        if not changed:
            break

    # no holes: empty cells enclosed by a single callout are filled by it
    empty_seen: set[tuple[int, int]] = set()
    for row in range(row0, row1):
        for col in range(col0, col1):
            if (row, col) in owner or (row, col) in empty_seen:
                continue
            region, queue, around, open_edge = [(row, col)], deque([(row, col)]), set(), False
            empty_seen.add((row, col))
            while queue:
                r, c = queue.popleft()
                for dr, dc in steps:
                    nxt = (r + dr, c + dc)
                    if not (row0 <= nxt[0] < row1 and col0 <= nxt[1] < col1):
                        open_edge = True
                        continue
                    if nxt in owner:
                        around.add(owner[nxt])
                    elif nxt not in empty_seen:
                        empty_seen.add(nxt)
                        region.append(nxt)
                        queue.append(nxt)
            if not open_edge and len(around) == 1:
                fill = around.pop()
                for cell in region:
                    owner[cell] = fill

    out = {}
    for name in names:
        cells = [cell for cell, who in owner.items() if who == name]
        if not cells:
            continue
        shape = unary_union([cell_box(r, c) for r, c in cells]).simplify(0.0)
        out[name] = _polygons_only(shape)

    # stacked floors (owner: a lower callout with events must stay visible and clickable): a
    # callout that kept less than GRID_STACKED_KEEP of the cells it fills on its own lies under
    # another floor; its own blocks are returned as an overlay the page draws on top, dashed
    from shapely.geometry import Polygon

    overlays = {}
    for name in names:
        own = alone.get(name) or set()
        kept = sum(1 for who in owner.values() if who == name)
        if len(own) < 2 or kept >= GRID_STACKED_KEEP * len(own):
            continue
        blocks = _parts(unary_union([cell_box(r, c) for r, c in own]).simplify(0.0))
        biggest = max(blocks, key=lambda part: part.area)
        overlays[name] = Polygon(biggest.exterior.coords).simplify(0.0)
    return out, overlays


# --------------------------------------------------------------------------- check
def check() -> int:
    problems: list[str] = []
    files = sorted(OUT.glob("*.json"))
    if not files:
        problems.append("no zone files")
    index = json.loads((RADAR / "maps.json").read_text(encoding="utf-8"))["maps"]
    for path in files:
        payload = json.loads(path.read_text(encoding="utf-8"))
        map_name = payload["map"]
        if map_name not in index:
            problems.append(f"{map_name}: no radar entry")
            continue
        entry = index[map_name]
        projection = payload["projection"]
        for key in ("pos_x", "pos_y", "scale", "width", "height"):
            if abs(float(projection[key]) - float(entry[key])) > 1e-6:
                problems.append(f"{map_name}: projection.{key} does not match the radar index")
        for place, zone in payload["places"].items():
            if not zone["polygons"] and not zone.get("overlay"):
                problems.append(f"{map_name}/{place}: no polygon")
            for polygon in zone["polygons"]:
                ring = polygon["outer"]
                if len(ring) < 3:
                    problems.append(f"{map_name}/{place}: ring with {len(ring)} points")
                for x, y in ring:
                    if not (0 <= x <= 1 and 0 <= y <= 1):
                        problems.append(f"{map_name}/{place}: point outside the image ({x},{y})")
                        break
            cx, cy = zone["centroid"]
            if not (0 <= cx <= 1 and 0 <= cy <= 1):
                problems.append(f"{map_name}/{place}: centroid outside the image")
    for problem in problems:
        print(problem)
    print(f"zones: {len(files)} maps, {'OK' if not problems else f'{len(problems)} problems'}")
    return 0 if not problems else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", action="append", help="only this map (repeatable)")
    parser.add_argument("--check", action="store_true", help="verify the committed files")
    parser.add_argument("--style", choices=("grid", "smooth"), default="grid",
                        help="Leetify-like grid blocks (default) or smooth outlines")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    wanted = args.map or list(DEMOS)
    built = 0
    for map_name in wanted:
        if build_map(map_name, DEMOS.get(map_name, []), style=args.style) is not None:
            built += 1
    print(f"built {built} zone file(s)")
    return 0 if built else 1


if __name__ == "__main__":
    raise SystemExit(main())
