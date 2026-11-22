"""Build the replay radar assets (replay-standard §7.1). Not part of the API runtime.

    python scripts/replay_maps.py                 # docs/cs2-maps + awpy map_data -> web/public/radar
    python scripts/replay_maps.py --check         # verify the committed files instead of writing

What it does, per map:
 1. copies `docs/cs2-maps/<map>/radar.png` (+ `radar_lower.png`) to `web/public/radar/`;
 2. writes `web/public/radar/maps.json` with the game's overview values — `pos_x`, `pos_y`,
    `scale` and the `verticalsections` altitude bands — taken from awpy's cached `map_data.json`
    (release 2000940). Nothing here is guessed: a missing entry means "no radar for this map".
 3. records anchor points sampled from the real collision mesh (`~/.awpy/*/geometry/<map>.mesh`):
    world position + the pixel it must land on, and only when that pixel is opaque on the radar.
    The unit tests re-project every anchor and check the image, so a wrong transform fails per map.

The mesh format is awpy's: b"AWMH" + u32 version + u32 vertices + u32 triangles, then vertices as
float32 xyz and triangles as uint32 indices. PNG decoding is pure zlib so the script and the tests
run in the ImpactAgent environment without Pillow.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "cs2-maps"
OUT = ROOT / "web" / "public" / "radar"
CACHE = Path.home() / ".awpy"
ANCHORS_PER_MAP = 24
SAMPLE_STRIDE = 37          # mesh vertices are ordered by triangle; a prime stride spreads them


# --------------------------------------------------------------------------- png
def read_png(path: Path) -> tuple[int, int, np.ndarray]:
    """-> (width, height, rgba uint8[h, w, 4]); 8-bit, non-interlaced.

    Supports the colour types the map radars use: 0 grey, 2 RGB, 3 palette, 4 grey+alpha,
    6 RGBA. Raises ValueError for anything else (the caller then skips the opacity filter).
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
        line = np.frombuffer(raw[at + 1:at + 1 + stride], dtype=np.uint8).copy()
        at += 1 + stride
        if kind == 1:      # Sub
            for i in range(channels, stride):
                line[i] = (int(line[i]) + int(line[i - channels])) & 0xFF
        elif kind == 2:    # Up
            line = (line.astype(np.int16) + prev).astype(np.uint8)
        elif kind == 3:    # Average
            for i in range(stride):
                left = int(line[i - channels]) if i >= channels else 0
                line[i] = (int(line[i]) + ((left + int(prev[i])) >> 1)) & 0xFF
        elif kind == 4:    # Paeth
            for i in range(stride):
                a = int(line[i - channels]) if i >= channels else 0
                b = int(prev[i])
                c = int(prev[i - channels]) if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (int(line[i]) + pred) & 0xFF
        out[y] = line
        prev = line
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


# --------------------------------------------------------------------------- data
def find_map_data() -> tuple[str, dict]:
    """The newest cached awpy release that has `map_data.json` (real game overview values)."""
    found = sorted((p for p in CACHE.glob("*/map_data.json")), key=lambda p: p.parent.name)
    if not found:
        raise SystemExit("no awpy map_data.json cached: run `python -c "
                         "\"from awpy.data import map_data; map_data(2000940)\"` first")
    path = found[-1]
    return path.parent.name, json.loads(path.read_text(encoding="utf-8"))


def find_mesh(map_name: str) -> Path | None:
    found = sorted(CACHE.glob(f"*/geometry/{map_name}.mesh"), key=lambda p: p.parent.parent.name)
    return found[-1] if found else None


def load_mesh(path: Path) -> np.ndarray:
    data = path.read_bytes()
    if data[:4] != b"AWMH":
        raise ValueError(f"{path.name}: not an awpy mesh")
    _version, n_verts, _n_tris = struct.unpack("<III", data[4:16])
    verts = np.frombuffer(data[16:16 + n_verts * 12], dtype="<f4")
    return verts.reshape(-1, 3).astype(np.float64)


def world_to_pixel(entry: dict, x: float, y: float) -> tuple[float, float]:
    """Game world (x, y) -> radar pixel, origin top-left (replay-standard §7.1)."""
    return ((x - entry["pos_x"]) / entry["scale"], (entry["pos_y"] - y) / entry["scale"])


