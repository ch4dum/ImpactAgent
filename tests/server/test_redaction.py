"""Redaction of the stored bundle (§9, review R65 / R80 / R88 / R89 / R91)."""

from __future__ import annotations

import io
import json
import shutil
import uuid

import pandas as pd
import pytest
from psycopg.types.json import Jsonb

from iaserver.core.db import open_pool
from iaserver.pipeline.redact import PLAYER, pseudonym, redact_bundle
from iaserver.worker.main import Worker

from . import dbutil
from .apibase import seed_match, user_row
from .fakestore import FakeStore

pytestmark = pytest.mark.integration

WORKER_ID = "pytest-worker"
STEAM = "76561190000000061"


def _redact_job_ids(pg, steam_id: str) -> set[str]:
    rows = pg.execute("select job_id from jobs where kind = 'redact' "
                      "and progress ->> 'steam_ids' like %s", (f"%{steam_id}%",)).fetchall()
    return {str(r["job_id"]) for r in rows}


def _snapshot_redaction(pg, steam_id: str):
    return (pg.execute("select * from redactions where steam_id = %s",
                       (steam_id,)).fetchall(), _redact_job_ids(pg, steam_id))


def _hide_player(pg, steam_id: str, user_id: str) -> None:
    pg.execute("insert into redactions (steam_id, requested_by) values (%s, %s) "
               "on conflict (steam_id) do update set requested_by = excluded.requested_by",
               (steam_id, user_id))


def _restore_redaction(pg, steam_id: str, snapshot) -> None:
    """Put back the rows/jobs that existed before the test (review R136)."""
    rows, jobs = snapshot
    for job_id in _redact_job_ids(pg, steam_id) - jobs:
        pg.execute("delete from jobs where job_id = %s", (job_id,))
    pg.execute("delete from redactions where steam_id = %s", (steam_id,))
    for row in rows:
        pg.execute("""insert into redactions (steam_id, requested_by, scope, created_at,
                                             applied_at)
                      values (%s, %s, %s, %s, %s)""",
                   (row["steam_id"], row["requested_by"], row["scope"],
                    row["created_at"], row["applied_at"]))


def _version(bundle_dir) -> str:
    """The bundle's own parse version (p3 today): the tests must not pin a moving version."""
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    return manifest["versions"]["parse_version"]


def _events(bundle_dir, table: str):
    return bundle_dir / "events" / _version(bundle_dir) / f"{table}.parquet"


def _snapshot(bundle_dir, table: str):
    return bundle_dir / "snapshot" / _version(bundle_dir) / f"{table}.parquet"


def _ids_and_names(bundle_dir):
    players = pd.read_parquet(_events(bundle_dir, "players"))
    return {str(r.steam_id): str(r.name) for r in players.itertuples(index=False)}


def _worker(settings, pg):
    pool = open_pool(settings.database_url_worker.get_secret_value(), "worker_role",
                     min_size=1, max_size=3)
    worker = Worker(settings=settings.model_copy(update={"worker_id": WORKER_ID}),
                    store=FakeStore(), worker_id=WORKER_ID, pool=pool)
    worker.register()
    return worker, pool


def test_redact_table_keeps_dtype_and_nulls(bundle_dir, tmp_path):
    """R88: only matched cells change; other values keep their dtype / nullness."""
    copy = tmp_path / "bundle"
    shutil.copytree(bundle_dir, copy)
    players = _ids_and_names(copy)
    steam_id, name = next(iter(players.items()))
    changed = redact_bundle(copy, [steam_id], "test-salt", players)
    assert changed

    kills = pd.read_parquet(_events(copy, "kills"))
    assert steam_id not in set(kills["attacker_id"].astype(str))
    assert pseudonym(steam_id, "test-salt") in set(kills["attacker_id"].astype(str))
    # a null assister stays null, not the string "None"/"nan"
    assert kills["assister_id"].isna().sum() > 0

    ticks = pd.read_parquet(_snapshot(copy, "state_ticks"))
    assert steam_id not in set(ticks["steamid"].astype(str))
    # only the redacted player's rows carry the pseudonym; the rest are untouched strings
    assert ticks["steamid"].astype(str).str.startswith("7656119").sum() > 0

    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    meta_text = (copy / manifest["layers"]["replay"]["prefix"] / "meta.json").read_text(
        encoding="utf-8")
    assert steam_id not in meta_text and name not in meta_text

    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    for info in manifest["layers"].values():
        for fname, entry in info["files"].items():
            if fname in ("kills.parquet", "state_ticks.parquet", "meta.json"):
                assert entry["bytes"] > 0 and entry["sha256"]


