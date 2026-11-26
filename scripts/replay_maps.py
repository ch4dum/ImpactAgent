"""Build the replay / Map Zones radar index (replay-standard §8.1, §9). Not part of the runtime.

    python scripts/replay_maps.py            # web/public/radar + data/cs2-radars -> maps.json
    python scripts/replay_maps.py --check    # verify the committed index against the assets

Input (both from ONE pinned game build, see `scripts/fetch_radars.py`):

- `web/public/radar/<map>.png` (+ `<map>_lower.png`): Valve's overhead textures, native size;
- `data/cs2-radars/<map>.txt`: the game's `resource/overviews/<map>.txt` - `pos_x`, `pos_y`,
  `scale`, `verticalsections` and the loading-screen spawn / bombsite positions.

Output: `web/public/radar/maps.json` - one entry per map with the projection, the opaque content box,
the spawn / bombsite anchors and mesh anchors sampled from the nav/collision geometry. Nothing is
guessed: a map whose texture or overview is missing is simply absent and the replay says so.

Projection. The game's overview values are world units per pixel of a **1024 px** reference image.
Valve's textures are 1024 wide (so the factor is 1) and the three community maps render at their own
size through RadGen, whose `scale` is already per image pixel. Either way we store the effective
`scale` (world units per *image* pixel) so the browser can do `px = (x - pos_x) / scale` and
`py = (pos_y - y) / scale` for both the image and every overlay drawn on it.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "public" / "radar"
INFO = ROOT / "data" / "cs2-radars"
CACHE = Path.home() / ".awpy"
NAV_RELEASE = 2000940
ANCHORS_PER_MAP = 24
#: RadGen renders whose pinned PNG is smaller than the render the overview `scale` refers to.
#: de_eldorado v20: a 1024 px PNG of a 2048 px render - pos + 1024 x scale is the render's centre
#: only for 2048 px, and with that factor 90.7% of the nav-area centroids land on opaque pixels
#: (0% with the per-PNG-pixel reading). Measured 2026-11-23 with awpy nav release 2000940.
RADGEN_RENDER_PX = {"de_eldorado": 2048}
SAMPLE_STRIDE = 37          # nav corners are ordered by area; a prime stride spreads them


# --------------------------------------------------------------------------- png
def read_png(path: Path) -> tuple[int, int, np.ndarray]:
    """-> (width, height, rgba uint8[h, w, 4]); 8-bit, non-interlaced.

    Supports the colour types the map radars use: 0 grey, 2 RGB, 3 palette, 4 grey+alpha,
    6 RGBA. Raises ValueError for anything else.
    """
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path.name}: not a PNG")
    pos = 8
    width = height = bit = color = interlace = None
    palette = b""
    alpha = b""
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, _comp, _filter, interlace = struct.unpack(">IIBBBBB", payload)
        elif tag == b"PLTE":
            palette = payload
        elif tag == b"tRNS":
            alpha = payload
        elif tag == b"IDAT":
            idat += payload
        elif tag == b"IEND":
            break
    if not width or bit != 8 or interlace != 0:
        raise ValueError(f"{path.name}: unsupported PNG (bit {bit}, interlace {interlace})")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if channels is None:
        raise ValueError(f"{path.name}: unsupported colour type {color}")
    raw = zlib.decompress(idat)
    stride = width * channels
    out = np.empty((height, stride), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.uint8)
    at = 0
    for y in range(height):
        kind = raw[at]
        line = np.frombuffer(raw, dtype=np.uint8, count=stride, offset=at + 1).astype(np.int16)
        at += stride + 1
        if kind == 0:
            cur = line
        elif kind == 1:
            cur = line.copy()
            for i in range(channels, stride):
                cur[i] = (cur[i] + cur[i - channels]) & 0xFF
        elif kind == 2:
            cur = (line + prev) & 0xFF
        elif kind == 3:
            cur = np.zeros(stride, dtype=np.int16)
            for i in range(stride):
                left = cur[i - channels] if i >= channels else 0
                cur[i] = (line[i] + ((int(left) + int(prev[i])) >> 1)) & 0xFF
        elif kind == 4:
            cur = np.zeros(stride, dtype=np.int16)
            for i in range(stride):
                a = cur[i - channels] if i >= channels else 0
                b = int(prev[i])
                c = int(prev[i - channels]) if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (line[i] + pred) & 0xFF
        else:
            raise ValueError(f"{path.name}: unsupported PNG filter {kind}")
        out[y] = cur.astype(np.uint8)
        prev = out[y]
    pixels = out.reshape(height, width, channels)
    if color == 3:
        table = np.frombuffer(palette, dtype=np.uint8).reshape(-1, 3)
        rgb = table[pixels[:, :, 0]]
        alpha_value = (np.frombuffer(alpha, dtype=np.uint8) if alpha
                       else np.full(len(table), 255, dtype=np.uint8))
        rgba = np.dstack([rgb, alpha_value[pixels[:, :, 0]]])
    elif color == 2:
        rgba = np.dstack([pixels, np.full((height, width, 1), 255, dtype=np.uint8)])
    elif color == 6:
        rgba = pixels
    elif color == 4:
        rgba = np.dstack([np.repeat(pixels[:, :, :1], 3, axis=2), pixels[:, :, 1:]])
    else:
        rgba = np.dstack([np.repeat(pixels, 3, axis=2),
                          np.full((height, width, 1), 255, dtype=np.uint8)])
    return width, height, rgba


# --------------------------------------------------------------------------- radar_info
def parse_info(text: str) -> dict:
    """The game's overview txt -> flat dict of the scalar keys (pos_x, pos_y, scale, ...)."""
    out: dict = {}
    for line in text.splitlines():
        line = line.split("//")[0].replace("{", " ").replace("}", " ").strip()
        parts = line.replace('"', " ").split()
        if len(parts) >= 2:
            try:
                out[parts[0]] = float(parts[1])
            except ValueError:
                pass
    return out


