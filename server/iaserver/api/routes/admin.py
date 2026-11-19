"""Admin endpoints (backend.md §5.6, §7). Every route requires `profiles.is_admin`."""

from __future__ import annotations

import re

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from iaserver.api.deps import admin_user, get_db, get_store, parse_uuid
from iaserver.core.db import rpc
from iaserver.core.r2 import R2Store, R2Error

router = APIRouter(tags=["admin"])

PIPELINE_VERSION_RE = re.compile(r"^p\d+-m[0-9a-f]{8}-wp\d+-c[0-9a-f]{8}-is\d+$")


@router.get("/admin/jobs")
def list_jobs(fault: str | None = None, status: str | None = None,
              db: psycopg.Connection = Depends(get_db),
              _admin: dict = Depends(admin_user), limit: int = 50) -> dict:
    where = []
    params: list = []
    if fault:
        where.append("fault = %s")
        params.append(fault)
    if status:
        where.append("status = %s")
        params.append(status)
    clause = ("where " + " and ".join(where)) if where else ""
    params.append(min(int(limit), 200))
    rows = db.execute(
        f"""select job_id, kind, status, stage, fault, error_code, error_message, attempts,
                   max_attempts, match_id, declared_sha256, created_at, finished_at
              from jobs {clause} order by created_at desc limit %s""", params).fetchall()
    return {"jobs": [dict(r) for r in rows]}


@router.get("/admin/jobs/{job_id}")
def get_job(job_id: str, db: psycopg.Connection = Depends(get_db),
            store: R2Store = Depends(get_store),
            _admin: dict = Depends(admin_user)) -> dict:
    job_key = parse_uuid(job_id, "job_id")
    job = db.execute("select * from jobs where job_id = %s", (job_key,)).fetchone()
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    errors = db.execute("select * from job_errors where job_id = %s order by id desc limit 20",
                        (job_key,)).fetchall()
    requests = db.execute("select * from upload_requests where job_id = %s",
                          (job_key,)).fetchall()
    failed_files = [o.key for o in store.list(store.key("failed", job_key))]
    return {"job": dict(job), "errors": [dict(e) for e in errors],
            "requests": [dict(r) for r in requests], "failed_files": failed_files}


@router.post("/admin/jobs/{job_id}/retry")
def retry_job(job_id: str, db: psycopg.Connection = Depends(get_db),
              store: R2Store = Depends(get_store),
              _admin: dict = Depends(admin_user)) -> dict:
    job_key = parse_uuid(job_id, "job_id")
    job = db.execute("select * from jobs where job_id = %s", (job_key,)).fetchone()
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job["status"] not in ("failed", "canceled", "expired"):
        raise HTTPException(status_code=409, detail=f"job is {job['status']}")
    if job["kind"] == "ingest":
        try:
            restored = store.restore_failed(str(job["job_id"]))
        except R2Error as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if restored is None:
            raise HTTPException(status_code=409,
                                detail="the demo is no longer in failed/ (lifecycle expired it)")
    try:
        return rpc(db, "retry_job", job["job_id"])
    except psycopg.errors.RaiseException as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/admin/workers")
def workers(db: psycopg.Connection = Depends(get_db),
            _admin: dict = Depends(admin_user)) -> dict:
    rows = db.execute("select * from workers order by heartbeat_at desc").fetchall()
    return {"workers": [dict(r) for r in rows]}


class RecomputeBody(BaseModel):
    match_ids: list[str] | None = None
    all: bool = False
    version: str | None = None


@router.post("/admin/recompute")
def recompute(body: RecomputeBody, db: psycopg.Connection = Depends(get_db),
              _admin: dict = Depends(admin_user)) -> dict:
    """Queue recompute jobs (§6, §12 3.10), one per parse version (review R76).

    `version` = roll back to an existing derived prefix instead of computing anything."""
    if body.version and not PIPELINE_VERSION_RE.match(body.version):
        raise HTTPException(status_code=400, detail="invalid pipeline_version")
    if body.all:
        rows = db.execute(
            "select match_id, dem_sha256, pipeline_version from matches order by created_at"
        ).fetchall()
    else:
        ids = body.match_ids or []
        if not ids:
            raise HTTPException(status_code=400, detail="give match_ids or all=true")
        rows = db.execute(
            "select match_id, dem_sha256, pipeline_version from matches "
            "where match_id = any(%s::uuid[])", (ids,)).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="no matching matches")

    rollback_parse = body.version.split("-", 1)[0] if body.version else None
    groups: dict[str | None, list[dict]] = {}
    skipped: list[str] = []
    for r in rows:
        parse_version = str(r["pipeline_version"]).split("-", 1)[0] if r["pipeline_version"] else None
        if body.version and parse_version != rollback_parse:
            # derived/{version} only exists inside that version's parse layer (review R111)
            skipped.append(str(r["match_id"]))
            continue
        groups.setdefault(parse_version, []).append({
            "match_id": str(r["match_id"]), "dem_sha256": r["dem_sha256"],
            "parse_version": parse_version,
        })
        if body.version:
            groups[parse_version][-1]["rollback_to"] = body.version
    if body.version and not groups:
        raise HTTPException(status_code=400,
                            detail=f"no match uses parse version {rollback_parse}")
    if body.version and skipped and not body.all:
        raise HTTPException(status_code=400,
                            detail=f"{len(skipped)} match(es) do not use parse version "
                                   f"{rollback_parse}")

    jobs = []
    queued = 0
    with db.transaction():
        for parse_version, targets in groups.items():
            job = db.execute(
                """insert into jobs (kind, status, stage, target_version, progress)
                   values ('recompute', 'queued', null, %s, %s) returning job_id""",
                (body.version, Jsonb({"targets": targets,
                                      "rollback": bool(body.version)})),
            ).fetchone()
            queued += len(targets)
            jobs.append({"job_id": str(job["job_id"]), "parse_version": parse_version,
                         "matches": len(targets)})
    return {"jobs": jobs, "matches": queued, "skipped": skipped,
            "target_version": body.version}