def test_redact_bundle_does_not_touch_other_names(bundle_dir, tmp_path):
    copy = tmp_path / "bundle"
    shutil.copytree(bundle_dir, copy)
    players = _ids_and_names(copy)
    steam_id = next(iter(players))
    redact_bundle(copy, [steam_id], "salt", players)
    kills = pd.read_parquet(_events(copy, "kills"))
    assert PLAYER not in set(kills["weapon"].astype(str))  # weapon values are untouched
    assert set(kills["attacker_side"].astype(str)) <= {"CT", "T", "nan", "None", "<NA>"}


def _claim_as_running(pg, kind: str, progress: dict) -> dict:
    job_id = pg.execute(
        """insert into jobs (kind, status, stage, locked_by, locked_at, heartbeat_at, attempts,
                             progress)
           values (%s, 'running', 'downloading', %s, now(), now(), 1, %s) returning job_id""",
        (kind, WORKER_ID, Jsonb(progress))).fetchone()["job_id"]
    return pg.execute("select * from jobs where job_id = %s", (job_id,)).fetchone()


def test_redact_job_rewrites_the_bundle_in_storage(settings, pg, bundle_dir):
    worker, pool = _worker(settings, pg)
    store = worker.store
    user = user_row(pg, STEAM)
    payload, match_id = seed_match(pg, bundle_dir)
    dem_sha = payload["match"]["dem_sha256"]
    players = _ids_and_names(bundle_dir)
    steam_id, name = next(iter(players.items()))
    store.upload_bundle(bundle_dir, dem_sha)

    old_version = "p2-m00000000-wp2-c00000000-is1"
    manifest = store.bundle_manifest(dem_sha)
    store.put_bytes(f"{store.bundle_prefix(dem_sha)}/derived/{old_version}/kills.parquet", b"old")
    manifest["derived_history"] = [{"prefix": f"derived/{old_version}"}]
    store.put_json(store.manifest_key(dem_sha), manifest)

    job = _claim_as_running(pg, "redact", {
        "steam_ids": [steam_id],
        "targets": [{"match_id": match_id, "dem_sha256": dem_sha, "name": name}]})
    try:
        assert worker.process(job) == "done"
        kills = pd.read_parquet(io.BytesIO(
            store.get_bytes(f"{store.bundle_prefix(dem_sha)}/events/{_version(bundle_dir)}/kills.parquet")))
        assert steam_id not in set(kills["attacker_id"].astype(str))
        assert not store.list(f"{store.bundle_prefix(dem_sha)}/derived/{old_version}/")
        meta = store.get_json(
            f"{store.bundle_prefix(dem_sha)}/{manifest['layers']['replay']['prefix']}/meta.json")
        assert steam_id not in json.dumps(meta)
        # R161: the worker records the id -> hash mapping the API uses to label the hidden player
        mapping = pg.execute("select pseudonym from redacted_pseudonyms where steam_id = %s",
                             (steam_id,)).fetchone()
        assert mapping is not None
        assert mapping["pseudonym"] == pseudonym(steam_id, settings.require_redaction_salt())
        # R89: PG artifacts point at the new files and the dropped version is gone
        rows = pg.execute("select layer, version from match_artifacts where match_id = %s",
                          (match_id,)).fetchall()
        assert all(r["version"] != old_version for r in rows)
        assert {r["layer"] for r in rows} >= {"events", "snapshot", "derived"}
    finally:
        pg.execute("delete from redacted_pseudonyms where steam_id = %s", (steam_id,))
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()


