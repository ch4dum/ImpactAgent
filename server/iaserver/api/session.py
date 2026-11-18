"""Our own session cookie: HS256 JWT with `sub` = user_id (backend.md §8)."""

from __future__ import annotations

import time

import jwt
from fastapi import Response

from iaserver.core.settings import Settings

ALGORITHM = "HS256"


def create_token(user_id: str, settings: Settings) -> str:
    now = int(time.time())
    payload = {"sub": str(user_id), "iat": now,
               "exp": now + int(settings.session_ttl_days) * 86400}
    return jwt.encode(payload, settings.session_secret.get_secret_value(), algorithm=ALGORITHM)


def read_token(token: str, settings: Settings) -> str | None:
    try:
        payload = jwt.decode(token, settings.session_secret.get_secret_value(),
                             algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None
    sub = payload.get("sub")
    return str(sub) if sub else None


def set_session(response: Response, user_id: str, settings: Settings) -> None:
    response.set_cookie(
        settings.cookie_name,
        create_token(user_id, settings),
        max_age=int(settings.session_ttl_days) * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.cookie_name, path="/",
                           secure=settings.cookie_secure, httponly=True, samesite="lax")
