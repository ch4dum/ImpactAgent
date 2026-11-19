"""3.10: recompute through the worker, with several targets and a rollback (backend.md §6, §12).

FakeStore keeps it fast: the recompute itself runs on the real bundle folder.
"""

from __future__ import annotations

import json
import shutil
import uuid

import pytest
from psycopg.types.json import Jsonb

from iaserver.core.db import open_pool, rpc, set_role
from iaserver.pipeline import rows
from iaserver.pipeline.bundle import read_bundle
from iaserver.worker.main import Worker

from . import dbutil
from .fakestore import FakeStore

pytestmark = pytest.mark.integration

WORKER_ID = "pytest-worker"
STEAM = "76561190000000051"


@pytest.fixture()
def env(settings, pg, bundle_dir):
    pool = open_pool(settings.database_url_worker.get_secret_value(), "worker_role",
                     min_size=1, max_size=3)
    store = FakeStore()
    worker = Worker(settings=settings.model_copy(update={"worker_id": WORKER_ID}),
                    store=store, worker_id=WORKER_ID, pool=pool)
    worker.register()
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    store.upload_bundle(bundle_dir, manifest["dem_sha256"])
    yield worker, store, pg, bundle_dir, manifest
    pool.close()


def _seed(pg, bundle_dir, manifest, demo_sha: str | None = None) -> str:
    b = read_bundle(bundle_dir, layers=("events", "derived"))
    payload = rows.bundle_payload(b["manifest"], b["events"], b["derived"],
                                  versions=b["manifest"]["versions"])
    if demo_sha:
        payload["match"]["dem_sha256"] = demo_sha
    user = dbutil.make_user(pg, STEAM)
    job = dbutil.make_job(pg, status="running", worker="pytest-recompute", user_id=user,
                          declared_sha256=f"declared-{uuid.uuid4().hex}")
    pg.execute("reset role")
    set_role(pg, "worker_role")
    try:
        result = rpc(pg, "finish_job", job, "pytest-recompute", Jsonb(payload))
    finally:
        pg.execute("reset role")
    pg.execute("delete from jobs where job_id = %s", (job,))
    dbutil.drop_user(pg, user)
    return str(result["match_id"])


def _recompute_job(pg, targets: list[dict], rollback_to: str | None = None) -> str:
    progress = {"targets": targets}
    if rollback_to:
        progress["rollback"] = True
        for t in progress["targets"]:
            t["rollback_to"] = rollback_to
    job = pg.execute(
        """insert into jobs (kind, status, target_version, progress)
           values ('recompute', 'queued', %s, %s) returning job_id""",
        (rollback_to, Jsonb(progress))).fetchone()["job_id"]
    return str(job)


def test_recompute_updates_the_version_and_artifacts(env, pg, bundle_dir):
    manifest = read_bundle(bundle_dir, layers=("events",))["manifest"]
    worker, store, _pg, _bd, _m = env
    dem_sha = manifest["dem_sha256"]
    match_id = _seed(pg, bundle_dir, manifest)
    job_id = _recompute_job(pg, [{"match_id": match_id, "dem_sha256": dem_sha,
                                  "parse_version": manifest["versions"]["parse_version"]}])
    try:
        assert worker.run_once() == "done"
        version = pg.execute("select pipeline_version from matches where match_id = %s",
                             (match_id,)).fetchone()["pipeline_version"]
        assert version == manifest["pipeline_version"]

        artifacts = pg.execute("select * from match_artifacts where match_id = %s and layer = "
                               "'derived'", (match_id,)).fetchall()
        assert any(a["version"] == version for a in artifacts)
        stored = store.bundle_manifest(dem_sha)
        assert stored["layers"]["derived"]["prefix"] == f"derived/{version}"
    finally:
        pg.execute("delete from jobs where job_id = %s", (job_id,))
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_recompute_rolls_back_to_an_existing_derived_prefix(env, pg, bundle_dir):
    manifest = read_bundle(bundle_dir, layers=("events",))["manifest"]
    worker, store, _pg, _bd, _m = env
    dem_sha = manifest["dem_sha256"]
    match_id = _seed(pg, bundle_dir, manifest)
    good = manifest["pipeline_version"]
    old = "p2-m00000000-wp2-c00000000-is1"
    pg.execute("insert into pipeline_versions (version, parse_version, metrics_version) "
               "values (%s, 'p2', 'm00000000') on conflict do nothing", (old,))
    pg.execute("update matches set pipeline_version = %s where match_id = %s", (old, match_id))

    job_id = _recompute_job(pg, [{"match_id": match_id, "dem_sha256": dem_sha}],
                            rollback_to=good)
    try:
        assert worker.run_once() == "done"
        assert pg.execute("select pipeline_version from matches where match_id = %s",
                          (match_id,)).fetchone()["pipeline_version"] == good
        art = pg.execute("select * from match_artifacts where match_id = %s and layer = 'derived' "
                         "and version = %s", (match_id, good)).fetchone()
        assert art is not None and art["bytes"] > 0
    finally:
        pg.execute("delete from jobs where job_id = %s", (job_id,))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from pipeline_versions where version = %s", (old,))


