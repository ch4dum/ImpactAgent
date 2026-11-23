"""3.6-3.8: upload flow, auth / CSRF, read endpoints, privacy and admin (backend.md §12).

Fast: FakeStore replaces R2 and a stub parquet reader replaces DuckDB, so only the local
Supabase is needed. The heavy end-to-end upload (real demo through R2) is test_worker.py.
The app fixtures live in conftest.py; shared helpers in apibase.py.
"""

from __future__ import annotations

import json
import uuid

import pytest
from psycopg.types.json import Jsonb

from iaserver.api import steam, supabase_admin
from iaserver.pipeline.versions import PARSE_VERSION

from . import dbutil
from .apibase import ADMIN_STEAM, CSRF, ORIGIN, STEAM, login as _login, \
    seed_match as _seed_match, steam_query, steam_state, user_row as _user

pytestmark = pytest.mark.integration


def test_meta_endpoints(app_env):
    assert app_env.client.get("/health").json()["ok"] is True
    version = app_env.client.get("/version").json()
    assert version["pipeline_version"].startswith(f"{PARSE_VERSION}-")
    registry = app_env.client.get("/registry").json()["metrics"]
    # the endpoint serves the registry itself: compare with the registry, not a hand-kept count
    from impactagent.metrics.registry import load_registry

    assert len(registry) == len(load_registry())
    assert {"id", "label", "unit", "direction"} <= set(registry[0])


def test_me_requires_a_session(app_env, pg):
    assert app_env.client.get("/me").status_code == 401
    _login(app_env, _user(pg))
    body = app_env.client.get("/me").json()
    assert body["steam_id"] == STEAM


def test_mutating_requests_need_the_csrf_header(app_env, pg):
    _login(app_env, _user(pg))
    body = {"filename": "a.dem", "size": 10, "sha256": "a" * 64}
    assert app_env.client.post("/uploads", json=body).status_code == 403
    assert app_env.client.post("/uploads", json=body, headers={"X-IA-CSRF": "1",
                                                              "Origin": "http://evil.example"}
                               ).status_code == 403


def test_upload_create_share_complete(app_env, pg):
    u1 = _user(pg, STEAM)
    u2 = _user(pg, "76561190000000043")
    pg.execute("delete from jobs where declared_sha256 = %s", ("b" * 64,))
    _login(app_env, u1)
    body = {"filename": "match.dem.bz2", "size": 1024, "sha256": "b" * 64}
    first = app_env.client.post("/uploads", json=body, headers=CSRF)
    assert first.status_code == 200
    created = first.json()
    assert created["status"] == "awaiting_upload"
    assert created["upload_url"].startswith("fake://put/")

    _login(app_env, u2)
    other = app_env.client.post("/uploads", json=body, headers=CSRF)
    assert other.status_code == 200
    # §5.3: the second requester shares the job and gets the same presigned key
    assert other.json()["upload_url"] == created["upload_url"]
    assert pg.execute("select count(*) as n from jobs where declared_sha256 = %s",
                      ("b" * 64,)).fetchone()["n"] == 1

    job = pg.execute("select * from jobs where declared_sha256 = %s", ("b" * 64,)).fetchone()
    assert job["status"] == "awaiting_upload"
    app_env.store.put_bytes(app_env.store.incoming_key(str(job["job_id"]), ".dem.bz2"), b"x" * 1024)

    done = app_env.client.post(f"/uploads/{other.json()['request_id']}/complete", headers=CSRF)
    assert done.status_code == 200 and done.json()["status"] == "processing"
    assert pg.execute("select status from jobs where job_id = %s",
                      (job["job_id"],)).fetchone()["status"] == "queued"
    status = app_env.client.get(f"/uploads/{other.json()['request_id']}").json()
    assert status["stage"] == "downloading" or status["status"] == "processing"

    mine = app_env.client.get("/me/uploads").json()["uploads"]
    assert len(mine) == 1

    pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
    dbutil.drop_user(pg, u1["user_id"])
    dbutil.drop_user(pg, u2["user_id"])


