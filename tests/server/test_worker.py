"""3.5 criterion: a job runs to done, a broken file fails as `input`, an invariant failure fails
as `ours` with the demo kept in failed/, a duplicate demo becomes `duplicate`, and the reaper
requeues a silent job (backend.md §5, §12).

The heavy tests parse one real demo (~15 s) and write to `test/…` in the R2 dev bucket; the
fixture deletes that prefix afterwards.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from iaserver.core.db import open_pool, rpc, set_role
from iaserver.core.r2 import R2Store, sha256_file
from iaserver.pipeline.run import InvariantError
from iaserver.worker.main import Worker
from tests.server.conftest import r2_test_target

from . import dbutil

pytestmark = [pytest.mark.integration, pytest.mark.r2]

ROOT = Path(__file__).resolve().parents[2]
WORKER_ID = "pytest-worker"
STEAM = "76561190000000021"


@pytest.fixture(scope="session")
def demo_path():
    d = ROOT / "scripts" / "demos"
    demos = sorted((p for p in d.glob("*.dem.bz2")), key=lambda p: p.stat().st_size) if d.is_dir() else []
    demos += sorted((p for p in d.glob("*.dem")), key=lambda p: p.stat().st_size) if d.is_dir() else []
    if not demos:
        pytest.skip("no demo in scripts/demos (gitignored)")
    return demos[0]


@pytest.fixture()
def env(settings, pg):
    ok, why = r2_test_target(settings)
    if not ok:
        pytest.skip(f"R2 not available: {why}")
    prefix = f"test/pytest-worker-{uuid.uuid4().hex[:8]}"
    s = settings.model_copy(update={"r2_key_prefix": prefix, "worker_id": WORKER_ID})
    store = R2Store(settings=s)
    pool = open_pool(s.database_url_worker.get_secret_value(), "worker_role",
                     min_size=1, max_size=3)
    worker = Worker(settings=s, store=store, worker_id=WORKER_ID, pool=pool)
    worker.register()
    yield worker, store, pg
    pool.close()
    store.delete_prefix(prefix + "/")


def _queued_job(pg, user: str, store: R2Store, demo: Path, *, ext: str | None = None,
                payload: bytes | None = None) -> tuple[str, str]:
    if ext is None:
        ext = ".dem.bz2" if demo.name.endswith(".dem.bz2") else ".dem"
    job_id = dbutil.make_job(pg, status="queued", worker=WORKER_ID,
                             upload_key=f"test/incoming/{uuid.uuid4()}/upload{ext}",
                             declared_sha256=f"declared-{uuid.uuid4().hex}", ext=ext,
                             user_id=user)
    if payload is None:
        store.upload_incoming(job_id, demo, ext)
    else:
        store.put_bytes(store.incoming_key(job_id, ext), payload)
    return job_id, ext


def _job(pg, job_id: str) -> dict:
    return pg.execute("select * from jobs where job_id = %s", (job_id,)).fetchone()


def test_worker_ingests_a_demo_until_done(env, demo_path):
    worker, store, pg = env
    dbutil.drop_demo_match(pg, demo_path)
    user = dbutil.make_user(pg, STEAM)
    job_id, ext = _queued_job(pg, user, store, demo_path)
    match_dem = None
    try:
        status = worker.run_once()
        assert status == "done"
        job = _job(pg, job_id)
        assert job["status"] == "done" and job["match_id"] is not None

        match = pg.execute("select * from matches where match_id = %s", (job["match_id"],)).fetchone()
        match_dem = match["dem_sha256"]
        assert job["dem_sha256"] == match_dem
        assert job["upload_sha256"] == sha256_file(demo_path)
        assert match["rounds_played"] > 0 and match["map"].startswith("de_")
        assert pg.execute("select count(*) as n from match_players where match_id = %s",
                          (job["match_id"],)).fetchone()["n"] == 10
        req = pg.execute("select * from upload_requests where job_id = %s", (job_id,)).fetchone()
        assert req["status"] == "done"
        assert store.list_bundle(match_dem)
        assert not store.has_incoming(job_id, ext)
    finally:
        dbutil.drop_job(pg, job_id)
        if match_dem:
            dbutil.drop_match(pg, match_dem)
        dbutil.drop_user(pg, user)


def test_broken_upload_fails_as_input_and_keeps_the_demo(env, demo_path):
    worker, store, pg = env
    user = dbutil.make_user(pg, STEAM)
    job_id, ext = _queued_job(pg, user, store, demo_path, payload=b"this is not a demo file")
    try:
        assert worker.run_once() == "failed"
        job = _job(pg, job_id)
        assert job["status"] == "failed" and job["fault"] == "input"
        errors = pg.execute("select * from job_errors where job_id = %s", (job_id,)).fetchall()
        assert errors and errors[-1]["error_code"] == "bad_input"
        assert store.head(store.failed_key(job_id, ext)) is not None
        assert store.get_json(store.key("failed", job_id, "error.json"))["fault"] == "input"
        assert not store.has_incoming(job_id, ext)
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_invariant_error_is_ours_and_the_demo_is_kept(env, demo_path):
    worker, store, pg = env
    user = dbutil.make_user(pg, STEAM)
    job_id, ext = _queued_job(pg, user, store, demo_path)
    original = worker.run_match_fn

    def boom(*args, **kwargs):
        raise InvariantError("simulated invariant failure")

    worker.run_match_fn = boom
    try:
        assert worker.run_once() == "failed"
        job = _job(pg, job_id)
        assert job["status"] == "failed" and job["fault"] == "ours"
        assert job["error_code"] == "invariant"
        errors = pg.execute("select * from job_errors where job_id = %s order by id desc",
                            (job_id,)).fetchall()
        assert errors[0]["error_code"] == "invariant"
        assert errors[0]["stage"] == "parsing"
        assert store.head(store.failed_key(job_id, ext)) is not None
        assert store.get_json(store.key("failed", job_id, "error.json"))["stage"] == "parsing"
    finally:
        worker.run_match_fn = original
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_second_upload_of_the_same_demo_is_duplicate(env, demo_path):
    worker, store, pg = env
    user = dbutil.make_user(pg, STEAM)
    first, ext1 = _queued_job(pg, user, store, demo_path)
    match_dem = None
    jobs = [first]
    try:
        assert worker.run_once() == "done"
        mid = _job(pg, first)["match_id"]
        match_dem = pg.execute("select dem_sha256 from matches where match_id = %s",
                               (mid,)).fetchone()["dem_sha256"]

        second, ext2 = _queued_job(pg, user, store, demo_path, ext=ext1)
        jobs.append(second)
        assert worker.run_once() == "duplicate"
        dup = _job(pg, second)
        assert dup["status"] == "duplicate" and str(dup["match_id"]) == str(mid)
        assert pg.execute("select count(*) as n from matches where dem_sha256 = %s",
                          (match_dem,)).fetchone()["n"] == 1
    finally:
        for job_id in jobs:
            dbutil.drop_job(pg, job_id)
        if match_dem:
            dbutil.drop_match(pg, match_dem)
        dbutil.drop_user(pg, user)


def test_stale_job_does_not_touch_the_demo_or_errors(env, demo_path):
    """Worker A's job was reaped and claimed by B: A must leave R2 and job_errors alone."""
    worker, store, pg = env
    user = dbutil.make_user(pg, STEAM)
    job_id, ext = _queued_job(pg, user, store, demo_path)
    try:
        job = worker.claim()
        assert job is not None
        pg.execute("update jobs set locked_by = 'other-worker' where job_id = %s", (job_id,))
        status = worker.process(job)
        assert status == "stale"
        assert _job(pg, job_id)["status"] == "running"
        assert store.has_incoming(job_id, ext)
        assert not store.head(store.failed_key(job_id, ext))
        assert pg.execute("select count(*) as n from job_errors where job_id = %s",
                          (job_id,)).fetchone()["n"] == 0
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_match_by_dem_finds_an_existing_match_only_for_the_worker(env, demo_path):
    worker, store, pg = env
    user = dbutil.make_user(pg, STEAM)
    job_id, ext = _queued_job(pg, user, store, demo_path)
    match_dem = None
    try:
        assert worker.run_once() == "done"
        job = _job(pg, job_id)
        match_dem = job["dem_sha256"]
        with worker.conn() as conn:
            found = rpc(conn, "match_by_dem", match_dem)
            missing = rpc(conn, "match_by_dem", "f" * 64)
        assert found and str(found["match_id"]) == str(job["match_id"])
        assert missing is None
    finally:
        dbutil.drop_job(pg, job_id)
        if match_dem:
            dbutil.drop_match(pg, match_dem)
        dbutil.drop_user(pg, user)


def test_reaper_requeues_a_silent_job_and_fails_after_max_attempts(pg):
    user = dbutil.make_user(pg, STEAM)
    job_id = dbutil.make_job(pg, status="running", worker=WORKER_ID, user_id=user)
    other = dbutil.make_job(pg, status="running", worker=WORKER_ID, user_id=user)
    try:
        pg.execute("""update jobs set heartbeat_at = now() - interval '10 minutes',
                             attempts = 1, max_attempts = 3 where job_id = %s""", (job_id,))
        pg.execute("""update jobs set heartbeat_at = now() - interval '10 minutes',
                             attempts = 3, max_attempts = 3 where job_id = %s""", (other,))
        pg.execute("reset role")
        set_role(pg, "api_role")
        try:
            rpc(pg, "reap_jobs")
        finally:
            pg.execute("reset role")

        requeued = _job(pg, job_id)
        assert requeued["status"] == "retry_wait" and requeued["fault"] == "infra"
        failed = _job(pg, other)
        assert failed["status"] == "failed"
        req = pg.execute("select * from upload_requests where job_id = %s", (other,)).fetchone()
        assert req["status"] == "failed"
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_job(pg, other)
        dbutil.drop_user(pg, user)