def test_recompute_with_two_targets_keeps_both_artifacts(env, pg, bundle_dir, tmp_path):
    manifest = read_bundle(bundle_dir, layers=("events",))["manifest"]
    worker, store, _pg, _bd, _m = env
    first_sha = manifest["dem_sha256"]
    # a second copy of the same bundle under another dem_sha (as if it were another match)
    second_sha = "b" * 64
    copy = tmp_path / "second"
    shutil.copytree(bundle_dir, copy)
    copy_manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    copy_manifest["dem_sha256"] = second_sha
    (copy / "manifest.json").write_text(json.dumps(copy_manifest), encoding="utf-8")
    store.upload_bundle(copy, second_sha)

    m1 = _seed(pg, bundle_dir, manifest)
    m2 = _seed(pg, bundle_dir, manifest, demo_sha=second_sha)
    job_id = _recompute_job(pg, [
        {"match_id": m1, "dem_sha256": first_sha,
         "parse_version": manifest["versions"]["parse_version"]},
        {"match_id": m2, "dem_sha256": second_sha,
         "parse_version": manifest["versions"]["parse_version"]},
    ])
    try:
        assert worker.run_once() == "done"
        for match_id in (m1, m2):
            arts = pg.execute("select * from match_artifacts where match_id = %s and layer = "
                              "'derived'", (match_id,)).fetchall()
            assert arts and all(a["bytes"] > 0 for a in arts)
    finally:
        pg.execute("delete from jobs where job_id = %s", (job_id,))
        pg.execute("delete from matches where match_id = any(%s::uuid[])", ([m1, m2],))


def test_rollback_rejects_a_version_with_missing_files(env, pg, bundle_dir):
    """R115/R116: the target artifact must list every file that is actually in R2."""
    worker, store, _pg, _bd, _m = env
    manifest = read_bundle(bundle_dir, layers=("events",))["manifest"]
    dem_sha = manifest["dem_sha256"]
    match_id = _seed(pg, bundle_dir, manifest)
    old = "p2-m22222222-wp2-c22222222-is1"
    pg.execute("""insert into match_artifacts (match_id, layer, version, r2_prefix, bytes, files)
                  values (%s, 'derived', %s, %s, 1, %s)""",
               (match_id, old, f"derived/{old}",
                Jsonb({"missing.parquet": {"bytes": 1, "sha256": "x"}})))
    store.put_bytes(f"{store.bundle_prefix(dem_sha)}/derived/{old}/other.parquet", b"x")
    job_id = _recompute_job(pg, [{"match_id": match_id, "dem_sha256": dem_sha}],
                            rollback_to=old)
    try:
        assert worker.run_once() == "failed"
        assert pg.execute("select fault from jobs where job_id = %s",
                          (job_id,)).fetchone()["fault"] == "ours"
    finally:
        pg.execute("delete from jobs where job_id = %s", (job_id,))
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_rollback_keeps_the_current_version_and_hashes_files(env, pg, bundle_dir):
    """R76/R112: a rollback repoints one match, leaves is_current alone and the artifact
    carries sha256 / rows for every file."""
    worker, store, _pg, _bd, _m = env
    manifest = read_bundle(bundle_dir, layers=("events",))["manifest"]
    dem_sha = manifest["dem_sha256"]
    version = manifest["pipeline_version"]
    match_id = _seed(pg, bundle_dir, manifest)
    current = "p3-m11111111-wp2-c11111111-is1"
    pg.execute("update pipeline_versions set is_current = false where is_current")
    pg.execute("insert into pipeline_versions (version, parse_version, metrics_version, is_current) "
               "values (%s, 'p3', 'm0', true) on conflict (version) do update set is_current = true",
               (current,))
    job_id = _recompute_job(pg, [{"match_id": match_id, "dem_sha256": dem_sha}],
                            rollback_to=version)
    try:
        assert worker.run_once() == "done"
        assert pg.execute("select pipeline_version from matches where match_id = %s",
                          (match_id,)).fetchone()["pipeline_version"] == version
        assert pg.execute("select is_current from pipeline_versions where version = %s",
                          (current,)).fetchone()["is_current"] is True
        art = pg.execute("select * from match_artifacts where match_id = %s and layer = 'derived' "
                         "and version = %s", (match_id, version)).fetchone()
        assert art is not None and art["bytes"] > 0
        for name, info in art["files"].items():
            assert info["sha256"] and info["bytes"] > 0
        assert any(i.get("rows", 0) and i["rows"] > 0 for i in art["files"].values())
    finally:
        pg.execute("delete from jobs where job_id = %s", (job_id,))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from pipeline_versions where version = %s", (current,))