def test_known_upload_links_the_match_without_uploading(app_env, pg):
    user = _user(pg, STEAM)
    _login(app_env, user)
    payload, match_id = _seed_match(pg, app_env.app.state.reader.bundle_dir)
    sha = "c" * 64
    job = dbutil.make_job(pg, status="done", worker="pytest-api", user_id=user["user_id"],
                          declared_sha256=f"declared-{uuid.uuid4().hex}")
    pg.execute("""update jobs set upload_sha256 = %s, dem_sha256 = %s, match_id = %s,
                         finished_at = now() where job_id = %s""",
               (sha, payload["match"]["dem_sha256"], match_id, job))
    try:
        body = {"filename": "again.dem", "size": 10, "sha256": sha}
        got = app_env.client.post("/uploads", json=body, headers=CSRF).json()
        assert got["status"] == "done" and str(got["match_id"]) == match_id
        assert pg.execute("select count(*) as n from user_matches where user_id = %s and "
                          "match_id = %s", (user["user_id"], match_id)).fetchone()["n"] == 1
    finally:
        pg.execute("delete from jobs where job_id = %s", (job,))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])


def test_match_endpoints_and_profile_404(app_env, pg, bundle_dir):
    payload, match_id = _seed_match(pg, bundle_dir)
    try:
        got = app_env.client.get(f"/matches/{match_id}").json()
        assert len(got["players"]) == 10
        assert {p["label"] for p in got["players"]} == {f"P{i}" for i in range(1, 11)}
        assert got["match"]["played_at_is_upload"] is True
        by_steam = {p["steam_id"]: p for p in got["players"]}
        for p in payload["players"]:
            assert by_steam[p["steam_id"]]["adr"] == pytest.approx(p["adr"], rel=1e-5)
        rounds = app_env.client.get(f"/matches/{match_id}/rounds").json()["rounds"]
        assert rounds[0]["round_no"] == 1
        assert rounds[0]["ct_team_name"] in ("Team A", "Team B")
        assert rounds[0]["side_a"] in ("CT", "T") and rounds[0]["winner_team"] in ("a", "b")
        assert all(r["plant_site"] in (None, "A", "B") for r in rounds)

        wp = app_env.client.get(f"/matches/{match_id}/wp").json()["rounds"]
        assert wp and "t_team" in wp[0] and wp[0]["winner_team"] in ("a", "b")

        findings = app_env.client.get(f"/matches/{match_id}/findings")
        assert findings.status_code == 200
        body = findings.json()
        assert set(body["players"]) == {f"P{i}" for i in range(1, 11)}
        assert body["mvp"] in body["players"]
        for player in body["players"].values():
            assert len(player["findings"]) == 3
            for finding in player["findings"]:
                assert finding["sentence"] and finding["value"] and "value_label" in finding
            assert 1 <= len(player["suggestions"]) <= 3

        one = payload["players"][0]["steam_id"]
        player = app_env.client.get(f"/matches/{match_id}/players/{one}").json()
        assert player["player"]["steam_id"] == one and len(player["rounds"]) > 0

        assert app_env.client.get("/players/76561190000009999").status_code == 404
        unknown = app_env.client.get(f"/matches/{match_id}/players/76561190000009999")
        assert unknown.status_code == 404
        assert app_env.client.get(f"/matches/{uuid.uuid4()}").status_code == 404

        kills = app_env.client.get(f"/matches/{match_id}/kills?round_no=1").json()["kills"]
        assert kills and all(k["round_no"] == 1 for k in kills)
        breakdown = app_env.client.get(
            f"/matches/{match_id}/rating-breakdown?steam_id={one}").json()
        assert "parts" in breakdown and isinstance(breakdown["total"], float)
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_redaction_hides_the_name_immediately(app_env, pg, bundle_dir):
    user = _user(pg, STEAM)
    payload, match_id = _seed_match(pg, bundle_dir)
    # the seeded match belongs to another uploader; link our user and make our steam_id a player
    pg.execute("insert into user_matches (user_id, match_id) values (%s, %s) on conflict do nothing",
               (user["user_id"], match_id))
    player = payload["players"][0]["steam_id"]
    try:
        pg.execute("delete from profiles where steam_id = %s", (player,))
        pg.execute("update profiles set steam_id = %s where user_id = %s", (player, user["user_id"]))
        _login(app_env, dict(pg.execute("select * from profiles where user_id = %s",
                                        (user["user_id"],)).fetchone()))
        before = app_env.client.get(f"/matches/{match_id}").json()["players"]
        assert any(p["steam_id"] == player for p in before)

        result = app_env.client.post("/me/redact", headers=CSRF).json()
        assert result["ok"] and match_id in result["matches"]
        after = app_env.client.get(f"/matches/{match_id}").json()["players"]
        assert all(p["steam_id"] != player for p in after)
        assert any(p["name"].startswith("Player ") for p in after)
    finally:
        # always: a failed assertion must not leave the match / user behind (review R192)
        pg.execute("delete from redactions where steam_id = %s", (player,))
        pg.execute("delete from jobs where kind = 'redact' and progress ->> 'steam_ids' like %s",
                   (f"%{player}%",))
        pg.execute("update profiles set steam_id = %s where user_id = %s", (STEAM, user["user_id"]))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])


