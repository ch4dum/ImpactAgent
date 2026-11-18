"""Worker state-machine cases that do not need R2 (review R51): heartbeat loss, stale finish,
upload missing, parse-timeout retry, infra exhaustion, progress kept, fail_job p_retry.
"""

from __future__ import annotations

import uuid

import psycopg
import pytest
from psycopg.types.json import Jsonb

from iaserver.core.db import open_pool, rpc, set_role
from iaserver.core.r2 import R2Error
from iaserver.pipeline.run import InvariantError
from iaserver.worker.main import Worker
from impactagent.parse.demo import ParseTimeoutError

from . import dbutil
from .fakestore import FakeStore

pytestmark = pytest.mark.integration

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
WORKER_ID = "pytest-worker"
STEAM = "76561190000000031"


@pytest.fixture(scope="session")
def demo_path():
    d = ROOT / "scripts" / "demos"
    demos = sorted(d.glob("*.dem.bz2"), key=lambda p: p.stat().st_size) if d.is_dir() else []
    if not demos:
        pytest.skip("no demo in scripts/demos (gitignored)")
    return demos[0]


@pytest.fixture()
def env(settings, pg):
    pool = open_pool(settings.database_url_worker.get_secret_value(), "worker_role",
                     min_size=1, max_size=3)
    store = FakeStore()
    worker = Worker(settings=settings.model_copy(update={"worker_id": WORKER_ID}),
                    store=store, worker_id=WORKER_ID, pool=pool)
    worker.register()
    yield worker, store, pg
    pool.close()


def _job(pg, job_id: str) -> dict:
    return pg.execute("select * from jobs where job_id = %s", (job_id,)).fetchone()


def _queued(store, pg, user: str, demo, ext=".dem.bz2", payload: bytes | None = None):
    job_id = dbutil.make_job(pg, status="queued", worker=WORKER_ID,
                             declared_sha256=f"declared-{uuid.uuid4().hex}", ext=ext,
                             user_id=user)
    if payload is None:
        store.upload_incoming(job_id, demo, ext)
    else:
        store.put_bytes(store.incoming_key(job_id, ext), payload)
    return job_id


def test_finish_job_saying_stale_is_not_an_error(env, demo_path):
    """The job was reaped meanwhile: process returns stale and writes no job_errors."""
    worker, store, pg = env
    dbutil.drop_demo_match(pg, demo_path)
    user = dbutil.make_user(pg, STEAM)
    job_id = _queued(store, pg, user, demo_path)
    try:
        job = worker.claim()

        def stale(*args, **kwargs):
            raise psycopg.errors.RaiseException("job x is not running under worker y")

        worker.run_match_fn = lambda plain: (_ for _ in ()).throw(stale())
        assert worker.process(job) == "stale"
        assert _job(pg, job_id)["status"] == "running"
        assert store.has_incoming(job_id, ".dem.bz2")
        assert pg.execute("select count(*) as n from job_errors where job_id = %s",
                          (job_id,)).fetchone()["n"] == 0
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_missing_upload_is_input_and_fails_immediately(env):
    worker, store, pg = env
    user = dbutil.make_user(pg, STEAM)
    job_id = dbutil.make_job(pg, status="queued", worker=WORKER_ID,
                             declared_sha256=f"declared-{uuid.uuid4().hex}", ext=".dem",
                             user_id=user)
    try:
        assert worker.run_once() == "failed"
        job = _job(pg, job_id)
        assert job["status"] == "failed" and job["fault"] == "input"
        assert job["error_code"] == "upload_missing"
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_parse_timeout_retries_once_then_fails_with_the_demo_in_failed(env, demo_path):
    worker, store, pg = env
    dbutil.drop_demo_match(pg, demo_path)
    user = dbutil.make_user(pg, STEAM)

    def timeout(*args, **kwargs):
        raise ParseTimeoutError("simulated timeout")

    worker.run_match_fn = timeout
    job_id = _queued(store, pg, user, demo_path)
    try:
        assert worker.run_once() == "retry_wait"
        assert _job(pg, job_id)["status"] == "retry_wait"

        # second attempt (the reaper / next claim bumps attempts again)
        pg.execute("update jobs set status='queued', run_after=now() where job_id = %s", (job_id,))
        assert worker.run_once() == "failed"
        job = _job(pg, job_id)
        assert job["fault"] == "infra" and job["error_code"] == "parse_timeout"
        assert store.head(store.failed_key(job_id, ".dem.bz2")) is not None
        assert not store.has_incoming(job_id, ".dem.bz2")
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_exhausted_infra_job_moves_the_demo_to_failed(env, demo_path):
    worker, store, pg = env
    dbutil.drop_demo_match(pg, demo_path)
    user = dbutil.make_user(pg, STEAM)

    def boom(*args, **kwargs):
        raise R2Error("simulated network failure")

    worker.run_match_fn = boom
    job_id = _queued(store, pg, user, demo_path)
    try:
        pg.execute("update jobs set max_attempts = 1 where job_id = %s", (job_id,))
        assert worker.run_once() == "failed"
        assert store.head(store.failed_key(job_id, ".dem.bz2")) is not None
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_heartbeat_keeps_recompute_progress(env):
    worker, _store, pg = env
    user = dbutil.make_user(pg, STEAM)
    job_id = dbutil.make_job(pg, kind="recompute", status="running", worker=WORKER_ID,
                             target_version="p2-test", user_id=user)
    targets = [{"match_id": str(uuid.uuid4()), "dem_sha256": "a" * 64}]
    pg.execute("update jobs set progress = %s where job_id = %s", (Jsonb({"targets": targets}), job_id))
    try:
        assert worker.heartbeat(job_id, "computing") is True
        progress = _job(pg, job_id)["progress"]
        assert progress["targets"] == targets
        assert _job(pg, job_id)["stage"] == "computing"
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_heartbeat_returns_false_for_a_job_owned_by_someone_else(env):
    worker, _store, pg = env
    user = dbutil.make_user(pg, STEAM)
    job_id = dbutil.make_job(pg, status="running", worker="other-worker", user_id=user)
    try:
        assert worker.heartbeat(job_id, "parsing") is False
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)


def test_fail_job_p_retry_false_closes_the_job(pg):
    user = dbutil.make_user(pg, STEAM)
    job_id = dbutil.make_job(pg, status="running", worker=WORKER_ID, user_id=user)
    try:
        pg.execute("update jobs set attempts = 1, max_attempts = 3 where job_id = %s", (job_id,))
        pg.execute("reset role")
        set_role(pg, "worker_role")
        try:
            result = rpc(pg, "fail_job", job_id, WORKER_ID, "infra", "parse_timeout", "x", False)
        finally:
            pg.execute("reset role")
        assert result["status"] == "failed"
        assert _job(pg, job_id)["status"] == "failed"
    finally:
        dbutil.drop_job(pg, job_id)
        dbutil.drop_user(pg, user)