def test_redact_job_without_targets_finishes(settings, pg):
    user = user_row(pg, STEAM)
    worker, pool = _worker(settings, pg)
    job = _claim_as_running(pg, "redact", {"steam_ids": ["76561190000009999"], "targets": []})
    try:
        assert worker.process(job) == "done"
        assert pg.execute("select status from jobs where job_id = %s",
                          (job["job_id"],)).fetchone()["status"] == "done"
    finally:
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()


def test_ingest_after_redaction_redacts_before_upload(settings, pg, bundle_dir):
    """A new match ingested after the player asked for redaction never reaches R2 raw (R80)."""
    worker, pool = _worker(settings, pg)
    store = worker.store
    user = user_row(pg, STEAM)
    players = _ids_and_names(bundle_dir)
    steam_id, name = next(iter(players.items()))
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    demo = next((p for p in (bundle_dir.parents[2] / "scripts" / "demos").glob(
        manifest["source_name"])), None)
    if demo is None:
        pytest.skip("the demo of this bundle is not in scripts/demos")

    snapshot = _snapshot_redaction(pg, steam_id)
    _hide_player(pg, steam_id, user["user_id"])
    ext = ".dem.bz2" if demo.name.endswith(".dem.bz2") else ".dem"
    job_id = dbutil.make_job(pg, status="queued", worker=WORKER_ID, user_id=user["user_id"],
                             declared_sha256=f"declared-{uuid.uuid4().hex}", ext=ext)
    store.upload_incoming(job_id, demo, ext)
    match_dem = None
    try:
        assert worker.run_once() == "done"
        row = pg.execute("select * from jobs where job_id = %s", (job_id,)).fetchone()
        match_dem = row["dem_sha256"]
        prefix = store.bundle_prefix(match_dem)
        kills = pd.read_parquet(io.BytesIO(store.get_bytes(f"{prefix}/events/{_version(bundle_dir)}/kills.parquet")))
        assert steam_id not in set(kills["attacker_id"].astype(str))
        assert pseudonym(steam_id, settings.require_redaction_salt()) in \
            set(kills["attacker_id"].astype(str))

        ticks = pd.read_parquet(io.BytesIO(
            store.get_bytes(f"{prefix}/snapshot/{_version(bundle_dir)}/state_ticks.parquet")))
        assert steam_id not in set(ticks["steamid"].astype(str))
        assert name not in set(ticks["name"].astype(str))

        stored = store.bundle_manifest(row["dem_sha256"])
        meta = store.get_json(f"{prefix}/{stored['layers']['replay']['prefix']}/meta.json")
        assert steam_id not in json.dumps(meta) and name not in json.dumps(meta)
        player = pg.execute("select redacted from match_players where match_id = %s and "
                            "steam_id = %s", (row["match_id"], steam_id)).fetchone()
        assert player is not None and player["redacted"] is True
        # R161: the mapping is recorded before the API ever serves this bundle
        mapping = pg.execute("select pseudonym from redacted_pseudonyms where steam_id = %s",
                             (steam_id,)).fetchone()
        assert mapping is not None
        assert mapping["pseudonym"] == pseudonym(steam_id, settings.require_redaction_salt())
        # R89: the stored artifact info matches the redacted files
        art = pg.execute("select bytes from match_artifacts where match_id = %s and layer = "
                         "'events'", (row["match_id"],)).fetchone()
        assert art is not None and art["bytes"] > 0
    finally:
        _restore_redaction(pg, steam_id, snapshot)
        pg.execute("delete from redacted_pseudonyms where steam_id = %s", (steam_id,))
        pg.execute("delete from jobs where job_id = %s", (job_id,))
        if match_dem:
            pg.execute("delete from matches where dem_sha256 = %s", (match_dem,))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()