def test_admin_routes_need_is_admin(app_env, pg):
    user = _user(pg, ADMIN_STEAM, admin=False)
    _login(app_env, user)
    assert app_env.client.get("/admin/jobs").status_code == 403
    pg.execute("update profiles set is_admin = true where user_id = %s", (user["user_id"],))
    _login(app_env, dict(pg.execute("select * from profiles where user_id = %s",
                                    (user["user_id"],)).fetchone()))
    assert app_env.client.get("/admin/jobs").status_code == 200
    assert app_env.client.get("/admin/workers").status_code == 200
    dbutil.drop_user(pg, user["user_id"])


def test_steam_login_uses_a_mocked_openid_check(app_env, pg, monkeypatch):
    seen = {}

    def fake_verify(query, transport=None):
        seen.update(query)
        return STEAM

    def fake_summary(steam_id, api_key, transport=None):
        return {"persona_name": "pytest-steam", "avatar_url": "http://img"}

    def fake_find(settings, steam_id, transport=None):
        return None

    def fake_create(settings, steam_id, transport=None):
        uid = dbutil.make_user(pg, steam_id, name="pytest-steam")
        seen["user_id"] = uid
        return uid

    monkeypatch.setattr(steam, "verify_openid", fake_verify)
    monkeypatch.setattr(steam, "player_summary", fake_summary)
    monkeypatch.setattr(supabase_admin, "find_user", fake_find)
    monkeypatch.setattr(supabase_admin, "create_user", fake_create)
    pg.execute("delete from profiles where steam_id = %s", (STEAM,))

    client = app_env.client
    state = steam_state(client)
    # §8: return_to must be exactly the URL the server would have sent
    resp = client.get("/auth/steam/callback", params=steam_query(state),
                      follow_redirects=False)
    assert resp.status_code in (302, 307), resp.text
    token = resp.cookies.get("ia_session") or client.cookies.get("ia_session")
    assert token

    me = client.get("/me").json()
    assert me["steam_id"] == STEAM and me["persona_name"] == "pytest-steam"
    pg.execute("delete from profiles where steam_id = %s", (STEAM,))
    if seen.get("user_id"):
        dbutil.drop_user(pg, seen["user_id"])


def test_cancel_only_waits_and_only_when_alone(app_env, pg):
    """Review R67: running jobs get 409 and a shared job survives one requester leaving."""
    u1 = _user(pg, STEAM)
    u2 = _user(pg, "76561190000000044")
    _login(app_env, u1)
    sha = "7" * 64
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    body = {"filename": "cancel.dem", "size": 10, "sha256": sha}
    created = app_env.client.post("/uploads", json=body, headers=CSRF).json()
    _login(app_env, u2)
    second = app_env.client.post("/uploads", json=body, headers=CSRF).json()
    job = pg.execute("select * from jobs where declared_sha256 = %s", (sha,)).fetchone()
    try:
        canceled = app_env.client.delete(f"/uploads/{second['request_id']}", headers=CSRF)
        assert canceled.status_code == 200
        # u1 still has an active request, so the shared job stays
        assert pg.execute("select status from jobs where job_id = %s",
                          (job["job_id"],)).fetchone()["status"] == "awaiting_upload"

        pg.execute("update jobs set status = 'running' where job_id = %s", (job["job_id"],))
        _login(app_env, u1)
        assert app_env.client.delete(f"/uploads/{created['request_id']}",
                                     headers=CSRF).status_code == 409
    finally:
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        dbutil.drop_user(pg, u1["user_id"])
        dbutil.drop_user(pg, u2["user_id"])


def test_same_hash_with_another_size_is_rejected(app_env, pg):
    """Review R68: the presigned URL is signed with the job's declared size."""
    user = _user(pg, STEAM)
    _login(app_env, user)
    sha = "6" * 64
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    try:
        first = app_env.client.post("/uploads", json={"filename": "a.dem", "size": 10,
                                                     "sha256": sha}, headers=CSRF)
        assert first.status_code == 200
        bigger = app_env.client.post("/uploads", json={"filename": "a.dem", "size": 20,
                                                      "sha256": sha}, headers=CSRF)
        assert bigger.status_code == 409
    finally:
        pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
        dbutil.drop_user(pg, user["user_id"])


