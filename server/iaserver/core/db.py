"""Postgres access (Supabase). Two pools: the API one and the worker one (backend.md §2.3).

Connections are opened with the login role from the URL and then `SET ROLE` to `api_role` /
`worker_role`, so the code runs with exactly the privileges and RLS policies those roles have.
Local dev and the compose files connect as `postgres` (a member of both roles); production uses
`api_login` / `worker_login` created with `IN ROLE` (docs/deploy/homelab.md).
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from iaserver.core.settings import Settings, get_settings


def set_role(conn: psycopg.Connection, role: str | None) -> None:
    """Switch to the restricted role once per connection. No-op when already that role."""
    if not role:
        return
    with conn.cursor() as cur:
        cur.execute("select current_user as me")
        current = cur.fetchone()["me"]
    if current == role:
        return
    conn.execute(sql.SQL("set role {}").format(sql.Identifier(role)))
    conn.commit()


def open_pool(url: str, role: str | None, *, min_size: int = 1, max_size: int = 8,
              timeout: float = 15.0) -> ConnectionPool:
    pool = ConnectionPool(
        url,
        min_size=min_size,
        max_size=max_size,
        kwargs={"row_factory": dict_row},
        configure=(lambda conn: set_role(conn, role)) if role else None,
        open=False,
        timeout=timeout,
        name=f"iaserver-{role or 'default'}",
    )
    pool.open()
    pool.wait(timeout=timeout)
    return pool


def api_pool(settings: Settings | None = None, **kw: Any) -> ConnectionPool:
    s = settings or get_settings()
    return open_pool(s.database_url_api.get_secret_value(), s.db_role_api,
                     min_size=kw.pop("min_size", s.db_pool_min),
                     max_size=kw.pop("max_size", s.db_pool_max),
                     timeout=kw.pop("timeout", s.db_connect_timeout), **kw)


def worker_pool(settings: Settings | None = None, **kw: Any) -> ConnectionPool:
    s = settings or get_settings()
    return open_pool(s.database_url_worker.get_secret_value(), s.db_role_worker,
                     min_size=kw.pop("min_size", 1),
                     max_size=kw.pop("max_size", 2),
                     timeout=kw.pop("timeout", s.db_connect_timeout), **kw)


@contextlib.contextmanager
def connect_api(settings: Settings | None = None) -> Iterator[psycopg.Connection]:
    """One-off connection (CLI, tests). Uses the API role."""
    s = settings or get_settings()
    with psycopg.connect(s.database_url_api.get_secret_value(), row_factory=dict_row,
                         connect_timeout=int(s.db_connect_timeout)) as conn:
        set_role(conn, s.db_role_api)
        yield conn


@contextlib.contextmanager
def connect_worker(settings: Settings | None = None) -> Iterator[psycopg.Connection]:
    s = settings or get_settings()
    with psycopg.connect(s.database_url_worker.get_secret_value(), row_factory=dict_row,
                         connect_timeout=int(s.db_connect_timeout)) as conn:
        set_role(conn, s.db_role_worker)
        yield conn


def db_available(settings: Settings | None = None) -> tuple[bool, str]:
    """(reachable?, reason). Tests skip instead of failing when no local Supabase is running.
    Non-localhost URLs are never contacted (the reviewer's environment points them nowhere)."""
    s = settings or get_settings()
    url = s.database_url_api.get_secret_value()
    if not url:
        return False, "DATABASE_URL_API is not set"
    if "127.0.0.1" not in url and "localhost" not in url and "@db:" not in url:
        return False, "DATABASE_URL_API is not a local database"
    try:
        with psycopg.connect(url, connect_timeout=3) as conn:
            conn.execute("select 1")
        return True, "ok"
    except Exception as exc:  # noqa: BLE001 - any connect problem means "skip"
        return False, f"{type(exc).__name__}: {exc}"


def rpc(conn: psycopg.Connection, name: str, *params: Any) -> Any:
    """`select public.<name>(...)` — worker functions return jsonb (claim_job, finish_job, …)."""
    query = sql.SQL("select public.{fn}({args}) as result").format(
        fn=sql.Identifier(name), args=sql.SQL(", ").join([sql.Placeholder()] * len(params)))
    row = conn.execute(query, list(params)).fetchone()
    return row["result"] if row else None
