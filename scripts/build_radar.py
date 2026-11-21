"""Render our own top-down map plan from the awpy-data collision mesh.

The 2D replay and the team analysis need a picture of the map. We draw it from the same
collision mesh the raycast visibility uses (`~/.awpy/<client build>/geometry/<map>.mesh`), not
from anyone's radar image: horizontal triangles become the floor plan (brightness follows the
height, so stairs and platforms are readable) and near-vertical triangles become the walls.

Output (committed, small): `server/iaserver/api/static/radar/<map>.png` plus `<map>.json` with
the projection box, so the browser can turn game coordinates into image coordinates:

    x_px = (x_world - x0) / span * size
    y_px = (y_world - y0) / span * size          # the browser flips y for its canvas

Usage:
    python scripts/build_radar.py de_mirage de_dust2 de_inferno
    python scripts/build_radar.py --all          # every de_* map in the local mesh cache

The mesh format is the one awpy's VisibilityChecker reads: b"AWMH" + u32 version + u32 vertices
+ u32 triangles, then `vertices * 3` float32 and `triangles * 3` uint32. Pure numpy + zlib, so the
API image does not need awpy or Pillow.
"""

from __future__ import annotations

import argparse
import json
import struct
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "server" / "iaserver" / "api" / "static" / "radar"
SIZE = 1024          # output pixels (square)
SS = 2               # supersampling factor
MIN_NZ = 0.72        # |normal.z| >= this -> a floor / walkable surface
WALL_NZ = 0.45       # |normal.z| < this -> a wall (drawn as its outline)
SKIP = {"de_boulder", "de_debris", "de_eldorado", "de_fachwerk", "de_poseidon"}


# --------------------------------------------------------------------------- mesh
def load_mesh(path: Path) -> tuple[np.ndarray, np.ndarray]:
    data = path.read_bytes()
    if data[:4] != b"AWMH":
        raise ValueError(f"{path.name}: not an awpy mesh")
    _version, n_verts, n_tris = struct.unpack("<III", data[4:16])
    offset = 16
    verts = np.frombuffer(data[offset:offset + n_verts * 12], dtype="<f4")
    offset += n_verts * 12
    idx = np.frombuffer(data[offset:offset + n_tris * 12], dtype="<u4")
    if len(verts) != n_verts * 3 or len(idx) != n_tris * 3:
        raise ValueError(f"{path.name}: truncated mesh")
    return verts.reshape(-1, 3).astype(np.float64), idx.reshape(-1, 3)


def mesh_path(map_name: str) -> Path:
    """Newest cached release that has this map (the worker bakes several)."""
    root = Path.home() / ".awpy"
    found = sorted(root.glob(f"*/geometry/{map_name}.mesh"), key=lambda p: p.parent.parent.name)
    if not found:
        raise FileNotFoundError(f"no mesh for {map_name}: pip install -e .[visibility] and warm "
                                f"the awpy cache")
    return found[-1]


# --------------------------------------------------------------------------- png
def write_png(path: Path, rgba: np.ndarray) -> None:
    """Minimal RGBA PNG writer (no Pillow in the API/worker image)."""
    height, width, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[y].tobytes() for y in range(height))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 9))
                     + chunk(b"IEND", b""))


# --------------------------------------------------------------------------- raster
def _fill(acc: np.ndarray, tri: np.ndarray, shade: np.ndarray) -> None:
    """Fill the 2-D triangles (n, 3, 2) with per-triangle brightness (max blend)."""
    size = acc.shape[0]
    for i in range(len(tri)):
        xs, ys = tri[i, :, 0], tri[i, :, 1]
        minx, maxx = int(max(0, np.floor(xs.min()))), int(min(size - 1, np.ceil(xs.max())))
        miny, maxy = int(max(0, np.floor(ys.min()))), int(min(size - 1, np.ceil(ys.max())))
        if maxx < minx or maxy < miny:
            continue
        xg, yg = np.meshgrid(np.arange(minx, maxx + 1) + 0.5, np.arange(miny, maxy + 1) + 0.5)
        x1, y1, x2, y2, x3, y3 = xs[0], ys[0], xs[1], ys[1], xs[2], ys[2]
        den = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
        if abs(den) < 1e-9:
            continue
        a = ((y2 - y3) * (xg - x3) + (x3 - x2) * (yg - y3)) / den
        b = ((y3 - y1) * (xg - x3) + (x1 - x3) * (yg - y3)) / den
        inside = (a >= 0) & (b >= 0) & (a + b <= 1)
        sub = acc[miny:maxy + 1, minx:maxx + 1]
        sub[inside] = np.maximum(sub[inside], shade[i])


