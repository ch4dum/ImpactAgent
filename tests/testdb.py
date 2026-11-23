"""A database of its own for the test suite (never the dev database).

Why: the integration tests load the real bundles in `data/bundles/`, whose `match_id` is the
demo's `dem_sha256` - the same key the owner's uploaded matches have. A cleanup such as
`delete from matches where dem_sha256 = …` therefore removed real uploads (dust2, inferno) when the
tests shared the dev database.

How: before any test module is imported, `activate()` (called from `tests/conftest.py`)
1. reads the dev URL from `.env` and refuses anything that is not a local host;
2. drops and re-creates the database `ia_test` (or `$IA_TEST_DB_NAME`, which must start with
   `ia_test`) on the same local Postgres server - so whatever a killed run left behind is gone at
   the start of the next run, without a cleanup that could reach other data;
3. creates the minimal `auth.users` table Supabase would provide (the only `auth` object the
   migrations and tests use) and applies `supabase/migrations/*.sql` in order;
4. points `DATABASE_URL_API` / `DATABASE_URL_WORKER` of this process (and its children) at it.

If any step fails the URLs are set to a non-local placeholder, so every DB test skips instead of
falling back to the dev database. `assert_test_db(conn)` is the last line of defence: the shared
fixtures call it before a test may write.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "supabase" / "migrations"
DEFAULT_NAME = "ia_test"
DISABLED_URL = "postgresql://review-disabled.invalid:5432/ia_test_disabled"
STATE: dict[str, str] = {}

# Supabase's auth.users, reduced to the columns our migrations reference (FK target) and the
# columns `tests/server/dbutil.make_user` fills in. Nothing else from the auth schema is used.
AUTH_STUB = """
create schema if not exists auth;
create table if not exists auth.users (
    id                  uuid primary key,
    instance_id         uuid,
    aud                 varchar(255),
    role                varchar(255),
    email               varchar(255),
    encrypted_password  varchar(255),
    email_confirmed_at  timestamptz,
    raw_app_meta_data   jsonb,
    raw_user_meta_data  jsonb,
    is_sso_user         boolean not null default false,
    is_anonymous        boolean not null default false,
    created_at          timestamptz,
    updated_at          timestamptz
);
create table if not exists public.ia_test_marker (created_at timestamptz not null default now());
insert into public.ia_test_marker default values;
"""


def test_db_name() -> str:
    name = os.environ.get("IA_TEST_DB_NAME", DEFAULT_NAME).strip()
    if not name.startswith(DEFAULT_NAME) or not name.replace("_", "").isalnum():
        raise ValueError(f"IA_TEST_DB_NAME must start with {DEFAULT_NAME!r}: {name!r}")
    return name


def _with_dbname(url: str, name: str) -> str:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    params = conninfo_to_dict(url)
    params["dbname"] = name
    return make_conninfo(**params)


def _disable(reason: str) -> None:
    os.environ["DATABASE_URL_API"] = DISABLED_URL
    os.environ["DATABASE_URL_WORKER"] = DISABLED_URL
    STATE["reason"] = reason
    _clear_settings()


def _clear_settings() -> None:
    try:
        from iaserver.core.settings import get_settings
    except ImportError:
        return
    get_settings.cache_clear()


def activate() -> str:
    """Create a fresh test database and point this process at it. -> a one-line status."""
    if STATE.get("status"):
        return STATE["status"]
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    from iaserver.core.db import LOCAL_DB_HOSTS
    from iaserver.core.settings import get_settings

    name = test_db_name()
    dev_url = get_settings().database_url_api.get_secret_value()
    if not dev_url:
        _disable("DATABASE_URL_API is not set")
        STATE["status"] = "test DB: disabled (no DATABASE_URL_API)"
        return STATE["status"]
    params = conninfo_to_dict(dev_url)
    host = (params.get("host") or "").strip().lower()
    if host not in LOCAL_DB_HOSTS:
        _disable("DATABASE_URL_API is not a local database")
        STATE["status"] = "test DB: disabled (not a local database)"
        return STATE["status"]
    if params.get("dbname") == name:
        _disable("the dev URL already names the test database")
        STATE["status"] = "test DB: disabled (dev URL == test DB)"
        return STATE["status"]
    try:
        with psycopg.connect(dev_url, autocommit=True, connect_timeout=3) as admin:
            admin.execute(f'drop database if exists "{name}" with (force)')
            admin.execute(f'create database "{name}"')
        test_url = _with_dbname(dev_url, name)
        with psycopg.connect(test_url, autocommit=True, connect_timeout=3) as conn:
            conn.execute(AUTH_STUB)
            for path in sorted(MIGRATIONS.glob("*.sql")):
                conn.execute(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - no local Postgres -> DB tests skip
        _disable(f"{type(exc).__name__}: {exc}")
        STATE["status"] = f"test DB: disabled ({type(exc).__name__})"
        return STATE["status"]
    os.environ["DATABASE_URL_API"] = test_url
    os.environ["DATABASE_URL_WORKER"] = _with_dbname(
        get_settings().database_url_worker.get_secret_value() or dev_url, name)
    _clear_settings()
    STATE["name"] = name
    STATE["status"] = f"test DB: {name} (fresh, {len(list(MIGRATIONS.glob('*.sql')))} migrations)"
    return STATE["status"]


def assert_test_db(conn) -> None:
    """Refuse to let a test write anywhere but the test database."""
    row = conn.execute("select current_database() as db").fetchone()
    db = row["db"] if isinstance(row, dict) else row[0]
    if not str(db).startswith(DEFAULT_NAME):
        raise RuntimeError(f"tests are connected to {db!r}, not the test database - refusing")
    marker = conn.execute("select to_regclass('public.ia_test_marker') as t").fetchone()
    found = marker["t"] if isinstance(marker, dict) else marker[0]
    if found is None:
        raise RuntimeError(f"{db!r} has no ia_test_marker table - refusing")
