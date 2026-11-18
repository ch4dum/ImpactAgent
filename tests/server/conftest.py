"""Shared fixtures: real bundle + local Supabase.

Integration tests skip (with a reason) when `data/bundles/` or a local Supabase is missing, so
`pytest` still passes in environments without them (reviewer: DATABASE_URL points elsewhere).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def settings():
    from iaserver.core.settings import get_settings

    return get_settings()


@pytest.fixture(scope="session")
def bundle_dir() -> Path:
    d = ROOT / "data" / "bundles"
    if not d.is_dir():
        pytest.skip("data/bundles is missing (gitignored): build one with `python -m iaserver bundle`")
    candidates = sorted(p for p in d.iterdir() if (p / "manifest.json").is_file())
    if not candidates:
        pytest.skip("data/bundles has no bundle: build one with `python -m iaserver bundle`")
    return candidates[0]


@pytest.fixture(scope="session")
def pg(settings):
    """Superuser connection to the local Supabase database (autocommit)."""
    import psycopg
    from psycopg.rows import dict_row

    from iaserver.core.db import db_available

    ok, why = db_available(settings)
    if not ok:
        pytest.skip(f"local Supabase not available: {why}")
    conn = psycopg.connect(settings.database_url_api.get_secret_value(), autocommit=True,
                           row_factory=dict_row)
    yield conn
    conn.close()


@pytest.fixture()
def api_conn(pg):
    """Connection running as `api_role` (what the API sees)."""
    from iaserver.core.db import set_role

    pg.execute("reset role")
    set_role(pg, "api_role")
    yield pg
    pg.execute("reset role")


@pytest.fixture()
def worker_conn(pg):
    from iaserver.core.db import set_role

    pg.execute("reset role")
    set_role(pg, "worker_role")
    yield pg
    pg.execute("reset role")


def env_has(name: str) -> bool:
    value = os.environ.get(name, "")
    return bool(value) and "review-disabled" not in value
