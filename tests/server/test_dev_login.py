"""The simulated dev login: enabled only for `ENV=development` on a loopback host.

The frontend hides the button in a production build, but the API is the real gate — these tests
post the endpoint directly, including from a non-local Host. Every test uses its own steam id
(`settings.dev_steam_id`), so a real profile seeded by `scripts/seed_dev.py` is never touched.
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from . import dbutil
from .apibase import CSRF

pytestmark = pytest.mark.integration

TEST_DEV_STEAM = "76561190000001234"
DEV_HEADERS = {**CSRF, "host": "127.0.0.1"}


def _client(app_env, *, env: str = "development", loopback_peer: bool = True) -> TestClient:
    """A client whose socket peer is loopback by default (Starlette's default is `testclient`)."""
    app_env.app.state.settings = app_env.settings.model_copy(
        update={"env": env, "dev_steam_id": TEST_DEV_STEAM})
    client = TestClient(app_env.app, client=("127.0.0.1", 50000) if loopback_peer
                        else ("10.9.8.7", 50000))
    return client


def test_production_disables_the_dev_login(app_env, pg):
    user_id = dbutil.make_user(pg, TEST_DEV_STEAM, name="dev player")
    try:
        client = _client(app_env, env="production")
        response = client.post("/auth/dev-login", headers=DEV_HEADERS)
        assert response.status_code == 404
        assert "set-cookie" not in response.headers
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_signs_in_on_a_loopback_host(app_env, pg):
    user_id = dbutil.make_user(pg, TEST_DEV_STEAM, name="dev player")
    try:
        client = _client(app_env)
        response = client.post("/auth/dev-login", headers=DEV_HEADERS)
        assert response.status_code == 200 and response.json()["steam_id"] == TEST_DEV_STEAM
        assert app_env.app.state.settings.cookie_name in response.cookies
        me = client.get("/me").json()              # the client keeps the cookie
        assert me["steam_id"] == TEST_DEV_STEAM and me["persona_name"] == "dev player"
        assert str(me["user_id"]) == str(user_id)
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_accepts_an_ipv6_loopback_host(app_env, pg):
    user_id = dbutil.make_user(pg, TEST_DEV_STEAM, name="dev player")
    try:
        response = _client(app_env).post("/auth/dev-login", headers={**CSRF, "host": "[::1]:8010"})
        assert response.status_code == 200
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_refuses_a_non_local_host(app_env, pg):
    user_id = dbutil.make_user(pg, TEST_DEV_STEAM, name="dev player")
    try:
        client = _client(app_env)
        for host in ("impactagent.example", "192.168.1.20", "localhost.evil.example"):
            response = client.post("/auth/dev-login", headers={**CSRF, "host": host})
            assert response.status_code == 404, host
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_refuses_a_non_loopback_peer(app_env, pg):
    """A loopback Host header is not enough: the socket peer must be local too."""
    user_id = dbutil.make_user(pg, TEST_DEV_STEAM, name="dev player")
    try:
        client = _client(app_env, loopback_peer=False)
        response = client.post("/auth/dev-login", headers=DEV_HEADERS)
        assert response.status_code == 404
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_needs_the_seeded_profile(app_env, pg):
    # a crashed earlier run could have left a profile (and its auth user) behind
    row = pg.execute("select user_id from profiles where steam_id = %s", (TEST_DEV_STEAM,)).fetchone()
    if row is not None:
        dbutil.drop_user(pg, str(row["user_id"]))
    response = _client(app_env).post("/auth/dev-login", headers=DEV_HEADERS)
    assert response.status_code == 409
    assert "seed_dev" in response.json()["detail"]