def test_player_metrics_follow_cross_match_rules(app_env, pg):
    """Review R70: adr is Σnum/Σden, kills is a sum, ttd is null (recompute)."""
    user = _user(pg, STEAM)
    match_ids = []
    try:
        for i in range(2):
            mid = pg.execute(
                """insert into matches (dem_sha256, map, rounds_played, played_at)
                   values (%s, 'de_dust2', 10, now() - (%s || ' minutes')::interval)
                   returning match_id""", (f"{i}" + "c" * 63, i)).fetchone()["match_id"]
            match_ids.append(mid)
            pg.execute(
                """insert into match_players (match_id, steam_id, name, team, played_at, map,
                                             rounds_played, kills, deaths, assists, metrics)
                   values (%s, %s, 'p', 'a', now() - (%s || ' minutes')::interval, 'de_dust2',
                           10, 5, 4, 1, %s)""",
                (mid, STEAM, i, Jsonb({"all": {"adr": [float(10 + i), float(100 + i), 10.0],
                                            "kills": [5, None, None],
                                            "smoke_thrown": [None, None, None],
                                            "ttd_ms": [200, None, None]}})))
        out = app_env.client.get(
            f"/players/{STEAM}/metrics?ids=adr,kills,smoke_thrown,ttd_ms").json()
        assert out["matches"] == 2
        assert out["metrics"]["adr"] == pytest.approx((100 + 101) / 20)
        assert out["metrics"]["kills"] == 10
        assert out["metrics"]["smoke_thrown"] is None
        assert out["metrics"]["ttd_ms"] is None

        page = app_env.client.get(f"/players/{STEAM}/matches?limit=1").json()
        assert len(page["matches"]) == 1 and page["next_cursor"]
        page2 = app_env.client.get(
            f"/players/{STEAM}/matches?limit=1&cursor={page['next_cursor']}").json()
        assert page2["matches"] and str(page2["matches"][0]["match_id"]) != \
            str(page["matches"][0]["match_id"])
    finally:
        for mid in match_ids:
            pg.execute("delete from matches where match_id = %s", (mid,))
        dbutil.drop_user(pg, user["user_id"])


def test_artifacts_are_pinned_to_the_current_version(app_env, pg, bundle_dir):
    """Review R66: a stale derived artifact row must not be the one the API reads."""
    payload, match_id = _seed_match(pg, bundle_dir)
    try:
        pg.execute("""insert into match_artifacts (match_id, layer, version, r2_prefix, bytes,
                                                   files)
                      values (%s, 'derived', 'p2-m00000000-wp2-c00000000-is1',
                              'derived/old-prefix', 1, '{}'::jsonb)""", (match_id,))
        pg.execute("""insert into match_artifacts (match_id, layer, version, r2_prefix, bytes,
                                                   files)
                      values (%s, 'events', 'p1', 'events/p1', 1, '{}'::jsonb)""",
                   (match_id,))
        kills = app_env.client.get(f"/matches/{match_id}/kills")
        assert kills.status_code == 200
        payload_player = payload["players"][0]["steam_id"]
        breakdown = app_env.client.get(
            f"/matches/{match_id}/rating-breakdown?steam_id={payload_player}")
        assert breakdown.status_code == 200
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_recompute_makes_one_job_per_parse_version(app_env, pg):
    """Review R76: all=true never mixes parse versions in one job."""
    admin = _user(pg, ADMIN_STEAM, admin=True)
    _login(app_env, admin)
    versions = ["p2-m00000000-wp2-c00000000-is1", "p3-m00000000-wp2-c00000000-is1"]
    match_ids = []
    # local dev data may already hold matches (the seeded dev match, Part C): count them in
    before = pg.execute("select count(*) as n from matches").fetchone()["n"]
    try:
        for i, version in enumerate(versions):
            pg.execute("""insert into pipeline_versions (version, parse_version, metrics_version)
                          values (%s, %s, 'm0') on conflict do nothing""",
                       (version, version.split("-", 1)[0]))
            mid = pg.execute(
                """insert into matches (dem_sha256, map, rounds_played, pipeline_version)
                   values (%s, 'de_dust2', 1, %s) returning match_id""",
                (f"{i}" + "d" * 63, version)).fetchone()["match_id"]
            match_ids.append(mid)
        out = app_env.client.post("/admin/recompute", json={"all": True}, headers=CSRF).json()
        assert out["matches"] == before + 2
        assert sum(job["matches"] for job in out["jobs"]) == before + 2
        assert len(out["jobs"]) == 2
        assert {j["parse_version"] for j in out["jobs"]} == {"p2", "p3"}
        for j in out["jobs"]:
            pg.execute("delete from jobs where job_id = %s", (j["job_id"],))

        bad = app_env.client.post("/admin/recompute",
                                  json={"match_ids": [str(match_ids[0])],
                                        "version": "not-a-version"}, headers=CSRF)
        assert bad.status_code == 400
    finally:
        for mid in match_ids:
            pg.execute("delete from matches where match_id = %s", (mid,))
        for version in versions:
            pg.execute("delete from pipeline_versions where version = %s", (version,))
        dbutil.drop_user(pg, admin["user_id"])


