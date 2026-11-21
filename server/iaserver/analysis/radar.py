"""Top-down map plans for the 2D replay (drawn from the awpy-data collision mesh).

The PNGs and their projection boxes are built once by `scripts/build_radar.py` and served as
static files (`server/iaserver/api/static/radar/`), so the API image needs neither awpy nor an
image library. A map without a plan is not an error: the replay page then draws only the dots.

    x_px = (x - x0) / span * size
    y_px = (y - y0) / span * size          # the browser flips y for its canvas
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

RADAR_DIR = Path(__file__).resolve().parent.parent / "api" / "static" / "radar"
MAP_RE = re.compile(r"^[a-z0-9_]{3,32}$")


@lru_cache(maxsize=64)
def map_plan(map_name: str | None) -> dict | None:
    """-> {"map", "size", "x0", "y0", "span", "image"} or None when we have no plan."""
    name = str(map_name or "")
    if not MAP_RE.match(name):
        return None
    path = RADAR_DIR / f"{name}.json"
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (RADAR_DIR / f"{name}.png").is_file():
        return None
    return {**info, "image": f"/maps/{name}"}


def radar_file(map_name: str | None) -> Path | None:
    name = str(map_name or "")
    if not MAP_RE.match(name):
        return None
    path = RADAR_DIR / f"{name}.png"
    return path if path.is_file() and (RADAR_DIR / f"{name}.json").is_file() else None


def known_maps() -> list[str]:
    return sorted(p.stem for p in RADAR_DIR.glob("*.png") if (RADAR_DIR / f"{p.stem}.json").is_file())
