"""Supabase Admin API: find / create / delete the auth.users row behind a Steam login (§8)."""

from __future__ import annotations

import httpx
from fastapi import HTTPException

from iaserver.core.settings import Settings

PAGE_SIZE = 200
MAX_PAGES = 20


def _headers(settings: Settings) -> dict:
    key = settings.supabase_service_role_key.get_secret_value()
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _base(settings: Settings) -> str:
    return settings.supabase_url.rstrip("/") + "/auth/v1/admin"


def _email(steam_id: str) -> str:
    return f"{steam_id}@steam.invalid"


def _matches(user: dict, steam_id: str) -> bool:
    if (user.get("email") or "") == _email(steam_id):
        return True
    return str((user.get("user_metadata") or {}).get("steam_id", "")) == steam_id


def find_user(settings: Settings, steam_id: str,
              transport: httpx.BaseTransport | None = None) -> str | None:
    """Look the auth user up before creating one (§8; review R69).

    GoTrue has no email filter on the admin list endpoint, so pages are scanned; the beta has
    a handful of users and this only runs on a login."""
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            for page in range(1, MAX_PAGES + 1):
                resp = client.get(f"{_base(settings)}/users",
                                  params={"page": page, "per_page": PAGE_SIZE},
                                  headers=_headers(settings))
                resp.raise_for_status()
                users = resp.json().get("users") or []
                for user in users:
                    if _matches(user, steam_id):
                        return str(user["id"])
                if len(users) < PAGE_SIZE:
                    return None
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"supabase admin api: {exc}") from exc
    return None


def create_user(settings: Settings, steam_id: str,
                transport: httpx.BaseTransport | None = None) -> str:
    """Creates an auth user with `user_metadata.steam_id` (no real email). -> user_id."""
    payload = {
        "email": _email(steam_id),
        "email_confirm": True,
        "user_metadata": {"steam_id": steam_id, "provider": "steam"},
    }
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.post(f"{_base(settings)}/users", json=payload,
                               headers=_headers(settings))
            if resp.status_code in (409, 422):
                # created by a concurrent callback: use the existing row
                existing = find_user(settings, steam_id, transport=transport)
                if existing:
                    return existing
            resp.raise_for_status()
            return str(resp.json()["id"])
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"supabase admin api: {exc}") from exc


def delete_user(settings: Settings, user_id: str,
                transport: httpx.BaseTransport | None = None) -> None:
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.delete(f"{_base(settings)}/users/{user_id}", headers=_headers(settings))
            if resp.status_code not in (200, 204, 404):
                resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"supabase admin api: {exc}") from exc