def test_late_redaction_queues_a_job_from_finish_job(settings, pg, bundle_dir):
    """R90: a redaction that lands after the worker's check still gets a redact job."""
    worker, pool = _worker(settings, pg)
    user = user_row(pg, STEAM)
    players = _ids_and_names(bundle_dir)
    steam_id = next(iter(players))
    snapshot = _snapshot_redaction(pg, steam_id)
    _hide_player(pg, steam_id, user["user_id"])
    # the worker reports that it did not redact anything before uploading
    payload, match_id = seed_match(pg, bundle_dir, redacted_steam_ids=[])
    try:
        queued = (pg.execute(
            """select * from jobs where kind = 'redact' and status = 'queued'
                and progress ->> 'steam_ids' like %s""", (f"%{steam_id}%",)).fetchall())
        assert [j for j in queued if str(j["job_id"]) not in snapshot[1]], \
            "finish_job must queue a redact job for the late redaction"
    finally:
        _restore_redaction(pg, steam_id, snapshot)
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()


def test_redacted_bundle_keeps_dtype_and_recomputes(bundle_dir, tmp_path):
    """R94: uint64 stays uint64 and recompute works on the redacted bundle."""
    from iaserver.pipeline.bundle import recompute

    copy = tmp_path / "bundle"
    shutil.copytree(bundle_dir, copy)
    players = _ids_and_names(copy)
    steam_id = next(iter(players))
    ticks_path = _snapshot(copy, "state_ticks")
    before_dtype = pd.read_parquet(ticks_path)["steamid"].dtype
    redact_bundle(copy, [steam_id], "salt", players)
    ticks = pd.read_parquet(ticks_path)
    assert ticks["steamid"].dtype == before_dtype
    assert steam_id not in set(ticks["steamid"].astype(str))

    manifest = recompute(copy)
    assert manifest["pipeline_version"]
    derived = pd.read_parquet(copy / manifest["layers"]["derived"]["prefix"] /
                              "rating_events.parquet")
    assert steam_id not in set(derived["steam_id"].astype(str))


def test_duplicate_upload_does_not_queue_a_redact_job(settings, pg, bundle_dir):
    """R99/R108: the duplicate branch must never queue a rewrite (through Worker._finish)."""
    worker, pool = _worker(settings, pg)
    user = user_row(pg, STEAM)
    players = _ids_and_names(bundle_dir)
    steam_id = next(iter(players))
    snapshot = _snapshot_redaction(pg, steam_id)
    _hide_player(pg, steam_id, user["user_id"])
    payload, match_id = seed_match(pg, bundle_dir, redacted_steam_ids=[steam_id])
    job = dbutil.make_job(pg, status="running", worker=WORKER_ID, user_id=user["user_id"],
                          declared_sha256=f"declared-{uuid.uuid4().hex}")
    job_row = dict(pg.execute("select * from jobs where job_id = %s", (job,)).fetchone())
    try:
        result = worker._finish(job_row, {
            "status": "duplicate", "dem_sha256": payload["match"]["dem_sha256"],
            "upload_sha256": "e" * 64,
        })
        assert result["status"] == "duplicate"
        assert not (_redact_job_ids(pg, steam_id) - snapshot[1])
    finally:
        _restore_redaction(pg, steam_id, snapshot)
        pg.execute("delete from jobs where job_id = %s", (job,))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()


