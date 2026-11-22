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
SIMPLIFY_WORLD = 3.0      # Douglas-Peucker tolerance, Hammer units (~0.6 px at scale 5)
MIN_AREA_WORLD = 100.0    # drop slivers smaller than ~10x10 Hammer units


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


def build_map(map_name: str, demos: list[str], verbose: bool = True) -> dict | None:
    from awpy import NavMesh
    from shapely.geometry import Polygon, box
    from shapely.ops import unary_union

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

    tolerance = SIMPLIFY_WORLD
    out_places: dict[str, dict] = {}
    for place, polygons in sorted(grouped.items()):
        merged = unary_union(polygons)
        if merged.is_empty:
            continue
        simplified = merged.simplify(tolerance, preserve_topology=True)
        parts = [simplified] if simplified.geom_type == "Polygon" else list(simplified.geoms)
        entries = []
        for part in parts:
            if part.is_empty or part.area < MIN_AREA_WORLD:
                continue
            # world -> 0..1 of the image, y down, the radar's own projection
            def project(coords):
                return [[round((x - entry["pos_x"]) / entry["scale"] / width, 5),
                         round((entry["pos_y"] - y) / entry["scale"] / height, 5)]
                        for x, y in coords]

            entries.append({"outer": project(part.exterior.coords),
                            "holes": [project(ring.coords) for ring in part.interiors]})
        if not entries:
            continue
        biggest = max(parts, key=lambda part: part.area)
        point = biggest.representative_point()
        out_places[place] = {
            "polygons": entries,
            "centroid": [round((point.x - entry["pos_x"]) / entry["scale"] / width, 5),
                         round((entry["pos_y"] - point.y) / entry["scale"] / height, 5)],
            "areas": len(area_ids[place]),
            "area_ids": sorted(area_ids[place]),
        }

    payload = {
        "map": map_name,
        "source": {
            "built_by": "scripts/build_zones.py",
            "geometry": f"awpy NavMesh (awpy-data release {NAV_RELEASE}, .nav version 36, hull 0)",
            "places": "measured from demo frames: last_place_name x NavMesh.find_area",
            "simplify_world_units": SIMPLIFY_WORLD,
            "sample_step_ticks": SAMPLE_STEP,
        },
        "projection": {key: entry[key] for key in ("pos_x", "pos_y", "scale", "width", "height")},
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
            if not zone["polygons"]:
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
    args = parser.parse_args(argv)
    if args.check:
        return check()
    wanted = args.map or list(DEMOS)
    built = 0
    for map_name in wanted:
        if build_map(map_name, DEMOS.get(map_name, [])) is not None:
            built += 1
    print(f"built {built} zone file(s)")
    return 0 if built else 1


if __name__ == "__main__":
    raise SystemExit(main())
