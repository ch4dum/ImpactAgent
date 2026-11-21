"""Steam OpenID login, logout and /me (backend.md §8)."""

from __future__ import annotations

import secrets
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from iaserver.api import privacy, repo, steam, supabase_admin
from iaserver.api.deps import current_user, get_db
from iaserver.api.session import clear_session, set_session
from iaserver.core.settings import Settings

router = APIRouter(tags=["auth"])

NONCE_COOKIE = "ia_openid_state"
NEXT_COOKIE = "ia_openid_next"
NONCE_TTL = 600

# Local-development login (never available in production): the profile must be seeded first.
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _host_name(host_header: str) -> str:
    """Host header -> hostname, with the port and IPv6 brackets removed."""
    raw = (host_header or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(f"//{raw}")
    return (parsed.hostname or "").lower()


def _is_local_request(request: Request) -> bool:
    """Host and peer must both point at this machine (a proxy in front would not)."""
    if _host_name(request.headers.get("host", "")) not in LOOPBACK_HOSTS:
        return False
    peer = getattr(request.client, "host", "") or ""
    return peer in LOOPBACK_HOSTS


def _callback_url(settings: Settings) -> str:
    return settings.public_api_url.rstrip("/") + "/auth/steam/callback"


def _expected_return_to(settings: Settings, state: str) -> str:
    return f"{_callback_url(settings)}?state={urllib.parse.quote(state, safe='')}"


def _safe_next(next_url: str | None, settings: Settings) -> str:
    """Only redirect back to a known frontend origin (open-redirect guard, backend.md §8)."""
    default = settings.frontend_origin_list[0] if settings.frontend_origin_list else "/"
    if not next_url:
        return default
    parsed = urllib.parse.urlsplit(next_url)
    if parsed.scheme in ("http", "https") and f"{parsed.scheme}://{parsed.netloc}" in \
            settings.next_origin_list:
        return next_url
    return default


@router.get("/auth/steam/login")
def steam_login(request: Request, next: str = Query(default=""),
                db=Depends(get_db)) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    nonce = secrets.token_urlsafe(24)
    # The nonce is single-use on the server too (docs/design/auth-steam.md): the cookie binds it
    # to this browser, the row stops a replayed callback even with the same cookie.
    db.execute("delete from steam_login_nonces where expires_at < now()")
    db.execute(
        "insert into steam_login_nonces (nonce, expires_at) "
        "values (%s, now() + interval '10 minutes')", (nonce,))
    url = steam.login_url(_expected_return_to(settings, nonce), settings.steam_realm)
    response = RedirectResponse(url)
    response.set_cookie(NONCE_COOKIE, nonce, max_age=NONCE_TTL, httponly=True,
                        secure=settings.cookie_secure, samesite="lax", path="/")
    # Only carry a next target when there is one: an empty cookie would shadow a valid one.
    if next:
        response.set_cookie(NEXT_COOKIE, next, max_age=NONCE_TTL, httponly=True,
                            secure=settings.cookie_secure, samesite="lax", path="/")
    else:
        response.delete_cookie(NEXT_COOKIE, path="/")
    return response


@router.get("/auth/steam/callback")
def steam_callback(request: Request, db=Depends(get_db)) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    query = {k: v for k, v in request.query_params.items()}
    state = query.get("state", "")
    expected = request.cookies.get(NONCE_COOKIE, "")
    if not state or not expected or not secrets.compare_digest(state, expected):
        raise HTTPException(status_code=400, detail="openid state mismatch")
    # Consume the nonce before doing anything else: a second callback with the same state fails
    # even when the attacker kept the cookie. A rejected return_to / Steam check burns it, so the
    # user simply starts the login again.
    used = db.execute(
        "delete from steam_login_nonces where nonce = %s and expires_at > now() "
        "returning nonce", (expected,)).fetchone()
    if used is None:
        raise HTTPException(status_code=400, detail="openid state expired or already used")
    # Commit the consumption before any check that can raise: a 400/401/502 leaves the request
    # transaction by rollback, which would otherwise bring the nonce back (review R170).
    db.commit()
    # §8: the return_to must be exactly the one this server sent (and lies under STEAM_REALM).
    if not secrets.compare_digest(query.get("openid.return_to", ""),
                                  _expected_return_to(settings, expected)):
        raise HTTPException(status_code=400, detail="openid return_to mismatch")

    transport = getattr(request.app.state, "steam_transport", None)
    steam_id = steam.verify_openid(query, transport=transport)
    summary = steam.player_summary(steam_id, settings.steam_api_key.get_secret_value(),
                                   transport=transport)

    # §8: find the auth user first, create only when it does not exist (review R69).
    row = db.execute("select user_id from profiles where steam_id = %s", (steam_id,)).fetchone()
    if row is not None:
        user_id = str(row["user_id"])
    else:
        user_id = supabase_admin.find_user(settings, steam_id) or \
            supabase_admin.create_user(settings, steam_id)
    db.execute(
        """insert into profiles (user_id, steam_id, persona_name, avatar_url, last_login_at)
           values (%s, %s, %s, %s, now())
           on conflict (steam_id) do update
               set last_login_at = now(),
                   persona_name = coalesce(excluded.persona_name, profiles.persona_name),
                   avatar_url = coalesce(excluded.avatar_url, profiles.avatar_url)""",
        (user_id, steam_id, summary.get("persona_name"), summary.get("avatar_url")))

    response = RedirectResponse(_safe_next(request.cookies.get(NEXT_COOKIE), settings))
    response.delete_cookie(NONCE_COOKIE, path="/")
    response.delete_cookie(NEXT_COOKIE, path="/")
    set_session(response, user_id, settings)
    return response


@router.post("/auth/dev-login")
def dev_login(request: Request, response: Response, db=Depends(get_db)) -> dict:
    """Simulated login for local development only (`ENV=development` + a loopback Host).

    It signs in the pre-seeded dev profile (`scripts/seed_dev.py` creates it). In production this
    is a 404, and a non-loopback host is a 404 as well — the UI hides the button but the API is
    the real gate (review: tests/server/test_dev_login.py).
    """
    settings: Settings = request.app.state.settings
    if settings.env.strip().lower() != "development" or not _is_local_request(request):
        raise HTTPException(status_code=404, detail="not found")
    steam_id = settings.dev_steam_id
    row = db.execute("select user_id from profiles where steam_id = %s", (steam_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=409,
                            detail="dev profile is not seeded; run `python scripts/seed_dev.py`")
    set_session(response, str(row["user_id"]), settings)
    return {"ok": True, "steam_id": steam_id, "dev_login": True}


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> dict:
    """Clears the session cookie on the response FastAPI actually sends (review R61)."""
    settings: Settings = request.app.state.settings
    clear_session(response, settings)
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(current_user)) -> dict:
    return {"user_id": str(user["user_id"]), "steam_id": user["steam_id"],
            "persona_name": user["persona_name"], "avatar_url": user["avatar_url"],
            "is_admin": user["is_admin"]}


@router.delete("/me")
def delete_me(request: Request, response: Response, user: dict = Depends(current_user),
              db=Depends(get_db)) -> dict:
    """§9: redact first, then delete the profile and the auth user."""
    settings: Settings = request.app.state.settings
    privacy.redact_current_user(db, user, settings)
    db.execute("delete from profiles where user_id = %s", (user["user_id"],))
    supabase_admin.delete_user(settings, str(user["user_id"]))
    clear_session(response, settings)
    return {"ok": True}
