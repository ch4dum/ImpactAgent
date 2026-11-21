"""FastAPI dependencies: settings, Postgres pool, R2 store, parquet reader, current user."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
from fastapi import Depends, HTTPException, Request, status
from psycopg_pool import ConnectionPool

from iaserver.api import session
from iaserver.core.parquet import ParquetReader
from iaserver.core.r2 import R2Store
from iaserver.core.settings import Settings


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_pool(request: Request) -> ConnectionPool:
    return request.app.state.pool


def get_store(request: Request) -> R2Store:
    return request.app.state.store


def get_reader(request: Request) -> ParquetReader:
    return request.app.state.reader


def get_db(pool: ConnectionPool = Depends(get_pool)) -> Iterator[psycopg.Connection]:
    with pool.connection() as conn:
        yield conn


def current_user(request: Request, db: psycopg.Connection = Depends(get_db)) -> dict:
    """The logged-in profile, or 401. The cookie is our own JWT (backend.md §8)."""
    settings: Settings = request.app.state.settings
    token = request.cookies.get(settings.cookie_name)
    user_id = session.read_token(token, settings) if token else None
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not logged in")
    row = db.execute(
        "select user_id, steam_id, persona_name, avatar_url, is_admin from profiles "
        "where user_id = %s", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="not logged in")
    return dict(row)


def session_user(request: Request) -> dict:
    """`current_user` that gives its pool connection back before the handler returns: for
    streaming endpoints, whose dependencies would otherwise hold a connection for the whole
    stream (coach.md §1)."""
    with request.app.state.pool.connection() as db:
        return current_user(request, db)


def optional_user(request: Request, db: psycopg.Connection = Depends(get_db)) -> dict | None:
    """The logged-in profile, or None. For unlisted pages that personalize when they can
    (`GET /matches/{id}/findings`): an anonymous reader is allowed, a bad cookie is ignored."""
    settings: Settings = request.app.state.settings
    token = request.cookies.get(settings.cookie_name)
    user_id = session.read_token(token, settings) if token else None
    if not user_id:
        return None
    row = db.execute(
        "select user_id, steam_id, persona_name, avatar_url, is_admin from profiles "
        "where user_id = %s", (user_id,)).fetchone()
    return None if row is None else dict(row)


def optional_session_user(request: Request) -> dict | None:
    """`optional_user` that gives its pool connection back before a streaming handler returns
    (the anonymous sample coach uses the same stream as the signed-in one)."""
    with request.app.state.pool.connection() as db:
        return optional_user(request, db)


def admin_user(user: dict = Depends(current_user)) -> dict:
    if not user.get("is_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin only")
    return user


def parse_uuid(value: str, name: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError) as exc:
        raise HTTPException(status_code=400, detail=f"invalid {name}") from exc
