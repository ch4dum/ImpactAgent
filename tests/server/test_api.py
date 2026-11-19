"""3.6-3.8: upload flow, auth / CSRF, read endpoints, privacy and admin (backend.md §12).

Fast: FakeStore replaces R2 and a stub parquet reader replaces DuckDB, so only the local
Supabase is needed. The heavy end-to-end upload (real demo through R2) is test_worker.py.
The app fixtures live in conftest.py; shared helpers in apibase.py.
"""

from __future__ import annotations

import uuid

import pytest

from iaserver.api import steam, supabase_admin

from . import dbutil
from .apibase import ADMIN_STEAM, CSRF, ORIGIN, STEAM, login as _login, \
    seed_match as _seed_match, user_row as _user

pytestmark = pytest.mark.integration


def test_meta_endpoints(app_env):
    assert app_env.client.get("/health").json()["ok"] is True
    version = app_env.client.get("/version").json()
    assert version["pipeline_version"].startswith("p2-")
    registry = app_env.client.get("/registry").json()["metrics"]
    assert len(registry) == 56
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
        by_steam = {p["steam_id"]: p for p in got["players"]}
        for p in payload["players"]:
            assert by_steam[p["steam_id"]]["adr"] == pytest.approx(p["adr"], rel=1e-5)
        assert app_env.client.get(f"/matches/{match_id}/rounds").json()["rounds"][0]["round_no"] == 1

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
    state = "nonce-123"
    client.cookies.set("ia_openid_state", state)
    # §8: return_to must be exactly the URL the server would have sent
    params = {"state": state,
              "openid.return_to": f"http://localhost:8000/auth/steam/callback?state={state}",
              "openid.claimed_id": f"https://steamcommunity.com/openid/id/{STEAM}"}
    resp = client.get("/auth/steam/callback", params=params, follow_redirects=False)
    assert resp.status_code in (302, 307), resp.text
    token = resp.cookies.get("ia_session") or client.cookies.get("ia_session")
    assert token

    me = client.get("/me").json()
    assert me["steam_id"] == STEAM and me["persona_name"] == "pytest-steam"
    pg.execute("delete from profiles where steam_id = %s", (STEAM,))
    if seen.get("user_id"):
        dbutil.drop_user(pg, seen["user_id"])
