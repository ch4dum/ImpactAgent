"""Map plans for the 2D replay (§C): our own top-down drawing of the map geometry.

The PNGs are built by `scripts/build_radar.py` from the awpy-data collision mesh and committed
(no runtime awpy / image library in the API image). They are cacheable: the file only changes
when a new client build changes the map.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from iaserver.analysis.radar import known_maps, map_plan, radar_file

router = APIRouter(tags=["maps"])


@router.get("/maps")
def get_maps() -> dict:
    return {"maps": known_maps()}


@router.get("/maps/{map_name}")
def get_map(map_name: str):
    path = radar_file(map_name)
    if path is None:
        raise HTTPException(status_code=404, detail="no map plan for this map")
    return FileResponse(path, media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400",
                                 "X-Radar": str((map_plan(map_name) or {}).get("mesh") or "")})


@router.get("/maps/{map_name}/meta")
def get_map_meta(map_name: str) -> dict:
    plan = map_plan(map_name)
    if plan is None:
        raise HTTPException(status_code=404, detail="no map plan for this map")
    return plan
