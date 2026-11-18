"""Supabase Admin API: find / create / delete the auth.users row behind a Steam login (§8)."""

from __future__ import annotations

import httpx
from fastapi import HTTPException

from iaserver.core.settings import Settings


def _headers(settings: Settings) -> dict:
    return {"apikey": settings.supabase_service_role_key.get_secret_value(),
            "Authorization": f"Bearer {settings.supabase_service_role_key.get_secret_value()}"}


def _base(settings: Settings) -> str:
    return settings.supabase_url.rstrip("/") + "/auth/v1/admin"


def create_user(settings: Settings, steam_id: str,
                transport: httpx.BaseTransport | None = None) -> str:
    """Creates an auth user with `user_metadata.steam_id` (no real email). -> user_id."""
    payload = {
        "email": f"{steam_id}@steam.invalid",
        "email_confirm": True,
        "user_metadata": {"steam_id": steam_id, "provider": "steam"},
    }
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.post(f"{_base(settings)}/users", json=payload,
                               headers=_headers(settings))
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
