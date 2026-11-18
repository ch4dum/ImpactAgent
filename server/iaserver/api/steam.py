"""Steam OpenID 2.0 login (backend.md §8). The verification POST is mocked in tests."""

from __future__ import annotations

import re
import urllib.parse

import httpx
from fastapi import HTTPException

STEAM_OPENID = "https://steamcommunity.com/openid/login"
STEAM_ID_RE = re.compile(r"^https://steamcommunity\.com/openid/id/(\d{17})$")
SUMMARIES = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/"


def login_url(return_to: str, realm: str, nonce: str) -> str:
    """Redirect the browser to Steam; `nonce` comes back as `state` on the callback."""
    params = {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "checkid_setup",
        "openid.return_to": f"{return_to}?state={urllib.parse.quote(nonce)}",
        "openid.realm": realm,
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
    }
    return f"{STEAM_OPENID}?{urllib.parse.urlencode(params)}"


def verify_openid(query: dict[str, str], *, transport: httpx.BaseTransport | None = None) -> str:
    """POST the assertion back to Steam with `check_authentication`; -> steam_id.

    Raises HTTPException(401) when Steam says it is invalid (backend.md §8)."""
    params = {k: v for k, v in query.items() if k.startswith("openid.")}
    params["openid.mode"] = "check_authentication"
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.post(STEAM_OPENID, data=params)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"steam openid unreachable: {exc}") from exc
    body = resp.text
    if "is_valid:true" not in body:
        raise HTTPException(status_code=401, detail="steam openid check failed")
    claimed = query.get("openid.claimed_id", "")
    match = STEAM_ID_RE.match(claimed)
    if not match:
        raise HTTPException(status_code=401, detail="steam claimed_id is not a steam id")
    return match.group(1)


def player_summary(steam_id: str, api_key: str, *,
                   transport: httpx.BaseTransport | None = None) -> dict:
    """persona name + avatar from the Steam Web API (empty dict when unavailable)."""
    if not api_key:
        return {}
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.get(SUMMARIES, params={"key": api_key, "steamids": steam_id})
            resp.raise_for_status()
            players = resp.json().get("response", {}).get("players", [])
    except (httpx.HTTPError, ValueError):
        return {}
    if not players:
        return {}
    p = players[0]
    return {"persona_name": p.get("personaname"), "avatar_url": p.get("avatarfull")}