def vertical_bands(text: str) -> dict[str, dict[str, float]]:
    """`verticalsections` -> {"default": {"max": .., "min": ..}, "lower": {...}}.

    The block is a KV3-ish nested structure, so it is read with a small targeted scan instead of
    a full parser: section name, then its AltitudeMin / AltitudeMax.
    """
    start = text.find("verticalsections")
    if start < 0:
        return {}
    block = text[start:]
    out: dict[str, dict[str, float]] = {}
    for match in re.finditer(r'"(\w+)"[^{}]*\{([^}]*)\}', block):
        name, body = match.group(1), match.group(2)
        bounds: dict[str, float] = {}
        for key, sign in (("AltitudeMax", "max"), ("AltitudeMin", "min")):
            found = re.search(rf'"{key}"\s*"?(-?\d+(?:\.\d+)?)"?', body)
            if found:
                bounds[sign] = float(found.group(1))
        if bounds:
            out[name] = bounds
    return out


# --------------------------------------------------------------------------- nav anchors
def find_nav(map_name: str) -> Path | None:
    found = sorted(CACHE.glob(f"*/navs/{map_name}.nav"))
    return found[-1] if found else None


def nav_anchors(map_name: str, entry: dict, size: tuple[int, int],
                rgba: np.ndarray, lower: bool) -> list[dict]:
    """Sample nav-area corners, keep the ones that land on an opaque pixel of this level.

    The read is a plain scan of the `.nav` area headers via awpy's `NavMesh` (release
    pinned), so the anchors come from the same geometry the game walks on.
    """
    nav_file = find_nav(map_name)
    if nav_file is None:
        return []
    from awpy import NavMesh

    nav = NavMesh(str(nav_file))
    areas = nav.areas
    width, height = size
    lower_z = entry.get("lower_z")
    out: list[dict] = []
    corners: list[tuple[float, float, float]] = []
    for row in areas.iter_rows(named=True):
        if row["hull_index"] != 0:
            continue
        if lower_z is not None:
            is_lower = row["centroid_z"] < lower_z
            if is_lower != lower:
                continue
        area = nav.area(row["area_id"])
        if area is None:
            continue
        corners.extend(tuple(corner) for corner in area["corners"])
    for x, y, z in corners[::SAMPLE_STRIDE]:
        px, py = world_to_pixel(entry, x, y)
        if not (2 <= px < width - 2 and 2 <= py < height - 2):
            continue
        if rgba[int(py), int(px), 3] < 128:
            continue
        if any(abs(px - a["pixel"][0]) < 20 and abs(py - a["pixel"][1]) < 20 for a in out):
            continue
        out.append({"world": [round(float(x), 1), round(float(y), 1), round(float(z), 1)],
                    "pixel": [round(px, 2), round(py, 2)]})
        if len(out) >= ANCHORS_PER_MAP:
            break
    return out


