"""3.3 criterion: the scoreboard read from Postgres equals `compute_match_metrics` (backend.md §12).

Runs against the local Supabase (`supabase start`); skipped when there is none. The payload is
written through `finish_job` as `worker_role`, i.e. the same path the worker uses.
"""

from __future__ import annotations

import uuid

import pytest
from psycopg.types.json import Jsonb

from iaserver.core.db import rpc, set_role
from iaserver.pipeline import rows
from iaserver.pipeline.bundle import load_inputs, read_bundle

from . import dbutil

pytestmark = pytest.mark.integration

STEAM_A = "76561190000000001"
STEAM_B = "76561190000000002"


def _payload(bundle_dir):
    b = read_bundle(bundle_dir, layers=("events", "derived"))
    return rows.bundle_payload(b["manifest"], b["events"], b["derived"],
                              versions=b["manifest"]["versions"])


def _finish_as_worker(pg, job_id: str, payload: dict, worker: str = "pytest-worker") -> dict:
    pg.execute("reset role")
    set_role(pg, "worker_role")
    try:
        result = rpc(pg, "finish_job", job_id, worker, Jsonb(payload))
    finally:
        pg.execute("reset role")
    return result


def test_finish_job_scoreboard_matches_compute_match_metrics(pg, bundle_dir):
    from impactagent.metrics.compute import compute_match_metrics

    p, _snap, _m = load_inputs(bundle_dir)
    # Pass the bundle's rating_events so compute does not need the (gitignored, absent) demo.
    rating_events = read_bundle(bundle_dir, layers=("derived",))["derived"]["rating_events"]
    expected = compute_match_metrics(p, rating_events)
    if "steam_id" in expected.columns:
        expected = expected.set_index("steam_id")

    payload = _payload(bundle_dir)
    dem_sha = payload["match"]["dem_sha256"]
    user = dbutil.make_user(pg, STEAM_A)
    dbutil.drop_match(pg, dem_sha)
    # pass the user explicitly: `make_job` otherwise falls back to "the only profile in the
    # database", which a seeded dev profile (scripts/seed_dev.py) breaks (Part C)
    job_id = dbutil.make_job(pg, upload_key=f"incoming/{uuid.uuid4()}/upload.dem",
                             declared_sha256=f"declared-{uuid.uuid4().hex}", user_id=user)
    try:
        result = _finish_as_worker(pg, job_id, payload)
        assert result["status"] == "done"
        match_id = result["match_id"]

        board = pg.execute(
            "select * from match_players where match_id = %s order by steam_id", (match_id,)
        ).fetchall()
        assert len(board) == len(expected) == 10

        for row in board:
            sid = row["steam_id"]
            exp = expected.loc[sid]
            assert row["rounds_played"] == int(exp["rounds"])
            assert row["kills"] == int(exp["kills"])
            assert row["deaths"] == int(exp["deaths"])
            assert row["assists"] == int(exp["assists"])
            # PG columns are `real` (float4, ~7 significant digits): that rounding is the only
            # allowed difference. The jsonb keeps the full float64 value.
            assert row["adr"] == pytest.approx(float(exp["adr"]), rel=1e-5)
            assert row["kast_pct"] == pytest.approx(float(exp["kast"]), rel=1e-5)
            assert row["hs_pct"] == pytest.approx(float(exp["hs_kill_pct"]), rel=1e-5)
            assert row["impact"] == pytest.approx(float(exp["impact"]), rel=1e-5)
            assert row["team"] in ("a", "b")
            assert row["map"] == p.map_name
            assert row["metrics"]["all"]["adr"][0] == pytest.approx(float(exp["adr"]), rel=1e-9)
            num, den = row["metrics"]["all"]["adr"][1], row["metrics"]["all"]["adr"][2]
            assert num / den == pytest.approx(row["metrics"]["all"]["adr"][0], rel=1e-9)
            assert row["metrics"]["all"]["ttd_ms"][1] is None

        match = pg.execute("select * from matches where match_id = %s", (match_id,)).fetchone()
        assert match["dem_sha256"] == dem_sha
        assert match["rounds_played"] == payload["match"]["rounds_played"]
        assert match["score_a"] == payload["match"]["score_a"]
        assert match["winner"] == payload["match"]["winner"]
        assert match["fingerprint"] == payload["match"]["fingerprint"]

        rounds_n = pg.execute("select count(*) as n from rounds where match_id = %s",
                              (match_id,)).fetchone()["n"]
        pr_n = pg.execute("select count(*) as n from player_rounds where match_id = %s",
                          (match_id,)).fetchone()["n"]
        assert rounds_n == payload["match"]["rounds_played"]
        assert pr_n == payload["match"]["rounds_played"] * 10
        arts = pg.execute("select layer, version from match_artifacts where match_id = %s",
                          (match_id,)).fetchall()
        assert {a["layer"] for a in arts} == {"events", "snapshot", "derived", "replay", "analysis"}

        req = pg.execute("select * from upload_requests where job_id = %s", (job_id,)).fetchone()
        assert req["status"] == "done" and str(req["match_id"]) == match_id
        um = pg.execute("select * from user_matches where match_id = %s", (match_id,)).fetchall()
        assert [str(r["user_id"]) for r in um] == [user]

        job = pg.execute("select * from jobs where job_id = %s", (job_id,)).fetchone()
        assert job["status"] == "done" and str(job["match_id"]) == match_id
        assert job["finished_at"] is not None
    finally:
        pg.execute("reset role")
        dbutil.drop_job(pg, job_id)
        dbutil.drop_match(pg, dem_sha)
        dbutil.drop_user(pg, user)


