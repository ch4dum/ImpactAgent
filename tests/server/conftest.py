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
    from tests.testdb import assert_test_db

    assert_test_db(conn)            # never the dev database (tests/testdb.py)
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


# Hosts the R2 tests may write to without an explicit opt-in: a local MinIO / LocalStack, or
# the compose `minio` service. The real Cloudflare bucket is only used with IA_TEST_REAL_R2=1
# (review R39); everything a test writes still goes under a `test/…` prefix and is deleted.
LOCAL_S3_HOSTS = {"127.0.0.1", "localhost", "::1", "minio", "localstack", "s3"}


def r2_test_target(settings) -> tuple[bool, str]:
    from iaserver.core.r2 import r2_available

    if os.environ.get("IA_TEST_REAL_R2") != "1":
        host = ""
        if settings.r2_endpoint:
            host = settings.r2_endpoint.split("://", 1)[-1].split("/", 1)[0]
        host = host.split(":")[0].lower()
        if host not in LOCAL_S3_HOSTS:
            return False, ("set R2_ENDPOINT to a local MinIO / LocalStack, or IA_TEST_REAL_R2=1 "
                           "for the R2 dev bucket")
    return r2_available(settings)


# ------------------------------------------------------------------ API app fixtures
@pytest.fixture()
def api_settings(pg, settings):
    """Settings whose session key is long enough to start the API (review R63)."""
    from pydantic import SecretStr

    from tests.server.apibase import ORIGIN

    return settings.model_copy(update={
        "session_secret": SecretStr("pytest-session-secret-0123456789abcdef"),
        "redaction_salt": SecretStr("pytest-redaction-salt"),
        "cookie_secure": False,
        "public_api_url": "http://localhost:8000",
        "frontend_origins": ORIGIN,
        "steam_api_key": SecretStr("pytest"),
        "r2_key_prefix": "test/api",
        "rate_limit_per_minute": 240,
        "rate_limit_uploads_per_minute": 120,
    })


@pytest.fixture()
def app_env(api_settings, bundle_dir):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from iaserver.api.main import create_app
    from iaserver.core.db import open_pool
    from tests.server.apibase import StubReader
    from tests.server.fakestore import FakeStore

    store = FakeStore()
    pool = open_pool(api_settings.database_url_api.get_secret_value(), "api_role",
                     min_size=1, max_size=3)
    app = create_app(api_settings, pool=pool, store=store,
                     reader=StubReader(bundle_dir))
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, app=app, store=store, settings=api_settings)
    pool.close()


def pytest_sessionfinish(session, exitstatus):
    """Drop the shared fixture profile `dbutil.make_job` creates for uploader-less jobs."""
    import psycopg

    from iaserver.core.db import db_available
    from iaserver.core.settings import get_settings
    from tests.server import dbutil

    settings = get_settings()
    ok, _reason = db_available(settings)
    from tests.testdb import STATE
    if not STATE.get("name"):          # only ever clean the fresh test database
        return
    if not ok:                         # never touch a non-local / unreachable database
        return
    url = settings.database_url_api.get_secret_value()
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            dbutil.drop_fixture_user(conn)
    except psycopg.OperationalError:    # the local DB went away during the run
        return