# --------------------------------------------------------------------------- geometry
def world_to_pixel(entry: dict, x: float, y: float) -> tuple[float, float]:
    """Game world (x, y) -> radar pixel, origin top-left (replay-standard §8.1)."""
    return ((x - entry["pos_x"]) / entry["scale"], (entry["pos_y"] - y) / entry["scale"])


def bounds_of(rgba: np.ndarray) -> list[int]:
    """Playable content box [x, y, w, h].

    The radar PNGs carry transparent padding *and* opaque black padding; cropping only by alpha
    left Nuke as a small island in a black square. A pixel counts when it is visible and not
    near-black, and a row / column counts when at least 0.5% of it is map.
    """
    height, width = rgba.shape[:2]
    alpha = rgba[:, :, 3]
    rgb = rgba[:, :, :3].astype(np.float64)
    luminance = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    mask = (alpha >= 32) & (luminance > 24)
    rows = np.where(mask.sum(axis=1) >= max(2, width * 0.005))[0]
    cols = np.where(mask.sum(axis=0) >= max(2, height * 0.005))[0]
    if not len(rows) or not len(cols):
        return [0, 0, width, height]
    x0, x1 = int(cols[0]), int(cols[-1]) + 1
    y0, y1 = int(rows[0]), int(rows[-1]) + 1
    return [x0, y0, x1 - x0, y1 - y0]