def test_late_redaction_job_carries_the_name(settings, pg, bundle_dir):
    """R95: the queued job knows the name, and a duplicate upload queues nothing new."""
    worker, pool = _worker(settings, pg)
    user = user_row(pg, STEAM)
    players = _ids_and_names(bundle_dir)
    steam_id, name = next(iter(players.items()))
    snapshot = _snapshot_redaction(pg, steam_id)
    _hide_player(pg, steam_id, user["user_id"])
    try:
        payload, match_id = seed_match(pg, bundle_dir, redacted_steam_ids=[])
        queued = [j for j in pg.execute(
            "select * from jobs where kind = 'redact' and status = 'queued' "
            "and progress ->> 'steam_ids' like %s", (f"%{steam_id}%",)).fetchall()
            if str(j["job_id"]) not in snapshot[1]]
        assert queued
        targets = queued[0]["progress"]["targets"]
        assert targets[0]["names"][steam_id] == name

        _payload2, match_id2 = seed_match(pg, bundle_dir, redacted_steam_ids=[steam_id])
        assert str(match_id2) == str(match_id)
        assert not (_redact_job_ids(pg, steam_id) - snapshot[1] - {str(queued[0]["job_id"])})
    finally:
        _restore_redaction(pg, steam_id, snapshot)
        pg.execute("delete from matches where dem_sha256 = %s",
                   (payload["match"]["dem_sha256"],))
        dbutil.drop_user(pg, user["user_id"])
        pool.close()


def test_redaction_and_ingest_are_serialised(settings, pg, bundle_dir):
    """R96: a redaction committing during finish_job is seen through the advisory lock."""
    import threading
    import time

    import psycopg
    from psycopg.types.json import Jsonb

    from iaserver.core.db import rpc

    user = user_row(pg, STEAM)
    players = _ids_and_names(bundle_dir)
    steam_id = next(iter(players))
    payload, _match_id = seed_match(pg, bundle_dir)
    dem_sha = payload["match"]["dem_sha256"]
    pg.execute("delete from matches where dem_sha256 = %s", (dem_sha,))

    job = dbutil.make_job(pg, status="running", worker="pytest-api", user_id=user["user_id"],
                          declared_sha256=f"declared-{uuid.uuid4().hex}")
    snapshot = _snapshot_redaction(pg, steam_id)
    conn_a = psycopg.connect(settings.database_url_api.get_secret_value())
    conn_a.execute("select pg_advisory_xact_lock(hashtext(%s))", (steam_id,))
    result: dict = {}

    def ingest():
        try:
            from psycopg.rows import dict_row

            with psycopg.connect(settings.database_url_worker.get_secret_value(),
                                 row_factory=dict_row) as conn:
                conn.execute("set role worker_role")
                result["out"] = rpc(conn, "finish_job", str(job), "pytest-api",
                                    Jsonb({**payload, "redacted_steam_ids": []}))
        except Exception as exc:  # noqa: BLE001
            result["err"] = exc

    thread = threading.Thread(target=ingest)
    thread.start()
    time.sleep(0.5)
    thread_still_blocked = thread.is_alive()
    conn_a.execute("insert into redactions (steam_id, requested_by) values (%s, %s)",
                   (steam_id, user["user_id"]))
    conn_a.commit()
    conn_a.close()
    thread.join(30)
    try:
        assert thread_still_blocked, "finish_job must wait for the redaction lock"
        assert "err" not in result, result.get("err")
        mid = result["out"]["match_id"]
        player = pg.execute("select redacted from match_players where match_id = %s and "
                            "steam_id = %s", (mid, steam_id)).fetchone()
        assert player is not None and player["redacted"] is True
        assert _redact_job_ids(pg, steam_id) - snapshot[1]
    finally:
        _restore_redaction(pg, steam_id, snapshot)
        pg.execute("delete from jobs where job_id = %s", (job,))
        pg.execute("delete from matches where dem_sha256 = %s", (dem_sha,))
        dbutil.drop_user(pg, user["user_id"])


