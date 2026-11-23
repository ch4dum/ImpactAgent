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
            ("heartbeat_job", (str(uuid.uuid4()), WORKER)),
            ("finish_job", (str(uuid.uuid4()), WORKER, Jsonb({}))),
            ("fail_job", (str(uuid.uuid4()), WORKER, "ours", "x", "x")),
            ("register_worker", (WORKER, "host", "v1")),
            ("retry_job", (str(uuid.uuid4()),)),
            ("upload_quota_left", (str(uuid.uuid4()), 10)),
            ("match_by_dem", ("f" * 64,)),
            ("reap_jobs", ()),
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                _call_as(pg, role, fn, *params)


def test_new_security_definer_functions_are_not_public(pg):
    """Default privileges keep a future migration from handing EXECUTE to PUBLIC / anon (R18)."""
    pg.execute("""create or replace function public.pytest_acl_probe() returns int
                  language sql security definer as $$ select 1 $$""")
    try:
        acl = pg.execute("select proacl::text as acl from pg_proc where proname = 'pytest_acl_probe'"
                         ).fetchone()["acl"]
        # A PUBLIC grant shows up as an entry without a role name: "=X/owner".
        entries = acl.strip("{}").split(",") if acl else []
        assert not [e for e in entries if e.startswith("=X")], acl
        if not pg.execute("select 1 from pg_roles where rolname = 'anon'").fetchone():
            pytest.skip("no anon role in this database")
        pg.execute("reset role")
        pg.execute("set role anon")
        try:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                pg.execute("select public.pytest_acl_probe()").fetchone()
        finally:
            pg.execute("reset role")
    finally:
        pg.execute("drop function public.pytest_acl_probe()")


def test_api_role_cannot_run_worker_functions(pg):
    for fn, params in [
        ("claim_job", (WORKER,)),
        ("heartbeat_job", (str(uuid.uuid4()), WORKER)),
        ("finish_job", (str(uuid.uuid4()), WORKER, Jsonb({}))),
        ("fail_job", (str(uuid.uuid4()), WORKER, "ours", "x", "x")),
        ("register_worker", (WORKER, "host", "v1")),
        ("match_by_dem", ("f" * 64,)),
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


def test_recompute_and_redact_reject_a_foreign_status(pg):
    user = dbutil.make_user(pg, "76561190000000012")
    try:
        for kind in ("recompute", "redact"):
            job = _job(pg, kind=kind)
            try:
                with pytest.raises(psycopg.errors.RaiseException):
                    _call_as(pg, "worker_role", "finish_job", job["job_id"], WORKER,
                             Jsonb({"status": "queued"}))
                after = pg.execute("select * from jobs where job_id = %s",
                                   (job["job_id"],)).fetchone()
                assert after["status"] == "running"
            finally:
                dbutil.drop_job(pg, job["job_id"])
    finally:
        dbutil.drop_user(pg, user)


def test_fail_job_on_a_finished_job_is_stale(pg):
    user = dbutil.make_user(pg, "76561190000000013")
    job = _job(pg, upload_key=f"incoming/{uuid.uuid4()}/upload.dem")
    try:
        pg.execute("update jobs set status = 'done', finished_at = now() where job_id = %s",
                   (job["job_id"],))
        result = _call_as(pg, "worker_role", "fail_job", job["job_id"], WORKER, "ours", "bug", "x")
        assert result["status"] == "stale"
        after = pg.execute("select * from jobs where job_id = %s", (job["job_id"],)).fetchone()
        assert after["status"] == "done"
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


def test_redact_job_drops_derived_versions_per_match(pg):
    """R97: dropping an old derived version for one match must not delete another's row."""
    user = dbutil.make_user(pg, "76561190000000014")
    old = "p2-m00000001-wp2-c00000001-is1"
    matches = []
    for i in range(2):
        mid = pg.execute(
            """insert into matches (dem_sha256, map, rounds_played)
               values (%s, 'de_dust2', 1) returning match_id""",
            (f"{i}" + "a" * 63,)).fetchone()["match_id"]
        matches.append(str(mid))
        pg.execute("""insert into match_artifacts (match_id, layer, version, r2_prefix, bytes, files)
                      values (%s, 'derived', %s, %s, 1, '{}'::jsonb)""",
                   (mid, old, f"derived/{old}"))
    job = _job(pg, kind="redact")
    try:
        result = _call_as(pg, "worker_role", "finish_job", job["job_id"], WORKER, Jsonb({
            "steam_ids": [], "match_ids": matches,
            "targets": [
                {"match_id": matches[0], "dropped_derived_versions": [old], "artifacts": []},
                {"match_id": matches[1], "dropped_derived_versions": [],
                 "artifacts": [{"layer": "derived", "version": old,
                                "r2_prefix": f"derived/{old}", "bytes": 2,
                                "files": {"a.parquet": {"bytes": 2, "sha256": "x"}}}]},
            ]}))
        assert result["status"] == "done"
        first = pg.execute("select 1 from match_artifacts where match_id = %s and version = %s",
                           (matches[0], old)).fetchone()
        second = pg.execute("select 1 from match_artifacts where match_id = %s and version = %s",
                            (matches[1], old)).fetchone()
        assert first is None
        assert second is not None
    finally:
        dbutil.drop_job(pg, job["job_id"])
        for mid in matches:
            pg.execute("delete from matches where match_id = %s", (mid,))
        dbutil.drop_user(pg, user)


def test_worker_stamps_the_match_source(pg, bundle_dir):
    """R195: the worker's `_record_source` really writes `matches.source` (not just the default)."""
    from iaserver.core.db import set_role
    from iaserver.worker.main import Worker
    from tests.server.apibase import seed_match

    _payload, match_id = seed_match(pg, bundle_dir)
    try:
        sha = pg.execute("select dem_sha256 from matches where match_id = %s",
                         (match_id,)).fetchone()["dem_sha256"]
        assert pg.execute("select source from matches where match_id = %s",
                          (match_id,)).fetchone()["source"] == "upload"

        class _Conn:
            def __enter__(self):
                pg.execute("reset role")
                set_role(pg, "worker_role")
                return pg

            def __exit__(self, *exc):
                pg.execute("reset role")

        worker = Worker.__new__(Worker)
        worker.conn = lambda: _Conn()
        worker.log = lambda *_a: None
        Worker._record_source(worker, sha, "mm")
        assert pg.execute("select source from matches where match_id = %s",
                          (match_id,)).fetchone()["source"] == "mm"
    finally:
        pg.execute("reset role")
        pg.execute("delete from matches where match_id = %s", (match_id,))