def build() -> int:
    manifest_path = INFO / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit("data/cs2-radars/manifest.json missing: run scripts/fetch_radars.py")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    maps: dict[str, dict] = {}
    for map_name, meta in sorted(manifest["files"].items()):
        if not map_name.endswith(".txt"):
            continue
        stem = map_name.removeprefix("radar_info/").removesuffix(".txt")
        radar = OUT / f"{stem}.png"
        if not radar.is_file():
            print(f"skip {stem}: no radar image")
            continue
        info = parse_info((INFO / f"{stem}.txt").read_text(encoding="utf-8"))
        width, height, rgba = read_png(radar)
        generated = manifest["files"].get(f"{stem}.png", {}).get("generated") == "RadGen"
        raw_scale = float(info["scale"])
        # Valve textures are 1024 px wide; RadGen's scale is per pixel of ITS render, which the
        # pinned PNG may have been downsized from (RADGEN_RENDER_PX, review R222).
        factor = width / RADGEN_RENDER_PX.get(stem, width) if generated else width / 1024.0
        entry = {
            "pos_x": float(info["pos_x"]),
            "pos_y": float(info["pos_y"]),
            "scale": raw_scale / factor,
        }
        item = {
            "image": f"radar/{stem}.png",
            "width": width,
            "height": height,
            **entry,
            "raw_scale": raw_scale,
            "pixel_factor": round(factor, 6),
            "rotate": info.get("rotate"),
            "zoom": info.get("zoom"),
            "lower_image": None,
            "lower_z": None,
            "bounds": bounds_of(rgba),
            "lower_bounds": None,
            "anchors": nav_anchors(stem, {**entry, "lower_z": None}, (width, height), rgba, False),
            # loading-screen anchors from Valve's own overview file: [x, y] as image fractions
            "overview_anchors": {
                key: [float(info[f"{key}_x"]), float(info[f"{key}_y"])]
                for key in ("CTSpawn", "TSpawn", "bombA", "bombB")
                if f"{key}_x" in info and f"{key}_y" in info
            },
            "source": "radgen" if generated else "valve",
        }
        lower_img = OUT / f"{stem}_lower.png"
        if lower_img.is_file():
            lower_width, lower_height, lower_pixels = read_png(lower_img)
            bands = vertical_bands((INFO / f"{stem}.txt").read_text(encoding="utf-8"))
            lower_band = bands.get("lower") or {}
            lower_z = lower_band.get("max")
            item["lower_image"] = f"radar/{stem}_lower.png"
            item["lower_bounds"] = bounds_of(lower_pixels)
            item["lower_z"] = float(lower_z) if lower_z is not None else None
            if item["lower_z"] is not None:
                entry["lower_z"] = item["lower_z"]
                item["anchors"] = nav_anchors(stem, entry, (width, height), rgba, False)
                item["lower_anchors"] = nav_anchors(stem, entry, (lower_width, lower_height),
                                                    lower_pixels, True)
        maps[stem] = item
        print(f"{stem}: {width}x{height} scale={item['scale']:.4f} "
              f"anchors={len(item['anchors'])}"
              f"{' + lower ' + str(len(item.get('lower_anchors', []))) if item['lower_image'] else ''}"
              f" bounds={item['bounds']}")

    payload = {
        "source": {
            "built_by": "scripts/replay_maps.py",
            "images": f"MurkyYT/cs2-map-icons @ {manifest['commit']} (Valve overhead textures; "
                      "RadGen renders for de_debris / de_eldorado / de_poseidon)",
            "overview": "the game's resource/overviews/<map>.txt from the same commit "
                        "(pos_x / pos_y / scale / verticalsections)",
            "commit": manifest["commit"],
            "commit_date": manifest["commit_date"],
        },
        "maps": maps,
    }
    (OUT / "maps.json").write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n",
                                   encoding="utf-8")
    print(f"wrote web/public/radar/maps.json ({len(maps)} maps)")
    return 0


def check() -> int:
    path = OUT / "maps.json"
    if not path.is_file():
        print("maps.json missing")
        return 1
    payload = json.loads(path.read_text(encoding="utf-8"))
    problems = []
    for name, entry in payload["maps"].items():
        image = OUT / Path(entry["image"]).name
        if not image.is_file():
            problems.append(f"{name}: missing {image.name}")
            continue
        width, height, rgba = read_png(image)
        if (width, height) != (entry["width"], entry["height"]):
            problems.append(f"{name}: size changed")
        for group in ("anchors", "lower_anchors"):
            if not entry.get(group):
                continue
            pixels = rgba
            if group == "lower_anchors":
                lower = OUT / f"{name}_lower.png"
                if not lower.is_file():
                    problems.append(f"{name}: missing lower image")
                    continue
                _w, _h, pixels = read_png(lower)
            for anchor in entry.get(group, []):
                px, py = world_to_pixel(entry, anchor["world"][0], anchor["world"][1])
                if abs(px - anchor["pixel"][0]) > 0.6 or abs(py - anchor["pixel"][1]) > 0.6:
                    problems.append(f"{name}: {group} moved ({anchor['world']})")
                    break
                if pixels[int(py), int(px), 3] < 128:
                    problems.append(f"{name}: {group} on a transparent pixel ({anchor['pixel']})")
                    break
    for problem in problems:
        print(problem)
    print("maps: OK" if not problems else f"maps: {len(problems)} problems")
    return 0 if not problems else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the committed index")
    args = parser.parse_args(argv)
    return check() if args.check else build()


if __name__ == "__main__":
    sys.exit(main())