def test_match_cursor_handles_duplicate_played_at(app_env, pg):
    """R70/R112: rows sharing played_at are paginated by (played_at, match_id)."""
    import datetime

    user = _user(pg, STEAM)
    stamp = datetime.datetime.now(datetime.timezone.utc)
    match_ids = []
    try:
        for i in range(3):
            mid = pg.execute(
                """insert into matches (dem_sha256, map, rounds_played, played_at)
                   values (%s, 'de_dust2', 1, %s) returning match_id""",
                (f"{i}" + "e" * 63, stamp)).fetchone()["match_id"]
            match_ids.append(mid)
            pg.execute("""insert into match_players (match_id, steam_id, name, team, played_at,
                                                    map, rounds_played, metrics)
                          values (%s, %s, 'p', 'a', %s, 'de_dust2', 1, '{}'::jsonb)""",
                       (mid, STEAM, stamp))
        seen = []
        cursor = None
        for _ in range(4):
            url = f"/players/{STEAM}/matches?limit=1" + (f"&cursor={cursor}" if cursor else "")
            page = app_env.client.get(url).json()
            seen += [str(m["match_id"]) for m in page["matches"]]
            cursor = page["next_cursor"]
            if not cursor:
                break
        assert sorted(seen) == sorted(str(m) for m in match_ids)
    finally:
        for mid in match_ids:
            pg.execute("delete from matches where match_id = %s", (mid,))
        dbutil.drop_user(pg, user["user_id"])

    bad = app_env.client.get(f"/players/{STEAM}/matches?cursor=bm90LWEtY3Vyc29y")
    assert bad.status_code in (400, 404)


def test_cancel_waits_for_the_job_lock(app_env, pg):
    """R109/R116: cancel blocks on the job row lock and only wins after the holder commits."""
    import threading
    import time

    import psycopg

    user = _user(pg, STEAM)
    _login(app_env, user)
    sha = "5" * 64
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    created = app_env.client.post("/uploads", json={"filename": "lock.dem", "size": 10,
                                                   "sha256": sha}, headers=CSRF).json()
    job = pg.execute("select * from jobs where declared_sha256 = %s", (sha,)).fetchone()
    conn_a = psycopg.connect(app_env.settings.database_url_api.get_secret_value())
    conn_a.execute("select job_id from jobs where job_id = %s for update", (job["job_id"],))
    outcome: dict = {}

    def cancel():
        outcome["resp"] = app_env.client.delete(f"/uploads/{created['request_id']}",
                                                headers=CSRF)

    thread = threading.Thread(target=cancel)
    thread.start()
    time.sleep(1.0)
    try:
        assert thread.is_alive(), "cancel must wait for the job lock"
        # only the cancel session may be waiting, and it waits on a lock of this database
        blockers = pg.execute(
            """select a.pid from pg_stat_activity a
                join pg_locks l using (pid)
               where not l.granted
                 and a.datname = current_database()
                 and a.query like 'select * from jobs where job_id%for update%'""").fetchall()
        assert len(blockers) == 1, blockers
    finally:
        conn_a.commit()
        conn_a.close()
    thread.join(30)
    try:
        assert outcome["resp"].status_code == 200
        assert pg.execute("select status from jobs where job_id = %s",
                          (job["job_id"],)).fetchone()["status"] == "canceled"
    finally:
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        dbutil.drop_user(pg, user["user_id"])


