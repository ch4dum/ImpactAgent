"""Meta endpoints: /health, /version, /registry (backend.md §7)."""

from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends, Request

from iaserver.api.deps import get_db
from iaserver.api.registry import registry_public
from iaserver.pipeline.versions import components, pipeline_version

router = APIRouter(tags=["meta"])


@router.get("/health")
def health(request: Request, db: psycopg.Connection = Depends(get_db)) -> dict:
    db.execute("select 1")
    return {"ok": True, "pipeline_version": pipeline_version(components())}


@router.get("/version")
def version() -> dict:
    return {"pipeline_version": pipeline_version(components()), "components": components()}


@router.get("/registry")
def registry() -> dict:
    return {"metrics": registry_public()}
