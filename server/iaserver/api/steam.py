"""Steam OpenID 2.0 login (backend.md §8, docs/design/auth-steam.md).

Steam has no Supabase provider, so the flow lives here: redirect to Steam, then on the callback
POST the assertion back to Steam with `check_authentication` and trust only its answer. Every
field is checked before and after that POST:

- `openid.mode = id_res`, `openid.ns` is OpenID 2.0, `openid.op_endpoint` is Steam's endpoint;
- `openid.claimed_id` matches `openid.identity` and the strict Steam-id URL regex;
- `is_valid:true` comes from Steam on every callback (no local signature shortcut, no caching).

`return_to` and the one-time state nonce are checked by `routes/auth.py`.
"""

from __future__ import annotations

import re
import urllib.parse

import httpx
from fastapi import HTTPException

STEAM_OPENID = "https://steamcommunity.com/openid/login"
OPENID_NS = "http://specs.openid.net/auth/2.0"
STEAM_ID_RE = re.compile(r"^https://steamcommunity\.com/openid/id/(\d{17})$")
SUMMARIES = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/"


def login_url(return_to: str, realm: str) -> str:
    """Redirect the browser to Steam; `return_to` is echoed back verbatim (§8)."""
    params = {
        "openid.ns": OPENID_NS,
        "openid.mode": "checkid_setup",
        "openid.return_to": return_to,
        "openid.realm": realm,
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
    }
    return f"{STEAM_OPENID}?{urllib.parse.urlencode(params)}"


def _field(query: dict[str, str], name: str) -> str:
    return str(query.get(name) or "")


def verify_openid(query: dict[str, str], *,
                  transport: httpx.BaseTransport | None = None) -> str:
    """POST the assertion back to Steam with `check_authentication`; -> steam_id.

    Raises HTTPException(401) when the assertion is malformed or Steam says it is invalid, and
    502 when Steam cannot be reached (backend.md §8)."""
    if _field(query, "openid.mode") != "id_res":
        raise HTTPException(status_code=401, detail="steam openid: not an id_res response")
    if _field(query, "openid.ns") != OPENID_NS:
        raise HTTPException(status_code=401, detail="steam openid: wrong namespace")
    if _field(query, "openid.op_endpoint") != STEAM_OPENID:
        raise HTTPException(status_code=401, detail="steam openid: wrong endpoint")
    if not _field(query, "openid.return_to"):
        raise HTTPException(status_code=401, detail="steam openid: missing return_to")
    claimed = _field(query, "openid.claimed_id")
    identity = _field(query, "openid.identity")
    if identity and identity != claimed:
        raise HTTPException(status_code=401, detail="steam openid: identity mismatch")
    match = STEAM_ID_RE.fullmatch(claimed)
    if not match:
        raise HTTPException(status_code=401, detail="steam claimed_id is not a steam id")

    params = {k: v for k, v in query.items() if k.startswith("openid.")}
    params["openid.mode"] = "check_authentication"
    try:
        with httpx.Client(timeout=10.0, transport=transport) as client:
            resp = client.post(STEAM_OPENID, data=params)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"steam openid unreachable: {exc}") from exc
    # The reply is a key:value body; an unrelated line must never be read as `is_valid:true`.
    valid = any(line.strip() == "is_valid:true" for line in resp.text.splitlines())
    if not valid:
        raise HTTPException(status_code=401, detail="steam openid check failed")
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