def test_cursor_validation_rejects_bad_values(app_env, pg):
    user = _user(pg, STEAM)
    try:
        import base64

        bad_cursor = base64.urlsafe_b64encode(b"not-a-timestamp|not-a-uuid").decode()
        assert app_env.client.get(
            f"/players/{STEAM}/matches?cursor={bad_cursor}").status_code == 400
        missing = base64.urlsafe_b64encode(b"2026-01-01T00:00:00+00:00|not-a-uuid").decode()
        assert app_env.client.get(
            f"/players/{STEAM}/matches?cursor={missing}").status_code == 400
    finally:
        dbutil.drop_user(pg, user["user_id"])


def test_recompute_rollback_rejects_a_mismatched_parse_version(app_env, pg):
    admin = _user(pg, ADMIN_STEAM, admin=True)
    _login(app_env, admin)
    version = "p2-m00000000-wp2-c00000000-is1"
    match_id = None
    try:
        pg.execute("""insert into pipeline_versions (version, parse_version, metrics_version)
                      values ('p3-m00000000-wp2-c00000000-is1', 'p3', 'm0')
                      on conflict do nothing""")
        match_id = pg.execute(
            """insert into matches (dem_sha256, map, rounds_played, pipeline_version)
               values (%s, 'de_dust2', 1, 'p3-m00000000-wp2-c00000000-is1')
               returning match_id""", ("9" + "f" * 63,)).fetchone()["match_id"]
        out = app_env.client.post("/admin/recompute",
                                  json={"match_ids": [str(match_id)], "version": version},
                                  headers=CSRF)
        assert out.status_code == 400
    finally:
        if match_id:
            pg.execute("delete from matches where match_id = %s", (match_id,))
        pg.execute("delete from pipeline_versions where version = "
                   "'p3-m00000000-wp2-c00000000-is1'")
        dbutil.drop_user(pg, admin["user_id"])


def test_artifacts_pinned_response_matches_the_current_bundle(app_env, pg, bundle_dir):
    """R112/R116: the response really comes from the current prefix, not the stale row."""
    import pandas as pd

    payload, match_id = _seed_match(pg, bundle_dir)
    try:
        pg.execute("""insert into match_artifacts (match_id, layer, version, r2_prefix, bytes,
                                                   files)
                      values (%s, 'events', 'p1', 'events/p1', 1, '{}'::jsonb)""",
                   (match_id,))
        version = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))["versions"]["parse_version"]
        local = pd.read_parquet(bundle_dir / "events" / version / "kills.parquet")
        got = app_env.client.get(f"/matches/{match_id}/kills").json()["kills"]
        assert len(got) == len(local)
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_canceled_request_cannot_complete(app_env, pg):
    """R118/R119: a canceled requester cannot flip the shared job to processing again."""
    u1 = _user(pg, STEAM)
    u2 = _user(pg, "76561190000000045")
    sha = "4" * 64
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    body = {"filename": "shared.dem", "size": 10, "sha256": sha}
    _login(app_env, u1)
    a = app_env.client.post("/uploads", json=body, headers=CSRF).json()
    _login(app_env, u2)
    b = app_env.client.post("/uploads", json=body, headers=CSRF).json()
    job = pg.execute("select * from jobs where declared_sha256 = %s", (sha,)).fetchone()
    try:
        _login(app_env, u1)
        assert app_env.client.delete(f"/uploads/{a['request_id']}", headers=CSRF).status_code == 200
        app_env.store.put_bytes(app_env.store.incoming_key(str(job["job_id"]), ".dem"),
                                b"x" * 10)
        _login(app_env, u2)
        assert app_env.client.post(f"/uploads/{b['request_id']}/complete",
                                   headers=CSRF).status_code == 200
        _login(app_env, u1)
        # u1's request is canceled: completing it must not touch the job again
        late = app_env.client.post(f"/uploads/{a['request_id']}/complete", headers=CSRF)
        assert late.status_code == 409
        assert pg.execute("select status from upload_requests where request_id = %s",
                          (a["request_id"],)).fetchone()["status"] == "canceled"
    finally:
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        dbutil.drop_user(pg, u1["user_id"])
        dbutil.drop_user(pg, u2["user_id"])