def bounds_of(rgba: np.ndarray) -> list[int]:
    """Playable content box [x, y, w, h].

    The radar PNGs carry transparent padding *and* opaque black padding; cropping only by alpha
    left Nuke as a small island in a black square. A pixel counts when it is visible and not
    near-black, and a row / column counts when at least 0.5% of it is map (ignores stray pixels).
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


def anchors_for(map_name: str, entry: dict, rgba: np.ndarray) -> list[dict]:
    mesh = find_mesh(map_name)
    if mesh is None:
        return []
    verts = load_mesh(mesh)[::SAMPLE_STRIDE]
    height, width = rgba.shape[:2]
    out: list[dict] = []
    for x, y, z in verts:
        px, py = world_to_pixel(entry, float(x), float(y))
        if not (2 <= px < width - 2 and 2 <= py < height - 2):
            continue
        if rgba[int(py), int(px), 3] < 128:      # transparent padding is not a map pixel
            continue
        # keep the anchors spread over the image instead of one dense corner
        if any(abs(px - a["pixel"][0]) < 24 and abs(py - a["pixel"][1]) < 24 for a in out):
            continue
        out.append({"world": [round(float(x), 1), round(float(y), 1), round(float(z), 1)],
                    "pixel": [round(px, 2), round(py, 2)]})
        if len(out) >= ANCHORS_PER_MAP:
            break
    return out


def build() -> int:
    version, map_data = find_map_data()
    OUT.mkdir(parents=True, exist_ok=True)
    maps: dict[str, dict] = {}
    for folder in sorted(p for p in ASSETS.iterdir() if p.is_dir()):
        radar = folder / "radar.png"
        if not radar.is_file():
            continue
        map_name = folder.name
        if map_name not in map_data:
            print(f"skip {map_name}: no awpy map_data")
            continue
        lower_img = folder / "radar_lower.png"
        width, height, rgba = read_png(radar)
        entry = {"pos_x": float(map_data[map_name]["pos_x"]),
                 "pos_y": float(map_data[map_name]["pos_y"]),
                 "scale": float(map_data[map_name]["scale"])}
        (OUT / f"{map_name}.png").write_bytes(radar.read_bytes())
        item = {
            "image": f"radar/{map_name}.png",
            "width": width,
            "height": height,
            **entry,
            "lower_image": None,
            "lower_z": None,
            "bounds": bounds_of(rgba),
            "lower_bounds": None,
            "anchors": anchors_for(map_name, entry, rgba),
        }
        if lower_img.is_file():
            _lw, _lh, lower_pixels = read_png(lower_img)
            (OUT / f"{map_name}_lower.png").write_bytes(lower_img.read_bytes())
            sections = (map_data[map_name].get("verticalsections") or {})
            lower = sections.get("lower") or {}
            item["lower_image"] = f"radar/{map_name}_lower.png"
            item["lower_bounds"] = bounds_of(lower_pixels)
            item["lower_z"] = float(lower.get("AltitudeMax")) if lower.get("AltitudeMax") else None
            item["lower_anchors"] = anchors_for(map_name, entry, lower_pixels)
        maps[map_name] = item
        print(f"{map_name}: {width}x{height}, {len(item['anchors'])} anchors"
              f"{' + lower' if item['lower_image'] else ''}")
    payload = {
        "source": {
            "images": "docs/cs2-maps (counterstrike.fandom.com, Valve game assets)",
            "overview": f"awpy map_data.json release {version} (pos_x / pos_y / scale / "
                        "verticalsections)",
            "built_by": "scripts/replay_maps.py",
        },
        "maps": maps,
    }
    (OUT / "maps.json").write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n",
                                   encoding="utf-8")
    print(f"wrote {OUT / 'maps.json'} ({len(maps)} maps)")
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
        for anchor in entry.get("anchors", []):
            px, py = world_to_pixel(entry, anchor["world"][0], anchor["world"][1])
            if abs(px - anchor["pixel"][0]) > 0.6 or abs(py - anchor["pixel"][1]) > 0.6:
                problems.append(f"{name}: anchor moved ({anchor})")
                break
            if rgba[int(py), int(px), 3] < 128:
                problems.append(f"{name}: anchor is transparent ({anchor['pixel']})")
                break
    for problem in problems:
        print(problem)
    print("maps: OK" if not problems else f"maps: {len(problems)} problems")
    return 0 if not problems else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the committed assets")
    args = parser.parse_args()
    sys.exit(check() if args.check else build())
