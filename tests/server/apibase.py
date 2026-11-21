"""Shared helpers for the API tests (fixtures live in conftest.py)."""

from __future__ import annotations

import uuid

import pandas as pd
from psycopg.types.json import Jsonb

from iaserver.api.deps import current_user, session_user
from iaserver.core.db import rpc, set_role
from iaserver.pipeline import rows
from iaserver.pipeline.bundle import read_bundle

from . import dbutil

STEAM = "76561190000000041"
ADMIN_STEAM = "76561190000000042"
ORIGIN = "http://localhost:3000"
CSRF = {"X-IA-CSRF": "1", "Origin": ORIGIN}


class StubReader:
    """Same interface as ParquetReader, backed by the local bundle folder."""

    def __init__(self, bundle_dir):
        self.bundle_dir = bundle_dir

    def read(self, dem_sha, prefix, table):
        return pd.read_parquet(self.bundle_dir / prefix / f"{table}.parquet")

    def read_replay(self, dem_sha, prefix):
        from iaserver.pipeline.replay import read_replay

        return read_replay(self.bundle_dir)

    def close(self):
        pass


def login(target, user: dict) -> None:
    """Override the session dependency; accepts the app fixture namespace or a FastAPI app."""
    from iaserver.api.deps import optional_session_user, optional_user

    app = getattr(target, "app", target)
    app.dependency_overrides[current_user] = lambda: user
    app.dependency_overrides[session_user] = lambda: user
    app.dependency_overrides[optional_user] = lambda: user
    app.dependency_overrides[optional_session_user] = lambda: user


def user_row(pg, steam_id: str = STEAM, admin: bool = False) -> dict:
    pg.execute("delete from profiles where steam_id = %s", (steam_id,))
    pg.execute("delete from redactions where steam_id = %s", (steam_id,))
    uid = dbutil.make_user(pg, steam_id, name=f"tester{steam_id[-2:]}", is_admin=admin)
    return dict(pg.execute("select * from profiles where user_id = %s", (uid,)).fetchone())


def seed_match(pg, bundle_dir, *, redacted_steam_ids: list[str] | None = None) -> tuple[dict, str]:
    """Insert a match through finish_job (as worker_role) -> (payload, match_id)."""
    b = read_bundle(bundle_dir, layers=("events", "derived"))
    payload = rows.bundle_payload(b["manifest"], b["events"], b["derived"],
                                  versions=b["manifest"]["versions"])
    if redacted_steam_ids is not None:
        payload["redacted_steam_ids"] = redacted_steam_ids
    user = dbutil.make_user(pg, "76561190000000049")
    job = dbutil.make_job(pg, status="running", worker="pytest-api", user_id=user,
                          declared_sha256=f"declared-{uuid.uuid4().hex}")
    pg.execute("reset role")
    set_role(pg, "worker_role")
    try:
        result = rpc(pg, "finish_job", job, "pytest-api", Jsonb(payload))
    finally:
        pg.execute("reset role")
    pg.execute("delete from jobs where job_id = %s", (job,))
    dbutil.drop_user(pg, user)
    return payload, str(result["match_id"])