def test_complete_rechecks_the_request_under_the_lock(app_env, pg):
    """R122: a request canceled while complete waits for the job lock is not revived."""
    import threading
    import time

    import psycopg

    user = _user(pg, STEAM)
    _login(app_env, user)
    sha = "0" * 63 + "7"
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    created = app_env.client.post("/uploads", json={"filename": "late.dem", "size": 10,
                                                   "sha256": sha}, headers=CSRF).json()
    job = pg.execute("select * from jobs where declared_sha256 = %s", (sha,)).fetchone()
    app_env.store.put_bytes(app_env.store.incoming_key(str(job["job_id"]), ".dem"), b"x" * 10)
    conn_a = psycopg.connect(app_env.settings.database_url_api.get_secret_value())
    conn_a.execute("select job_id from jobs where job_id = %s for update", (job["job_id"],))
    outcome: dict = {}

    def complete():
        outcome["resp"] = app_env.client.post(f"/uploads/{created['request_id']}/complete",
                                              headers=CSRF)

    thread = threading.Thread(target=complete)
    thread.start()
    time.sleep(1.0)
    try:
        assert thread.is_alive(), "complete must wait for the job lock"
        blockers = pg.execute(
            """select a.pid from pg_stat_activity a
                join pg_locks l using (pid)
               where not l.granted
                 and a.datname = current_database()
                 and a.query like 'select * from jobs where job_id%for update%'""").fetchall()
        assert len(blockers) == 1, blockers
        pg.execute("update upload_requests set status = 'canceled' where request_id = %s",
                   (created["request_id"],))
    finally:
        conn_a.commit()
        conn_a.close()
    thread.join(30)
    try:
        assert outcome["resp"].status_code == 409
        assert pg.execute("select status from jobs where job_id = %s",
                          (job["job_id"],)).fetchone()["status"] == "awaiting_upload"
        assert pg.execute("select status from upload_requests where request_id = %s",
                          (created["request_id"],)).fetchone()["status"] == "canceled"
    finally:
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        dbutil.drop_user(pg, user["user_id"])


def test_new_upload_after_cancel_creates_a_new_job(app_env, pg):
    """R119: the canceled job is not reused for a later upload of the same bytes."""
    user = _user(pg, STEAM)
    _login(app_env, user)
    sha = "3" * 64
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    body = {"filename": "again.dem", "size": 10, "sha256": sha}
    first = app_env.client.post("/uploads", json=body, headers=CSRF).json()
    old = pg.execute("select * from jobs where declared_sha256 = %s", (sha,)).fetchone()
    try:
        assert app_env.client.delete(f"/uploads/{first['request_id']}",
                                     headers=CSRF).status_code == 200
        second = app_env.client.post("/uploads", json=body, headers=CSRF)
        assert second.status_code == 200
        new_job = pg.execute("select * from jobs where declared_sha256 = %s "
                            "and status in ('awaiting_upload', 'queued')", (sha,)).fetchone()
        assert new_job is not None and str(new_job["job_id"]) != str(old["job_id"])
    finally:
        pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
        dbutil.drop_user(pg, user["user_id"])


def test_create_upload_gives_up_when_the_retry_finds_nothing(app_env, pg, monkeypatch):
    """R122: a unique-violation retry that still finds no active job answers 409, not 500."""
    import iaserver.api.repo as repo_mod

    user = _user(pg, STEAM)
    _login(app_env, user)
    sha = "1" * 63 + "1"
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    job = pg.execute(
        """insert into jobs (kind, status, ext, declared_size, declared_sha256)
           values ('ingest', 'awaiting_upload', '.dem', 10, %s) returning job_id""",
        (sha,)).fetchone()["job_id"]
    monkeypatch.setattr(repo_mod, "_active_job", lambda db, digest: None)
    try:
        out = app_env.client.post("/uploads", json={"filename": "race.dem", "size": 10,
                                                   "sha256": sha}, headers=CSRF)
        assert out.status_code == 409
        assert "retry" in out.json()["detail"]
    finally:
        pg.execute("delete from jobs where job_id = %s", (job,))
        dbutil.drop_user(pg, user["user_id"])


