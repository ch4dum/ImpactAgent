"""Database reads / writes for the API (backend.md §5.3, §7). SQL only, no HTTP."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import psycopg
from fastapi import HTTPException

from iaserver.core.r2 import R2Store, extension_of
from iaserver.core.settings import Settings

ACTIVE_INGEST = ("awaiting_upload", "queued", "running", "retry_wait")


def _active_job(db: psycopg.Connection, sha256: str) -> dict | None:
    """The active ingest job for these bytes, locked for the rest of the transaction (§5.3)."""
    row = db.execute(
        """select * from jobs
            where kind = 'ingest' and declared_sha256 = %s
              and status in ('awaiting_upload', 'queued', 'running', 'retry_wait')
            limit 1 for update""", (sha256,)).fetchone()
    return dict(row) if row is not None else None


def get_request(db: psycopg.Connection, request_id: uuid.UUID) -> dict:
    row = db.execute(
        """select r.*, j.status as job_status, j.stage as job_stage, j.progress as job_progress,
                  j.error_message, j.error_code, j.fault
             from upload_requests r left join jobs j on j.job_id = r.job_id
            where r.request_id = %s""", (request_id,)).fetchone()
    return dict(row) if row is not None else {}


def request_for_user(db: psycopg.Connection, request_id: uuid.UUID, user_id) -> dict:
    row = get_request(db, request_id)
    if not row or str(row["user_id"]) != str(user_id):
        raise HTTPException(status_code=404, detail="upload not found")
    return row


def list_requests(db: psycopg.Connection, user_id, limit: int = 50) -> list[dict]:
    rows = db.execute(
        """select r.*, j.status as job_status, j.stage as job_stage
             from upload_requests r left join jobs j on j.job_id = r.job_id
            where r.user_id = %s order by r.created_at desc limit %s""",
        (user_id, min(int(limit), 200))).fetchall()
    return [dict(r) for r in rows]


def create_upload(db: psycopg.Connection, store: R2Store, settings: Settings, user_id,
                  filename: str, size: int, sha256: str) -> dict:
    """POST /uploads: the three cases of §5.3 in one transaction."""
    if size > settings.max_upload_bytes:
        raise HTTPException(status_code=413,
                            detail=f"file larger than {settings.max_upload_bytes} bytes")
    try:
        ext = extension_of(filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with db.transaction():
        # §4 quota, inside the transaction and serialised per user so parallel requests cannot
        # both slip under the 10/day limit (review R56).
        db.execute("select pg_advisory_xact_lock(hashtext(%s))", (f"uploads:{user_id}",))
        quota = db.execute("select public.upload_quota_left(%s, %s) as left",
                           (user_id, settings.uploads_per_day)).fetchone()["left"]
        if quota <= 0:
            raise HTTPException(status_code=429, detail="daily upload limit reached")

        # 1. this exact upload was parsed before: link the match, no upload needed
        done = db.execute(
            """select job_id, match_id from jobs
                where kind = 'ingest' and upload_sha256 = %s and match_id is not null
                  and status in ('done', 'duplicate')
                order by created_at desc limit 1""", (sha256,)).fetchone()
        if done:
            req = db.execute(
                """insert into upload_requests (user_id, job_id, match_id, filename, ext,
                                               declared_size, declared_sha256, status, finished_at)
                   values (%s, %s, %s, %s, %s, %s, %s, 'done', now()) returning *""",
                (user_id, done["job_id"], done["match_id"], filename, ext, size, sha256),
            ).fetchone()
            db.execute("insert into user_matches (user_id, match_id) values (%s, %s) "
                       "on conflict do nothing", (user_id, done["match_id"]))
            return {"request_id": req["request_id"], "status": "done",
                    "match_id": done["match_id"]}

        # 2. the same bytes are already being uploaded by someone: share that job.
        # FOR UPDATE on the row itself: a concurrent cancel holds the same lock, so the status
        # read here is the one the request is inserted against (review R109/R114).
        job = _active_job(db, sha256)
        if job is None:
            # 3. new job; the partial unique index is the last line of defence for a race
            db.execute("savepoint insert_job")
            try:
                job = db.execute(
                    """insert into jobs (kind, status, ext, declared_size, declared_sha256)
                       values ('ingest', 'awaiting_upload', %s, %s, %s) returning *""",
                    (ext, size, sha256)).fetchone()
            except psycopg.errors.UniqueViolation:
                db.execute("rollback to savepoint insert_job")
                job = _active_job(db, sha256)
                if job is None:
                    raise HTTPException(
                        status_code=409,
                        detail="the other upload of this file finished; retry the request")
        if job["declared_size"] and int(job["declared_size"]) != size:
            # the same hash with another size is a lying client: never sign a different length
            raise HTTPException(status_code=409,
                                detail="the same sha256 was declared with a different size")

        req_status = "awaiting_upload" if job["status"] == "awaiting_upload" else "processing"
        req = db.execute(
            """insert into upload_requests (user_id, job_id, filename, ext, declared_size,
                                           declared_sha256, status)
               values (%s, %s, %s, %s, %s, %s, %s) returning *""",
            (user_id, job["job_id"], filename, ext, size, sha256, req_status)).fetchone()

    out: dict = {"request_id": req["request_id"], "status": req_status}
    if job["status"] == "awaiting_upload":
        # sign the job's own size, not the size this requester happened to declare (R68)
        signed_size = int(job["declared_size"] or size)
        out["upload_url"] = store.presign_put(store.incoming_key(str(job["job_id"]), ext),
                                              signed_size)
        out["headers"] = {"Content-Type": "application/octet-stream"}
        out["expires_at"] = datetime.now(timezone.utc) + timedelta(
            seconds=settings.r2_presign_seconds)
    return out


def complete_upload(db: psycopg.Connection, store: R2Store, request: dict) -> dict:
    """POST /uploads/{id}/complete: HEAD the object, check its size, queue the job (§4)."""
    if request.get("status") in ("canceled", "expired", "failed", "done"):
        raise HTTPException(status_code=409, detail=f"upload is {request['status']}")
    job_id = request.get("job_id")
    if job_id is None:
        raise HTTPException(status_code=409, detail="upload has no job")
    job = db.execute("select * from jobs where job_id = %s", (job_id,)).fetchone()
    if job is None:
        raise HTTPException(status_code=409, detail="upload has no job")
    if job["status"] in ("queued", "running", "retry_wait", "done", "duplicate"):
        return {"request_id": request["request_id"], "status": request["status"]}
    if job["status"] != "awaiting_upload":
        raise HTTPException(status_code=409, detail=f"job is {job['status']}")

    stored = store.head(store.incoming_key(str(job_id), job["ext"] or ".dem"))
    if stored is None:
        raise HTTPException(status_code=409, detail="file is not uploaded yet")
    if job["declared_size"] and stored.bytes != int(job["declared_size"]):
        raise HTTPException(status_code=409,
                            detail=f"uploaded {stored.bytes} bytes, declared {job['declared_size']}")

    with db.transaction():
        # lock the job and this request: a cancel that committed in between wins (R118)
        job = db.execute("select * from jobs where job_id = %s for update", (job_id,)).fetchone()
        if job is None or job["status"] != "awaiting_upload":
            raise HTTPException(status_code=409,
                                detail=f"job is {job['status'] if job else 'missing'}")
        req = db.execute("select * from upload_requests where request_id = %s for update",
                         (request["request_id"],)).fetchone()
        if req is None or req["status"] not in ("awaiting_upload", "processing"):
            raise HTTPException(status_code=409,
                                detail=f"upload is {req['status'] if req else 'missing'}")
        db.execute("""update jobs set status = 'queued', stage = null, updated_at = now()
                       where job_id = %s and status = 'awaiting_upload'""", (job_id,))
        db.execute("update upload_requests set status = 'processing' where request_id = %s "
                   "and status in ('awaiting_upload', 'processing')",
                   (request["request_id"],))
    return {"request_id": request["request_id"], "status": "processing"}


def cancel_upload(db: psycopg.Connection, request: dict) -> dict:
    """§5.1: cancel only awaiting_upload / queued, and only when no other active request
    shares the job (review R67). The job row is locked so a concurrent claim or a second
    requester cannot slip between the check and the update (review R109)."""
    if request["status"] in ("done", "failed", "canceled", "expired"):
        return {"request_id": request["request_id"], "status": request["status"]}
    job_id = request.get("job_id")
    with db.transaction():
        if job_id is None:
            db.execute("update upload_requests set status = 'canceled', finished_at = now() "
                       "where request_id = %s", (request["request_id"],))
            return {"request_id": request["request_id"], "status": "canceled"}
        job = db.execute("select * from jobs where job_id = %s for update",
                         (job_id,)).fetchone()
        if job is None:
            raise HTTPException(status_code=409, detail="upload has no job")
        if job["status"] not in ("awaiting_upload", "queued"):
            raise HTTPException(
                status_code=409,
                detail=f"job is {job['status']}; only a waiting upload can be canceled")
        db.execute("update upload_requests set status = 'canceled', finished_at = now() "
                   "where request_id = %s", (request["request_id"],))
        other = db.execute(
            """select 1 from upload_requests where job_id = %s and request_id <> %s
                  and status in ('awaiting_upload', 'processing') limit 1""",
            (job_id, request["request_id"])).fetchone()
        if other is None:
            canceled = db.execute(
                """update jobs set status = 'canceled', updated_at = now(), finished_at = now()
                    where job_id = %s and status in ('awaiting_upload', 'queued')""",
                (job_id,))
            if canceled.rowcount == 1:
                db.execute("update upload_requests set status = 'canceled', finished_at = now() "
                           "where job_id = %s and status in ('awaiting_upload', 'processing')",
                           (job_id,))
    return {"request_id": request["request_id"], "status": "canceled"}


def public_upload(row: dict) -> dict:
    """The user-facing view of an upload request (never another user's data)."""
    status = row.get("status")
    if status == "awaiting_upload" and row.get("job_status") not in (None, "awaiting_upload"):
        status = "processing"
    out = {
        "request_id": row["request_id"],
        "status": status,
        "filename": row.get("filename"),
        "declared_size": row.get("declared_size"),
        "match_id": row.get("match_id"),
        "created_at": row.get("created_at"),
        "finished_at": row.get("finished_at"),
        "stage": row.get("job_stage"),
    }
    if row.get("job_progress"):
        out["progress"] = row["job_progress"]
    if status == "failed":
        fault = row.get("fault")
        # §5.4: `ours` / `infra` messages are internal; the user only learns whose side failed.
        message = row.get("error_message") if fault == "input" else (
            "something failed on our side; please try again later" if fault == "ours"
            else "a temporary problem, please retry later")
        out["error"] = {"code": row.get("error_code"), "message": message, "fault": fault}
    return out
