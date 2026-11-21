"""Steam OpenID 2.0 login (docs/design/auth-steam.md): strict checks, forged answers, replay.

The verification code runs for real here through `httpx.MockTransport`; only the Supabase Admin
calls are replaced (there is no hosted Supabase in the test environment). Local Supabase is needed
for the one-time nonce table.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from iaserver.api import steam, supabase_admin
from iaserver.api.main import create_app
from iaserver.core.db import open_pool

from . import dbutil
from .apibase import STEAM, StubReader, steam_query, steam_state
from .fakestore import FakeStore

pytestmark = pytest.mark.integration

NS = "http://specs.openid.net/auth/2.0"


def _query(**overrides) -> dict[str, str]:
    values = {
        "openid.ns": NS,
        "openid.mode": "id_res",
        "openid.op_endpoint": steam.STEAM_OPENID,
        "openid.return_to": "http://localhost:8000/auth/steam/callback?state=x",
        "openid.claimed_id": f"https://steamcommunity.com/openid/id/{STEAM}",
        "openid.identity": f"https://steamcommunity.com/openid/id/{STEAM}",
    }
    values.update(overrides)
    return values


def _valid_transport(valid: bool = True) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = f"ns:{NS}\nis_valid:{'true' if valid else 'false'}\n"
        return httpx.Response(200, text=body)

    return httpx.MockTransport(handler)


# ------------------------------------------------------------------ verify_openid (unit)
def test_a_valid_steam_answer_returns_the_steam_id():
    assert steam.verify_openid(_query(), transport=_valid_transport()) == STEAM


def test_a_forged_signature_is_rejected():
    with pytest.raises(HTTPException) as exc:
        steam.verify_openid(_query(), transport=_valid_transport(valid=False))
    assert exc.value.status_code == 401


@pytest.mark.parametrize("field,value", [
    ("openid.mode", "checkid_setup"),
    ("openid.ns", "http://specs.openid.net/auth/1.0"),
    ("openid.op_endpoint", "https://evil.example/openid/login"),
    ("openid.return_to", ""),
    ("openid.claimed_id", "http://steamcommunity.com/openid/id/" + STEAM),
    ("openid.claimed_id", "https://steamcommunity.com/openid/id/1234567890123456"),
    ("openid.claimed_id", "https://steamcommunity.com/openid/id/" + STEAM + "/extra"),
    ("openid.identity", "https://steamcommunity.com/openid/id/76561190000009999"),
])
def test_malformed_assertions_are_rejected_before_the_network(field, value):
    def no_network(request):  # the check must fail before Steam is asked
        pytest.fail(f"unexpected request to {request.url}")

    with pytest.raises(HTTPException) as exc:
        steam.verify_openid(_query(**{field: value}),
                            transport=httpx.MockTransport(no_network))
    assert exc.value.status_code == 401


def test_an_unrelated_body_line_is_not_read_as_valid():
    def handler(request):
        return httpx.Response(200, text="ns:...\nnote:is_valid:true\n")

    with pytest.raises(HTTPException) as exc:
        steam.verify_openid(_query(), transport=httpx.MockTransport(handler))
    assert exc.value.status_code == 401


def test_login_url_targets_steam_and_carries_the_realm():
    url = steam.login_url("http://localhost:8000/auth/steam/callback?state=abc", "https://api.x")
    request = httpx.URL(url)
    assert request.host == "steamcommunity.com"
    assert request.params["openid.realm"] == "https://api.x"
    assert request.params["openid.return_to"].endswith("state=abc")


# ------------------------------------------------------------------ callback (integration)
def _app(api_settings, bundle_dir, transport):
    pool = open_pool(api_settings.database_url_api.get_secret_value(), "api_role",
                     min_size=1, max_size=3)
    app = create_app(api_settings, pool=pool, store=FakeStore(),
                     reader=StubReader(bundle_dir), steam_transport=transport)
    return app, pool


def _transport(valid: bool = True) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, text=f"ns:{NS}\nis_valid:{'true' if valid else 'false'}\n")
        if str(request.url).startswith(steam.SUMMARIES):
            return httpx.Response(200, json={"response": {"players": [{
                "personaname": "pytest-steam", "avatarfull": "http://img"}]}})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _mock_admin(monkeypatch, pg, created: list[str]) -> None:
    def create(settings, steam_id, transport=None):
        user_id = dbutil.make_user(pg, steam_id, name="pytest-steam")
        created.append(user_id)
        return user_id

    monkeypatch.setattr(supabase_admin, "find_user",
                        lambda settings, steam_id, transport=None: None)
    monkeypatch.setattr(supabase_admin, "create_user", create)


def test_callback_sets_a_session_for_a_verified_assertion(api_settings, pg, bundle_dir,
                                                          monkeypatch):
    created: list[str] = []
    _mock_admin(monkeypatch, pg, created)
    app, pool = _app(api_settings, bundle_dir, _transport(valid=True))
    try:
        with TestClient(app) as client:
            state = steam_state(client)
            response = client.get("/auth/steam/callback", params=steam_query(state),
                                  follow_redirects=False)
            assert response.status_code in (302, 307), response.text
            me = client.get("/me").json()
            assert me["steam_id"] == STEAM and me["persona_name"] == "pytest-steam"
    finally:
        pool.close()
        pg.execute("delete from profiles where steam_id = %s", (STEAM,))
        for user_id in created:
            dbutil.drop_user(pg, user_id)


def test_callback_rejects_a_forged_signature_without_a_session(api_settings, pg, bundle_dir):
    app, pool = _app(api_settings, bundle_dir, _transport(valid=False))
    try:
        with TestClient(app) as client:
            state = steam_state(client)
            response = client.get("/auth/steam/callback", params=steam_query(state),
                                  follow_redirects=False)
            assert response.status_code == 401
            assert "ia_session" not in response.cookies
            assert pg.execute("select count(*) as n from profiles where steam_id = %s",
                              (STEAM,)).fetchone()["n"] == 0
    finally:
        pool.close()


def test_callback_rejects_a_malformed_claimed_id(api_settings, pg, bundle_dir):
    # Steam says the signature is valid, but the claimed_id is not a 17 digit steam id
    app, pool = _app(api_settings, bundle_dir, _transport(valid=True))
    try:
        with TestClient(app) as client:
            state = steam_state(client)
            response = client.get(
                "/auth/steam/callback",
                params=steam_query(state, claimed_id="https://steamcommunity.com/openid/id/1234"),
                follow_redirects=False)
            assert response.status_code == 401
            assert pg.execute("select count(*) as n from profiles where steam_id = %s",
                              (STEAM,)).fetchone()["n"] == 0
    finally:
        pool.close()


def test_a_replayed_callback_fails_even_with_the_cookie(api_settings, pg, bundle_dir,
                                                        monkeypatch):
    created: list[str] = []
    _mock_admin(monkeypatch, pg, created)
    app, pool = _app(api_settings, bundle_dir, _transport(valid=True))
    try:
        with TestClient(app) as client:
            state = steam_state(client)
            query = steam_query(state)
            first = client.get("/auth/steam/callback", params=query, follow_redirects=False)
            assert first.status_code in (302, 307)
            # replay the exact same callback, putting the state cookie back
            client.cookies.set("ia_openid_state", state)
            again = client.get("/auth/steam/callback", params=query, follow_redirects=False)
            assert again.status_code == 400
            assert "already used" in again.json()["detail"]
    finally:
        pool.close()
        pg.execute("delete from profiles where steam_id = %s", (STEAM,))
        for user_id in created:
            dbutil.drop_user(pg, user_id)


def test_a_rejected_return_to_still_burns_the_nonce(api_settings, pg, bundle_dir):
    """Review R170: the consumption is committed before the checks that can raise."""
    app, pool = _app(api_settings, bundle_dir, _transport(valid=True))
    try:
        with TestClient(app) as client:
            state = steam_state(client)
            bad = client.get("/auth/steam/callback",
                             params=steam_query(state, return_to=
                                                "http://localhost:8000/auth/steam/callback?state=other"),
                             follow_redirects=False)
            assert bad.status_code == 400
            client.cookies.set("ia_openid_state", state)
            again = client.get("/auth/steam/callback", params=steam_query(state),
                               follow_redirects=False)
            assert again.status_code == 400
            assert "already used" in again.json()["detail"]
    finally:
        pool.close()


def test_a_forged_signature_still_burns_the_nonce(api_settings, pg, bundle_dir):
    app, pool = _app(api_settings, bundle_dir, _transport(valid=False))
    try:
        with TestClient(app) as client:
            state = steam_state(client)
            first = client.get("/auth/steam/callback", params=steam_query(state),
                               follow_redirects=False)
            assert first.status_code == 401
            client.cookies.set("ia_openid_state", state)
            again = client.get("/auth/steam/callback", params=steam_query(state),
                               follow_redirects=False)
            assert again.status_code == 400
            assert "already used" in again.json()["detail"]
    finally:
        pool.close()


def test_callback_rejects_a_state_that_was_never_issued(api_settings, pg, bundle_dir):
    app, pool = _app(api_settings, bundle_dir, _transport(valid=True))
    try:
        with TestClient(app) as client:
            client.cookies.set("ia_openid_state", "made-up-state")
            response = client.get("/auth/steam/callback",
                                  params=steam_query("made-up-state"), follow_redirects=False)
            assert response.status_code == 400
    finally:
        pool.close()
