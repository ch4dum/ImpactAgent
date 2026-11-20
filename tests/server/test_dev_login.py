"""The simulated dev login: enabled only for `ENV=development` on a loopback host.

The frontend hides the button in a production build, but the API is the real gate — these tests
post the endpoint directly, including from a non-local Host.
"""

from __future__ import annotations

import pytest

from iaserver.api.routes.auth import DEV_STEAM_ID

from . import dbutil
from .apibase import CSRF

pytestmark = pytest.mark.integration

DEV_HEADERS = {**CSRF, "host": "127.0.0.1"}


def _with_env(app_env, value: str):
    app_env.app.state.settings = app_env.settings.model_copy(update={"env": value})
    return app_env


def test_production_disables_the_dev_login(app_env, pg):
    user_id = dbutil.make_user(pg, DEV_STEAM_ID, name="dev player")
    try:
        env = _with_env(app_env, "production")
        response = env.client.post("/auth/dev-login", headers=DEV_HEADERS)
        assert response.status_code == 404
        assert "set-cookie" not in response.headers
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_signs_in_on_a_loopback_host(app_env, pg):
    user_id = dbutil.make_user(pg, DEV_STEAM_ID, name="dev player")
    try:
        env = _with_env(app_env, "development")
        response = env.client.post("/auth/dev-login", headers=DEV_HEADERS)
        assert response.status_code == 200 and response.json()["steam_id"] == DEV_STEAM_ID
        assert env.settings.cookie_name in response.cookies
        me = env.client.get("/me").json()          # the client keeps the cookie
        assert me["steam_id"] == DEV_STEAM_ID and me["persona_name"] == "dev player"
        assert str(me["user_id"]) == str(user_id)
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_refuses_a_non_local_host(app_env, pg):
    user_id = dbutil.make_user(pg, DEV_STEAM_ID, name="dev player")
    try:
        env = _with_env(app_env, "development")
        for host in ("impactagent.example", "192.168.1.20", "localhost.evil.example"):
            response = env.client.post("/auth/dev-login", headers={**CSRF, "host": host})
            assert response.status_code == 404, host
    finally:
        dbutil.drop_user(pg, user_id)


def test_development_needs_the_seeded_profile(app_env, pg):
    pg.execute("delete from profiles where steam_id = %s", (DEV_STEAM_ID,))
    env = _with_env(app_env, "development")
    response = env.client.post("/auth/dev-login", headers=DEV_HEADERS)
    assert response.status_code == 409
    assert "seed_dev" in response.json()["detail"]
