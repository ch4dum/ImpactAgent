"""Function privileges and the job state machine of supabase/migrations/0001_core.sql.

Covers review R10–R12: SECURITY DEFINER functions are reachable only by the role that needs
them (backend.md §2.3), `fail_job` refuses a job another worker holds, and recompute / redact
finish as `done` no matter what the payload says.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from iaserver.core.db import rpc, set_role

from . import dbutil

pytestmark = pytest.mark.integration

WORKER = "pytest-worker"


def _job(pg, **kw) -> dict:
    job_id = dbutil.make_job(pg, worker=WORKER, **kw)
    return pg.execute("select * from jobs where job_id = %s", (job_id,)).fetchone()


def _call_as(pg, role: str, fn: str, *params):
    pg.execute("reset role")
    set_role(pg, role)
    try:
        return rpc(pg, fn, *params)
    finally:
        pg.execute("reset role")


def test_anon_and_authenticated_cannot_call_worker_functions(pg):
    roles = {r["rolname"] for r in pg.execute(
        "select rolname from pg_roles where rolname in ('anon','authenticated')")}
    if not roles:
        pytest.skip("anon / authenticated roles not present")
    for role in sorted(roles):
        for fn, params in [
            ("claim_job", (WORKER,)),
            ("finish_job", (str(uuid.uuid4()), WORKER, Jsonb({}))),
            ("fail_job", (str(uuid.uuid4()), WORKER, "ours", "x", "x")),
            ("retry_job", (str(uuid.uuid4()),)),
            ("upload_quota_left", (str(uuid.uuid4()), 10)),
            ("reap_jobs", ()),
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                _call_as(pg, role, fn, *params)


def test_api_role_cannot_run_worker_functions(pg):
    for fn, params in [
        ("claim_job", (WORKER,)),
        ("heartbeat_job", (str(uuid.uuid4()), WORKER)),
        ("finish_job", (str(uuid.uuid4()), WORKER, Jsonb({}))),
        ("fail_job", (str(uuid.uuid4()), WORKER, "ours", "x", "x")),
        ("register_worker", (WORKER, "host", "v1")),
    ]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _call_as(pg, "api_role", fn, *params)


def test_worker_role_cannot_call_admin_functions(pg):
    for fn, params in [("retry_job", (str(uuid.uuid4()),)),
                       ("upload_quota_left", (str(uuid.uuid4()), 10))]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _call_as(pg, "worker_role", fn, *params)


def test_fail_job_from_another_worker_is_stale_and_changes_nothing(pg):
    user = dbutil.make_user(pg, "76561190000000009")
    job = _job(pg, upload_key=f"incoming/{uuid.uuid4()}/upload.dem")
    try:
        pg.execute("reset role")
        set_role(pg, "worker_role")
        try:
            result = rpc(pg, "fail_job", job["job_id"], "some-other-worker", "infra", "net", "boom")
        finally:
            pg.execute("reset role")
        assert result["status"] == "stale"

        after = pg.execute("select * from jobs where job_id = %s", (job["job_id"],)).fetchone()
        assert after["status"] == "running"
        assert after["locked_by"] == WORKER
        assert after["fault"] is None
        req = pg.execute("select * from upload_requests where job_id = %s",
                         (job["job_id"],)).fetchone()
        assert req["status"] == "processing"
    finally:
        dbutil.drop_job(pg, job["job_id"])
        dbutil.drop_user(pg, user)


def test_recompute_job_finishes_as_done(pg):
    user = dbutil.make_user(pg, "76561190000000010")
    job = _job(pg, kind="recompute", target_version="p2-test")
    try:
        result = _call_as(pg, "worker_role", "finish_job", job["job_id"], WORKER,
                          Jsonb({"match_ids": [], "version": "p2-test"}))
        assert result["status"] == "done"
        after = pg.execute("select * from jobs where job_id = %s", (job["job_id"],)).fetchone()
        assert after["status"] == "done" and after["finished_at"] is not None
    finally:
        dbutil.drop_job(pg, job["job_id"])
        dbutil.drop_user(pg, user)


def test_finish_job_rejects_a_status_outside_the_state_machine(pg):
    user = dbutil.make_user(pg, "76561190000000011")
    job = _job(pg, upload_key=f"incoming/{uuid.uuid4()}/upload.dem")
    try:
        with pytest.raises(psycopg.errors.RaiseException):
            _call_as(pg, "worker_role", "finish_job", job["job_id"], WORKER,
                     Jsonb({"status": "queued"}))
        after = pg.execute("select * from jobs where job_id = %s", (job["job_id"],)).fetchone()
        assert after["status"] == "running"
    finally:
        dbutil.drop_job(pg, job["job_id"])
        dbutil.drop_user(pg, user)