def test_second_upload_of_the_same_demo_is_a_duplicate(pg, bundle_dir):
    payload = _payload(bundle_dir)
    dem_sha = payload["match"]["dem_sha256"]
    u1 = dbutil.make_user(pg, STEAM_A)
    u2 = dbutil.make_user(pg, STEAM_B)
    dbutil.drop_match(pg, dem_sha)
    jobs = []
    try:
        j1 = dbutil.make_job(pg, upload_key=f"incoming/{uuid.uuid4()}/upload.dem",
                             declared_sha256=f"declared-{uuid.uuid4().hex}", user_id=u1)
        jobs.append(j1)
        done = _finish_as_worker(pg, j1, payload)
        assert done["status"] == "done"

        j2 = dbutil.make_job(pg, upload_key=f"incoming/{uuid.uuid4()}/upload.dem.bz2",
                             declared_sha256=f"declared-{uuid.uuid4().hex}", ext="dem.bz2",
                             user_id=u2)
        jobs.append(j2)
        dup = _finish_as_worker(pg, j2, {"status": "duplicate", "dem_sha256": dem_sha,
                                         "versions": payload["versions"]})
        assert dup["status"] == "duplicate"
        assert str(dup["match_id"]) == str(done["match_id"])

        users = {str(r["user_id"]) for r in pg.execute(
            "select user_id from user_matches where match_id = %s", (done["match_id"],))}
        assert users == {u1, u2}
        assert pg.execute("select count(*) as n from matches where dem_sha256 = %s",
                          (dem_sha,)).fetchone()["n"] == 1
    finally:
        for j in jobs:
            dbutil.drop_job(pg, j)
        dbutil.drop_match(pg, dem_sha)
        dbutil.drop_user(pg, u1)
        dbutil.drop_user(pg, u2)


def test_reingest_keeps_the_first_played_at(pg, bundle_dir):
    """R14: a second ingest of the same demo keeps the original played_at everywhere."""
    import json
    from datetime import datetime, timedelta, timezone

    payload = _payload(bundle_dir)
    dem_sha = payload["match"]["dem_sha256"]
    assert payload["match"]["played_at"] == payload["players"][0]["played_at"]
    user = dbutil.make_user(pg, STEAM_A)
    dbutil.drop_match(pg, dem_sha)
    jobs = []
    try:
        j1 = dbutil.make_job(pg, declared_sha256=f"declared-{uuid.uuid4().hex}", user_id=user)
        jobs.append(j1)
        first = _finish_as_worker(pg, j1, payload)
        stored = pg.execute("select played_at from matches where match_id = %s",
                            (first["match_id"],)).fetchone()["played_at"]
        board = pg.execute("select distinct played_at from match_players where match_id = %s",
                           (first["match_id"],)).fetchall()
        assert len(board) == 1 and board[0]["played_at"] == stored

        later = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
        payload2 = json.loads(json.dumps(payload))
        payload2["match"]["played_at"] = later
        for p in payload2["players"]:
            p["played_at"] = later
        j2 = dbutil.make_job(pg, declared_sha256=f"declared-{uuid.uuid4().hex}", user_id=user)
        jobs.append(j2)
        second = _finish_as_worker(pg, j2, payload2)
        assert str(second["match_id"]) == str(first["match_id"])

        assert pg.execute("select played_at from matches where match_id = %s",
                          (first["match_id"],)).fetchone()["played_at"] == stored
        board = pg.execute("select distinct played_at from match_players where match_id = %s",
                           (first["match_id"],)).fetchall()
        assert len(board) == 1 and board[0]["played_at"] == stored
    finally:
        for j in jobs:
            dbutil.drop_job(pg, j)
        dbutil.drop_match(pg, dem_sha)
        dbutil.drop_user(pg, user)


def test_worker_cannot_read_profiles(pg, bundle_dir):
    """worker_role reads `profiles` only through SECURITY DEFINER functions (backend.md §2.3)."""
    import psycopg

    pg.execute("reset role")
    set_role(pg, "worker_role")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            pg.execute("select count(*) from profiles")
    finally:
        pg.execute("reset role")

    set_role(pg, "worker_role")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            pg.execute("delete from profiles")
    finally:
        pg.execute("reset role")


def test_anon_sees_nothing(pg, bundle_dir):
    """RLS with no anon policy: the anon key cannot read our tables (backend.md §2.3)."""
    has_anon = pg.execute("select 1 from pg_roles where rolname = 'anon'").fetchone()
    if not has_anon:
        pytest.skip("no anon role in this database")
    pg.execute("reset role")
    pg.execute("set role anon")
    try:
        total = 0
        for table in ("matches", "match_players", "jobs", "profiles"):
            try:
                total += pg.execute(f"select count(*) as n from {table}").fetchone()["n"]
            except Exception as exc:  # noqa: BLE001 - permission denied is also fine
                assert "permission denied" in str(exc).lower()
        assert total == 0
    finally:
        pg.execute("reset role")