def _edges(acc: np.ndarray, tri: np.ndarray, value: float, min_len: float = 3.0) -> None:
    """Draw the triangle outlines (walls project to thin slivers: the edges are what shows)."""
    size = acc.shape[0]
    for i in range(len(tri)):
        for a, b in ((0, 1), (1, 2), (2, 0)):
            p0, p1 = tri[i, a], tri[i, b]
            length = float(np.hypot(*(p1 - p0)))
            if length < min_len:
                continue
            steps = max(2, int(length * 1.5))
            t = np.linspace(0.0, 1.0, steps)[:, None]
            pts = p0 + (p1 - p0) * t
            xi = np.clip(pts[:, 0].astype(int), 0, size - 1)
            yi = np.clip(pts[:, 1].astype(int), 0, size - 1)
            np.maximum.at(acc, (yi, xi), value)


def render(map_name: str, out_dir: Path = OUT, size: int = SIZE) -> dict:
    verts, idx = load_mesh(mesh_path(map_name))
    tri = verts[idx]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    length = np.linalg.norm(normal, axis=1)
    ok = length > 0
    tri, normal, length = tri[ok], normal[ok], length[ok]
    nz = np.abs(normal[:, 2] / length)
    floor, wall = nz >= MIN_NZ, nz < WALL_NZ
    keep = floor | wall
    xs, ys = tri[keep][:, :, 0].ravel(), tri[keep][:, :, 1].ravel()
    # the collision mesh is tight around the playable area; a small margin stops player dots
    # from touching the border
    x0, x1 = float(xs.min()), float(xs.max())
    y0, y1 = float(ys.min()), float(ys.max())
    pad = 0.02 * max(x1 - x0, y1 - y0)
    x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
    span = max(x1 - x0, y1 - y0)
    x0, y0 = x0 - (span - (x1 - x0)) / 2, y0 - (span - (y1 - y0)) / 2
    scale = size * SS / span

    def project(t: np.ndarray) -> np.ndarray:
        px = (t[:, :, 0] - x0) * scale
        py = size * SS - (t[:, :, 1] - y0) * scale     # game +y is north: image y grows down
        return np.stack([px, py], axis=2)

    acc = np.zeros((size * SS, size * SS), dtype=np.float64)
    ft = tri[floor]
    heights = ft[:, :, 2].mean(axis=1)
    lo, hi = np.percentile(heights, 2), np.percentile(heights, 98)
    shade = np.clip((heights - lo) / max(hi - lo, 1e-6), 0, 1) * 0.16 + 0.10
    _fill(acc, project(ft), shade)
    _edges(acc, project(tri[wall]), 0.95)

    acc = acc.reshape(size, SS, size, SS).mean(axis=(1, 3))
    alpha = (np.clip(acc, 0, 1) ** 1.2 * 255).astype(np.uint8)
    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 0], rgba[..., 1], rgba[..., 2] = 238, 232, 220
    rgba[..., 3] = alpha

    out_dir.mkdir(parents=True, exist_ok=True)
    write_png(out_dir / f"{map_name}.png", rgba)
    info = {"map": map_name, "size": size, "x0": round(x0, 4), "y0": round(y0, 4),
            "span": round(span, 4), "floors": int(floor.sum()), "walls": int(wall.sum()),
            "mesh": mesh_path(map_name).parent.parent.name}
    (out_dir / f"{map_name}.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    return info


def _cached_maps() -> list[str]:
    maps = set()
    for map_name in (p.name.removesuffix(".mesh")
                     for p in Path.home().glob(".awpy/*/geometry/de_*.mesh")):
        if map_name not in SKIP:
            maps.add(map_name)
    return sorted(maps)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("maps", nargs="*", help="map names, e.g. de_mirage")
    ap.add_argument("--all", action="store_true", help="every de_* map in the local mesh cache")
    args = ap.parse_args()
    names = args.maps or (_cached_maps() if args.all else [])
    if not names:
        ap.error("name at least one map or pass --all")
    for name in names:
        info = render(name)
        print(f"{name}: {info['floors']} floor / {info['walls']} wall triangles -> "
              f"{OUT / (name + '.png')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
