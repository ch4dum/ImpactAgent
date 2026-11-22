"""Security regressions from review R61-R64, R69, R71, R72 (kept apart from the main API tests)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from iaserver.api import steam, supabase_admin
from iaserver.api.deps import current_user
from iaserver.api.main import create_app
from iaserver.core.db import open_pool
from iaserver.core.settings import Settings

from . import dbutil
from .fakestore import FakeStore
from .apibase import ADMIN_STEAM, CSRF, ORIGIN, STEAM, StubReader, login as _login, \
    seed_match as _seed_match, steam_query as _steam_query, steam_state, user_row as _user

pytestmark = pytest.mark.integration


def _new_app(settings, pg, bundle_dir, **overrides):
    # Pin the two values a developer's `.env` usually changes: these tests must not depend on it
    # (the CSRF guard compares Origin, and the Steam callback compares PUBLIC_API_URL).
    s = settings.model_copy(update={"frontend_origins": ORIGIN,
                                    "public_api_url": "http://localhost:8000", **overrides})
    store = FakeStore()
    pool = open_pool(s.database_url_api.get_secret_value(), "api_role", min_size=1, max_size=3)
    app = create_app(s, pool=pool, store=store, reader=StubReader(bundle_dir))
    return app, pool, store, s


def _mock_steam(monkeypatch, pg, steam_id=STEAM, found: str | None = None):
    def fake_verify(query, transport=None):
        return steam_id

    def fake_summary(steam_id, api_key, transport=None):
        return {"persona_name": "pytest-steam", "avatar_url": "http://img"}

    def fake_find(settings, steam_id, transport=None):
        return found

    def fake_create(settings, steam_id, transport=None):
        return dbutil.make_user(pg, steam_id, name="pytest-steam")

    monkeypatch.setattr(steam, "verify_openid", fake_verify)
    monkeypatch.setattr(steam, "player_summary", fake_summary)
    monkeypatch.setattr(supabase_admin, "find_user", fake_find)
    monkeypatch.setattr(supabase_admin, "create_user", fake_create)


def _callback(client, state: str | None = None, return_to: str | None = None,
              next_url: str | None = None):
    # every callback needs the single-use nonce the login route stored for this client; the test
    # client is plain http, so re-set the state cookie without the Secure flag
    state = state or steam_state(client)
    client.cookies.set("ia_openid_state", state)
    if next_url is not None:
        client.cookies.set("ia_openid_next", next_url)
    return client.get("/auth/steam/callback",
                      params=_steam_query(state, return_to=return_to),
                      follow_redirects=False)


def test_create_app_refuses_a_weak_session_secret(settings, pg, bundle_dir):
    weak = settings.model_copy(update={"session_secret": SecretStr("short")})
    with pytest.raises(RuntimeError):
        create_app(weak, pool=None, store=FakeStore(), reader=StubReader(bundle_dir))


def test_cookie_flags_cors_and_origin(settings, pg, bundle_dir, monkeypatch):
    # secure cookies: `__Host-` prefix requires Secure + Path=/ and no Domain (backend.md §8)
    app, pool, _store, s = _new_app(settings, pg, bundle_dir, cookie_secure=True)
    _mock_steam(monkeypatch, pg)
    try:
        with TestClient(app) as client:
            resp = _callback(client)
            assert resp.status_code in (302, 307)
            cookie = " ".join(resp.headers.get_list("set-cookie"))
            assert "__Host-ia_session=" in cookie
            assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
            assert "Domain=" not in cookie

            health = client.get("/health", headers={"Origin": ORIGIN})
            assert health.headers["access-control-allow-origin"] == ORIGIN
            assert health.headers["access-control-allow-credentials"] == "true"

            body = {"filename": "a.dem", "size": 10, "sha256": "a" * 64}
            assert client.post("/uploads", json=body,
                               headers={"X-IA-CSRF": "1"}).status_code == 403
            bad_origin = client.post("/uploads", json=body,
                                     headers={"X-IA-CSRF": "1",
                                              "Origin": "http://evil.example"})
            assert bad_origin.status_code == 403
    finally:
        pool.close()
        pg.execute("delete from profiles where steam_id = %s", (STEAM,))


def test_callback_rejects_state_and_return_to_mismatch(settings, pg, bundle_dir, monkeypatch):
    app, pool, _store, _s = _new_app(settings, pg, bundle_dir)
    _mock_steam(monkeypatch, pg)
    try:
        with TestClient(app) as client:
            bad_state = client.get("/auth/steam/callback", params={
                "state": "wrong",
                "openid.return_to": "http://localhost:8000/auth/steam/callback?state=wrong"})
            assert bad_state.status_code == 400

            state = steam_state(client)
            mismatch = client.get("/auth/steam/callback", params=_steam_query(
                state, return_to="http://localhost:8000/auth/steam/callback?state=other"))
            assert mismatch.status_code == 400
    finally:
        pool.close()


def test_open_redirect_is_replaced_by_the_default_origin(settings, pg, bundle_dir, monkeypatch):
    app, pool, _store, _s = _new_app(settings, pg, bundle_dir)
    _mock_steam(monkeypatch, pg)
    try:
        with TestClient(app) as client:
            resp = _callback(client, next_url="https://evil.example/steal")
            assert resp.status_code in (302, 307)
            assert resp.headers["location"].startswith(ORIGIN)

            ok = _callback(client, next_url=f"{ORIGIN}/matches/1")
            assert ok.headers["location"] == f"{ORIGIN}/matches/1"
    finally:
        pool.close()
        pg.execute("delete from profiles where steam_id = %s", (STEAM,))


def test_login_uses_an_existing_auth_user_first(settings, pg, bundle_dir, monkeypatch):
    app, pool, _store, _s = _new_app(settings, pg, bundle_dir)
    existing = dbutil.make_user(pg, STEAM, name="existing")
    _mock_steam(monkeypatch, pg, found=existing)

    def must_not_create(*args, **kwargs):
        raise AssertionError("create_user must not run when find_user found the account")

    monkeypatch.setattr(supabase_admin, "create_user", must_not_create)
    try:
        with TestClient(app) as client:
            resp = _callback(client)
            assert resp.status_code in (302, 307)
            assert client.get("/me").json()["steam_id"] == STEAM
    finally:
        pool.close()
        pg.execute("delete from profiles where steam_id = %s", (STEAM,))
        dbutil.drop_user(pg, existing)


def test_logout_and_delete_me_clear_the_session(app_env, pg, monkeypatch):
    user = _user(pg, STEAM)
    _login(app_env, user)
    calls = []
    monkeypatch.setattr(supabase_admin, "delete_user",
                        lambda settings, user_id, transport=None: calls.append(user_id))

    out = app_env.client.post("/auth/logout", headers=CSRF)
    assert out.status_code == 200
    cookie = " ".join(out.headers.get_list("set-cookie"))
    assert "ia_session=" in cookie and "Max-Age=0" in cookie

    removed = app_env.client.delete("/me", headers=CSRF)
    assert removed.status_code == 200
    assert calls == [str(user["user_id"])]
    assert pg.execute("select 1 from profiles where user_id = %s",
                      (user["user_id"],)).fetchone() is None


def test_upload_size_limit_and_quota(settings, pg, bundle_dir):
    app, pool, _store, s = _new_app(settings, pg, bundle_dir, uploads_per_day=1)
    user = _user(pg, STEAM)
    try:
        with TestClient(app) as client:
            app.dependency_overrides[current_user] = lambda: user
            too_big = {"filename": "big.dem", "size": s.max_upload_bytes + 1,
                       "sha256": "d" * 64}
            assert client.post("/uploads", json=too_big, headers=CSRF).status_code == 413

            ok = {"filename": "one.dem", "size": 10, "sha256": "e" * 64}
            assert client.post("/uploads", json=ok, headers=CSRF).status_code == 200
            second = {"filename": "two.dem", "size": 10, "sha256": "f" * 64}
            assert client.post("/uploads", json=second, headers=CSRF).status_code == 429
    finally:
        pool.close()
        pg.execute("delete from jobs where declared_sha256 in (%s, %s)", ("e" * 64, "f" * 64))
        dbutil.drop_user(pg, user["user_id"])


def test_complete_rejects_a_size_mismatch(app_env, pg):
    user = _user(pg, STEAM)
    _login(app_env, user)
    pg.execute("delete from jobs where declared_sha256 = %s", ("1" * 64,))
    body = {"filename": "size.dem", "size": 100, "sha256": "1" * 64}
    created = app_env.client.post("/uploads", json=body, headers=CSRF).json()
    job = pg.execute("select * from jobs where declared_sha256 = %s", ("1" * 64,)).fetchone()
    app_env.store.put_bytes(app_env.store.incoming_key(str(job["job_id"]), ".dem"), b"x" * 99)
    try:
        bad = app_env.client.post(f"/uploads/{created['request_id']}/complete", headers=CSRF)
        assert bad.status_code == 409
        assert "declared" in bad.json()["detail"]
    finally:
        pg.execute("delete from jobs where job_id = %s", (job["job_id"],))
        dbutil.drop_user(pg, user["user_id"])


def test_rate_limit_returns_429(settings, pg, bundle_dir):
    app, pool, _store, _s = _new_app(settings, pg, bundle_dir, rate_limit_per_minute=2)
    try:
        with TestClient(app) as client:
            assert client.get("/health").status_code == 200
            assert client.get("/health").status_code == 200
            limited = client.get("/health")
            assert limited.status_code == 429
            assert limited.headers["retry-after"] == "60"
    finally:
        pool.close()


def test_upload_budget_is_separate_and_errors_are_cors_readable(settings, pg, bundle_dir):
    app, pool, _store, s = _new_app(settings, pg, bundle_dir,
                                    rate_limit_per_minute=240,
                                    rate_limit_uploads_per_minute=1)
    user = _user(pg, STEAM)
    try:
        with TestClient(app) as client:
            app.dependency_overrides[current_user] = lambda: user
            body = {"filename": "a.dem", "size": 10, "sha256": "9" * 64}
            headers = {**CSRF}
            first = client.post("/uploads", json=body, headers=headers)
            assert first.status_code == 200
            limited = client.post("/uploads", json={**body, "sha256": "8" * 64}, headers=headers)
            assert limited.status_code == 429
            assert limited.headers["access-control-allow-origin"] == ORIGIN
            # polling GET /uploads/{id} never consumes the upload budget
            for _ in range(5):
                assert client.get(f"/uploads/{first.json()['request_id']}").status_code == 200
    finally:
        pool.close()
        pg.execute("delete from jobs where declared_sha256 in (%s, %s)", ("9" * 64, "8" * 64))
        dbutil.drop_user(pg, user["user_id"])


def test_client_ip_only_trusts_configured_proxies(settings):
    from types import SimpleNamespace

    from iaserver.api.ratelimit import RateLimiter, client_ip

    request = SimpleNamespace(client=SimpleNamespace(host="172.28.0.5"),
                              headers={"cf-connecting-ip": "203.0.113.7"})
    assert client_ip(request, settings.model_copy(
        update={"trusted_proxy_ips": "172.28.0.0/24"})) == "203.0.113.7"
    assert client_ip(request, settings.model_copy(update={"trusted_proxy_ips": ""})) == "172.28.0.5"

    limiter = RateLimiter(2)
    assert limiter.allow("a", now=0.0) and limiter.allow("a", now=0.1)
    assert not limiter.allow("a", now=0.2)
    assert limiter.allow("a", now=61.0)   # window moved


def test_create_user_survives_a_concurrent_creation(settings):
    import httpx

    from iaserver.api import supabase_admin

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(409, json={"msg": "User already registered"})
        return httpx.Response(200, json={"users": [{
            "id": "11111111-1111-1111-1111-111111111111",
            "email": f"{STEAM}@steam.invalid",
            "user_metadata": {"steam_id": STEAM}}]})

    transport = httpx.MockTransport(handler)
    hermetic = settings.model_copy(update={
        "supabase_url": "http://supabase.test",
        "supabase_service_role_key": SecretStr("test-key")})
    got = supabase_admin.create_user(hermetic, STEAM, transport=transport)
    assert got == "11111111-1111-1111-1111-111111111111"
    assert supabase_admin.find_user(hermetic, STEAM, transport=transport) == got


def test_profile_without_matches_works_until_redacted(app_env, pg):
    """R82: a fresh profile has no matches but is still readable; redaction then hides it."""
    user = _user(pg, STEAM)
    try:
        assert app_env.client.get(f"/players/{STEAM}").status_code == 200
        _login(app_env, user)
        result = app_env.client.post("/me/redact", headers=CSRF).json()
        assert result["job_id"] is None          # no matches -> no rewrite job (R91)
        assert app_env.client.get(f"/players/{STEAM}").status_code == 404
    finally:
        pg.execute("delete from redactions where steam_id = %s", (STEAM,))
        pg.execute("delete from jobs where kind = 'redact' and progress ->> 'steam_ids' like %s",
                   (f"%{STEAM}%",))
        dbutil.drop_user(pg, user["user_id"])


def test_rate_limiter_prunes_idle_keys():
    from iaserver.api.ratelimit import RateLimiter

    limiter = RateLimiter(5)
    for i in range(10):
        limiter.allow(f"ip-{i}", now=0.0)
    assert len(limiter._hits) == 10
    # a minute later every old key is idle: the next call prunes them
    limiter.MAX_KEYS = 3
    limiter.allow("new", now=120.0)
    assert len(limiter._hits) <= 2


def test_match_payload_does_not_leak_the_demo_hash(app_env, pg, bundle_dir):
    _payload, match_id = _seed_match(pg, bundle_dir)
    try:
        got = app_env.client.get(f"/matches/{match_id}").json()["match"]
        assert "dem_sha256" not in got and "fingerprint" not in got
    finally:
        pg.execute("delete from matches where match_id = %s", (match_id,))


def test_redaction_hides_all_read_paths(app_env, pg, bundle_dir):
    user = _user(pg, STEAM)
    payload, match_id = _seed_match(pg, bundle_dir)
    player = payload["players"][0]["steam_id"]
    pg.execute("insert into user_matches (user_id, match_id) values (%s, %s) on conflict do nothing",
               (user["user_id"], match_id))
    pg.execute("delete from profiles where steam_id = %s", (player,))
    pg.execute("update profiles set steam_id = %s where user_id = %s", (player, user["user_id"]))
    _login(app_env, dict(pg.execute("select * from profiles where user_id = %s",
                                    (user["user_id"],)).fetchone()))
    try:
        kills_before = app_env.client.get(f"/matches/{match_id}/kills").json()["kills"]
        assert any(k["attacker_id"] == player or k["victim_id"] == player for k in kills_before)

        result = app_env.client.post("/me/redact", headers=CSRF).json()
        assert result["ok"]

        listed = app_env.client.get(f"/matches/{match_id}").json()["players"]
        assert all(p["steam_id"] != player for p in listed)
        assert app_env.client.get(f"/matches/{match_id}/players/{player}").status_code == 404
        assert app_env.client.get(f"/players/{player}").status_code == 404
        assert app_env.client.get(
            f"/matches/{match_id}/rating-breakdown?steam_id={player}").status_code == 404
        kills_after = app_env.client.get(f"/matches/{match_id}/kills").json()["kills"]
        # rows stay in the feed, only the identity is blanked (review R81)
        assert len(kills_after) == len(kills_before)
        assert all(k["attacker_id"] != player and k["victim_id"] != player
                   and k["assister_id"] != player for k in kills_after)
    finally:
        pg.execute("delete from redactions where steam_id = %s", (player,))
        pg.execute("delete from jobs where kind = 'redact' and progress ->> 'steam_ids' like %s",
                   (f"%{player}%",))
        pg.execute("update profiles set steam_id = %s where user_id = %s",
                   (STEAM, user["user_id"]))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, user["user_id"])


def test_failed_upload_hides_internal_error(app_env, pg):
    user = _user(pg, STEAM)
    _login(app_env, user)
    job = dbutil.make_job(pg, status="queued", worker="nobody", user_id=user["user_id"])
    pg.execute("""update jobs set status = 'failed', fault = 'ours', error_code = 'invariant',
                          error_message = 'Traceback: secret internal detail' where job_id = %s""",
               (job,))
    pg.execute("update upload_requests set status = 'failed' where job_id = %s", (job,))
    req = pg.execute("select * from upload_requests where job_id = %s", (job,)).fetchone()
    try:
        body = app_env.client.get(f"/uploads/{req['request_id']}").json()
        assert body["status"] == "failed"
        assert "secret internal detail" not in body["error"]["message"]
        assert body["error"]["fault"] == "ours"
    finally:
        pg.execute("delete from jobs where job_id = %s", (job,))
        dbutil.drop_user(pg, user["user_id"])


def test_admin_retry_and_recompute(app_env, pg):
    admin = _user(pg, ADMIN_STEAM, admin=True)
    _login(app_env, admin)
    try:
        job = dbutil.make_job(pg, status="failed", worker="nobody", user_id=admin["user_id"])
        pg.execute("update jobs set fault = 'input', error_code = 'bad_input' where job_id = %s",
                   (job,))
        # no demo in failed/ -> 409 with a clear message
        missing = app_env.client.post(f"/admin/jobs/{job}/retry", headers=CSRF)
        assert missing.status_code in (409, 404)

        bad_id = app_env.client.get("/admin/jobs/not-a-uuid")
        assert bad_id.status_code == 400

        # a retry with the demo still in failed/ goes back to the queue
        ingest = dbutil.make_job(pg, status="queued", worker="nobody",
                                 user_id=admin["user_id"])
        pg.execute("update jobs set status = 'failed', fault = 'ours' where job_id = %s",
                   (ingest,))
        app_env.store.put_bytes(app_env.store.failed_key(ingest, ".dem"), b"PBDEMS2" + b"x" * 8)
        app_env.store.put_json(app_env.store.key("failed", ingest, "error.json"),
                               {"code": "invariant"})
        retried = app_env.client.post(f"/admin/jobs/{ingest}/retry", headers=CSRF)
        assert retried.status_code == 200 and retried.json()["status"] == "queued"
        assert pg.execute("select status from jobs where job_id = %s",
                          (ingest,)).fetchone()["status"] == "queued"
        pg.execute("delete from jobs where job_id = %s", (ingest,))

        payload, match_id = _seed_match(pg, app_env.app.state.reader.bundle_dir)
        queued = app_env.client.post("/admin/recompute", json={"match_ids": [match_id]},
                                     headers=CSRF)
        assert queued.status_code == 200 and queued.json()["matches"] == 1
    finally:
        pg.execute("delete from jobs where kind = 'recompute' and progress ->> 'targets' like %s",
                   (f"%{match_id}%",))
        pg.execute("delete from jobs where job_id = %s", (job,))
        pg.execute("delete from matches where match_id = %s", (match_id,))
        dbutil.drop_user(pg, admin["user_id"])