def test_ingest_lock_then_redaction_sees_the_match(settings, pg, bundle_dir):
    """R99/R101/R102: finish_job (through Worker._finish) holds the lock first; the redaction
    then waits and sees the new match_players rows."""
    import threading
    import time

    import psycopg

    from iaserver.api.privacy import redact_current_user
    from iaserver.core.db import open_pool

    worker, pool = _worker(settings, pg)
    players = _ids_and_names(bundle_dir)
    steam_id = next(iter(players))
    user = user_row(pg, steam_id)
    payload, _existing = seed_match(pg, bundle_dir)
    dem_sha = payload["match"]["dem_sha256"]
    pg.execute("delete from matches where dem_sha256 = %s", (dem_sha,))

    job = dbutil.make_job(pg, status="running", worker=WORKER_ID, user_id=user["user_id"],
                          declared_sha256=f"declared-{uuid.uuid4().hex}")
    job_row = dict(pg.execute("select * from jobs where job_id = %s", (job,)).fetchone())
    snapshot = _snapshot_redaction(pg, steam_id)
    conn_a = psycopg.connect(settings.database_url_api.get_secret_value())
    conn_a.execute("select pg_advisory_xact_lock(hashtext(%s))", (steam_id,))
    api_pool = open_pool(settings.database_url_api.get_secret_value(), "api_role",
                         min_size=1, max_size=2)
    results: dict = {}
    profile = dict(pg.execute("select * from profiles where user_id = %s",
                              (user["user_id"],)).fetchone())

    def ingest():
        try:
            results["ingest"] = worker._finish(job_row, {**payload, "redacted_steam_ids": []})
        except Exception as exc:  # noqa: BLE001
            results["ingest_err"] = exc

    def redact():
        try:
            with api_pool.connection() as conn:
                results["redact"] = redact_current_user(conn, profile, settings)
        except Exception as exc:  # noqa: BLE001
            results["redact_err"] = exc

    first = threading.Thread(target=ingest)
    second = threading.Thread(target=redact)
    waiting_before = None
    waiting_after = None
    ingest_waiting = False
    redact_waiting = False
    try:
        first.start()
        time.sleep(0.5)
        ingest_waiting = first.is_alive() and "ingest" not in results
        waiting_before = pg.execute(
            "select count(*) as n from pg_locks where locktype = 'advisory' "
            "and not granted and database = (select oid from pg_database "
            "where datname = current_database())").fetchone()["n"]
        second.start()
        time.sleep(0.3)
        redact_waiting = second.is_alive() and "redact" not in results
        waiting_after = pg.execute(
            "select count(*) as n from pg_locks where locktype = 'advisory' "
            "and not granted and database = (select oid from pg_database "
            "where datname = current_database())").fetchone()["n"]
    finally:
        # always release the lock, otherwise the threads (and pytest) would hang
        conn_a.commit()
        conn_a.close()
    first.join(30)
    second.join(30)
    try:
        assert ingest_waiting, "the ingest must already wait on the lock"
        assert waiting_before == 1, waiting_before
        assert redact_waiting, "the redaction must wait on the lock"
        assert waiting_after == 2, waiting_after
        assert "ingest_err" not in results, results.get("ingest_err")
        assert "redact_err" not in results, results.get("redact_err")
        assert results["ingest"]["status"] == "done"
        mid = results["ingest"]["match_id"]
        # only the reverse order (ingest first) gives the redaction this match in its own run
        assert results["redact"]["matches"] == [str(mid)]
        queued = [j for j in pg.execute(
            "select job_id, progress from jobs where kind = 'redact' and "
            "status = 'queued' and progress ->> 'steam_ids' like %s",
            (f"%{steam_id}%",)).fetchall() if str(j["job_id"]) not in snapshot[1]]
        assert len(queued) == 1
        assert str(queued[0]["job_id"]) == results["redact"]["job_id"]
        player = pg.execute("select redacted from match_players where match_id = %s and "
                            "steam_id = %s", (mid, steam_id)).fetchone()
        assert player is not None and player["redacted"] is True
    finally:
        _restore_redaction(pg, steam_id, snapshot)
        pg.execute("delete from jobs where job_id = %s", (job,))
        pg.execute("delete from matches where dem_sha256 = %s", (dem_sha,))
        dbutil.drop_user(pg, user["user_id"])
        api_pool.close()
        pool.close()
