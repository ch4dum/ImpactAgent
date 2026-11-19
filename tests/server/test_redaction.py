"""Redaction of the stored bundle (§9, review R65 / R80)."""

from __future__ import annotations

import json
import shutil
import uuid

import pandas as pd
import pytest
from psycopg.types.json import Jsonb

from iaserver.core.db import open_pool
from iaserver.pipeline.redact import pseudonym, redact_bundle
from iaserver.worker.main import Worker

from . import dbutil
from .apibase import seed_match, user_row
from .fakestore import FakeStore

pytestmark = pytest.mark.integration

WORKER_ID = "pytest-worker"
STEAM = "76561190000000061"


def _ids_and_names(bundle_dir):
    players = pd.read_parquet(bundle_dir / "events" / "p2" / "players.parquet")
    return str(players.iloc[0]["steam_id"]), str(players.iloc[0]["name"])


def test_redact_bundle_rewrites_parquet_meta_and_snapshot(bundle_dir, tmp_path):
    copy = tmp_path / "bundle"
    shutil.copytree(bundle_dir, copy)
    steam_id, name = _ids_and_names(copy)
    salt = "test-salt"
    changed = redact_bundle(copy, [steam_id], salt, [name])
    assert changed

    kills = pd.read_parquet(copy / "events" / "p2" / "kills.parquet")
    assert steam_id not in set(kills["attacker_id"].astype(str))
    assert pseudonym(steam_id, salt) in set(kills["attacker_id"].astype(str))

    state_ticks = pd.read_parquet(copy / "snapshot" / "p2" / "state_ticks.parquet")
    assert steam_id not in set(state_ticks["steamid"].astype(str))

    meta_path = copy / "replay" / "r2" / "meta.json"
    meta_text = meta_path.read_text(encoding="utf-8")
    assert steam_id not in meta_text and name not in meta_text

    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    for info in manifest["layers"].values():
        for fname, entry in info["files"].items():
            if fname == "kills.parquet" or fname == "state_ticks.parquet" or fname == "meta.json":
                assert entry["bytes"] > 0 and entry["sha256"]


def _worker(settings, pg):
    pool = open_pool(settings.database_url_worker.get_secret_value(), "worker_role",
                     min_size=1, max_size=3)
    worker = Worker(settings=settings.model_copy(update={"worker_id": WORKER_ID}),
                    store=FakeStore(), worker_id=WORKER_ID, pool=pool)
    worker.register()
    return worker, pool


def test_redact_job_rewrites_the_bundle_in_storage(settings, pg, bundle_dir):
    worker, pool = _worker(settings, pg)
    store = worker.store
    user = user_row(pg, STEAM)
    payload, match_id = seed_match(pg, bundle_dir)
    dem_sha = payload["match"]["dem_sha256"]
    steam_id, name = _ids_and_names(bundle_dir)
    store.upload_bundle(bundle_dir, dem_sha)

    # an old derived prefix must not survive (rollback would resurrect unredacted rows)
    old_version = "p2-m00000000-wp2-c00000000-is1"
    manifest = store.bundle_manifest(dem_sha)
    store.put_bytes(f"{store.bundle_prefix(dem_sha)}/derived/{old_version}/kills.parquet", b"old")
    manifest["derived_history"] = [{"prefix": f"derived/{old_version}"}]
    store.put_json(store.manifest_key(dem_sha), manifest)

    # only our job may be queued, otherwise run_once could claim a leftover one
    pg.execute("delete from jobs where status in ('queued', 'retry_wait') "
               "and kind in ('redact', 'recompute')")
    job = pg.execute(
        """insert into jobs (kind, status, progress) values ('redact', 'queued', %s)
           returning job_id""",
        (Jsonb({"steam_ids": [steam_id],
                "targets": [{"match_id": match_id, "dem_sha256": dem_sha, "name": name}]}),),
    ).fetchone()["job_id"]
    try:
        assert worker.run_once() == "done"
        stored = store.get_bytes(f"{store.bundle_prefix(dem_sha)}/events/p2/kills.parquet")
        import io

        kills = pd.read_parquet(io.BytesIO(stored))
        assert steam_id not in set(kills["attacker_id"].astype(str))
        assert not store.list(f"{store.bundle_prefix(dem_sha)}/derived/{old_version}/")
        meta = store.get_json(f"{store.bundle_prefix(dem_sha)}/replay/r2/meta.json")
        assert steam_id not in json.dumps(meta)
    finally:
        pg.execute("delete from jobs where job_id = %s", (job,))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()


def test_ingest_after_redaction_redacts_before_upload(settings, pg, bundle_dir):
    """A new match ingested after the player asked for redaction never reaches R2 raw (R80)."""
    worker, pool = _worker(settings, pg)
    store = worker.store
    user = user_row(pg, STEAM)
    steam_id, _name = _ids_and_names(bundle_dir)
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    demo = next((p for p in (bundle_dir.parents[2] / "scripts" / "demos").glob(
        manifest["source_name"])), None)
    if demo is None:
        pytest.skip("the demo of this bundle is not in scripts/demos")

    pg.execute("insert into redactions (steam_id, requested_by) values (%s, %s) "
               "on conflict (steam_id) do update set requested_by = excluded.requested_by",
               (steam_id, user["user_id"]))
    ext = ".dem.bz2" if demo.name.endswith(".dem.bz2") else ".dem"
    job = dbutil.make_job(pg, status="queued", worker=WORKER_ID, user_id=user["user_id"],
                          declared_sha256=f"declared-{uuid.uuid4().hex}", ext=ext)
    store.upload_incoming(job, demo, ext)
    match_dem = None
    try:
        assert worker.run_once() == "done"
        row = pg.execute("select * from jobs where job_id = %s", (job,)).fetchone()
        mid = row["match_id"]
        match_dem = row["dem_sha256"]
        stored = pd.read_parquet(__import__("io").BytesIO(
            store.get_bytes(f"{store.bundle_prefix(match_dem)}/events/p2/kills.parquet")))
        assert steam_id not in set(stored["attacker_id"].astype(str))
        assert pseudonym(steam_id, settings.require_redaction_salt()) in \
            set(stored["attacker_id"].astype(str))
        player = pg.execute("select redacted from match_players where match_id = %s and "
                            "steam_id = %s", (mid, steam_id)).fetchone()
        assert player is not None and player["redacted"] is True
    finally:
        pg.execute("delete from redactions where steam_id = %s", (steam_id,))
        pg.execute("delete from jobs where job_id = %s", (job,))
        if match_dem:
            pg.execute("delete from matches where dem_sha256 = %s", (match_dem,))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()
