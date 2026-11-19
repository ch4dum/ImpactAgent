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
def steam_login(request: Request, next: str = Query(default="")) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    nonce = secrets.token_urlsafe(24)
    url = steam.login_url(_expected_return_to(settings, nonce), settings.steam_realm)
    response = RedirectResponse(url)
    for name, value in ((NONCE_COOKIE, nonce), (NEXT_COOKIE, next or "")):
        response.set_cookie(name, value, max_age=NONCE_TTL, httponly=True,
                            secure=settings.cookie_secure, samesite="lax", path="/")
    return response


@router.get("/auth/steam/callback")
def steam_callback(request: Request, db=Depends(get_db)) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    query = {k: v for k, v in request.query_params.items()}
    state = query.get("state", "")
    expected = request.cookies.get(NONCE_COOKIE, "")
    if not state or not expected or not secrets.compare_digest(state, expected):
        raise HTTPException(status_code=400, detail="openid state mismatch")
    # §8: the return_to must be exactly the one this server sent.
    if not secrets.compare_digest(query.get("openid.return_to", ""),
                                  _expected_return_to(settings, expected)):
        raise HTTPException(status_code=400, detail="openid return_to mismatch")

    steam_id = steam.verify_openid(query)
    summary = steam.player_summary(steam_id, settings.steam_api_key.get_secret_value())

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