def test_create_upload_recovers_from_the_unique_violation_race(app_env, pg, monkeypatch):
    """R119: a race that misses `_active_job` retries and shares the existing job."""
    import iaserver.api.repo as repo_mod

    user = _user(pg, STEAM)
    _login(app_env, user)
    sha = "2" * 64
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    body = {"filename": "race.dem", "size": 10, "sha256": sha}
    first = app_env.client.post("/uploads", json=body, headers=CSRF).json()
    job = pg.execute("select * from jobs where declared_sha256 = %s", (sha,)).fetchone()
    real = repo_mod._active_job
    calls = {"n": 0}

    def flaky(db, digest):
        calls["n"] += 1
        if calls["n"] == 1:
            return None          # pretend the select missed the concurrent insert
        return real(db, digest)

    monkeypatch.setattr(repo_mod, "_active_job", flaky)
    try:
        again = app_env.client.post("/uploads", json={**body, "filename": "race2.dem"},
                                    headers=CSRF)
        assert again.status_code == 200
        assert again.json()["status"] in ("awaiting_upload", "processing")
        assert pg.execute("select count(*) as n from jobs where declared_sha256 = %s",
                          (sha,)).fetchone()["n"] == 1
    finally:
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        dbutil.drop_user(pg, user["user_id"])


def test_upload_size_mismatch_with_an_existing_job(app_env, pg):
    """R119: a job that already exists (found under lock) rejects another size."""
    user = _user(pg, STEAM)
    _login(app_env, user)
    sha = "1" * 63 + "0"
    pg.execute("delete from jobs where declared_sha256 = %s", (sha,))
    job = pg.execute(
        """insert into jobs (kind, status, ext, declared_size, declared_sha256)
           values ('ingest', 'awaiting_upload', '.dem', 10, %s) returning job_id""",
        (sha,)).fetchone()["job_id"]
    try:
        out = app_env.client.post("/uploads", json={"filename": "x.dem", "size": 20,
                                                   "sha256": sha}, headers=CSRF)
        assert out.status_code == 409
    finally:
        pg.execute("delete from jobs where job_id = %s", (job,))
        dbutil.drop_user(pg, user["user_id"])


def test_recompute_all_reports_skipped_versions(app_env, pg):
    """R119: all=true queues only matching parse versions and reports what it skipped."""
    admin = _user(pg, ADMIN_STEAM, admin=True)
    _login(app_env, admin)
    versions = {"p2-m33333333-wp2-c33333333-is1": "2" * 63,
                "p3-m33333333-wp2-c33333333-is1": "3" * 63}
    match_ids = []
    job_ids = []
    try:
        for version, digest in versions.items():
            pg.execute("""insert into pipeline_versions (version, parse_version, metrics_version)
                          values (%s, %s, 'm0') on conflict do nothing""",
                       (version, version.split("-", 1)[0]))
            mid = pg.execute(
                """insert into matches (dem_sha256, map, rounds_played, pipeline_version)
                   values (%s, 'de_dust2', 1, %s) returning match_id""",
                (digest, version)).fetchone()["match_id"]
            match_ids.append(mid)
        rollback = "p2-m44444444-wp2-c44444444-is1"
        pg.execute("""insert into pipeline_versions (version, parse_version, metrics_version)
                      values (%s, 'p2', 'm0') on conflict do nothing""", (rollback,))
        resp = app_env.client.post("/admin/recompute",
                                   json={"all": True, "version": rollback}, headers=CSRF)
        assert resp.status_code == 200, resp.text
        out = resp.json()
        job_ids = [j["job_id"] for j in out["jobs"]]
        p2_mid, p3_mid = str(match_ids[0]), str(match_ids[1])
        assert p3_mid in out["skipped"]
        assert p2_mid not in out["skipped"]
        targets = []
        for job_id in job_ids:
            progress = pg.execute("select progress from jobs where job_id = %s",
                                  (job_id,)).fetchone()["progress"]
            targets += [t["match_id"] for t in progress["targets"]]
        assert p2_mid in targets
        assert out["matches"] == len(targets)

        # explicit ids with mixed parse versions -> 400 instead of a silently partial run
        mixed = app_env.client.post("/admin/recompute",
                                    json={"match_ids": [p2_mid, p3_mid], "version": rollback},
                                    headers=CSRF)
        assert mixed.status_code == 400
        assert "do not use parse version" in mixed.json()["detail"]
    finally:
        for job_id in job_ids:
            pg.execute("delete from jobs where job_id = %s", (job_id,))
        for mid in match_ids:
            pg.execute("delete from matches where match_id = %s", (mid,))
        for version in versions:
            pg.execute("delete from pipeline_versions where version = %s", (version,))
        pg.execute("delete from pipeline_versions where version = "
                   "'p2-m44444444-wp2-c44444444-is1'")
        dbutil.drop_user(pg, admin["user_id"])
