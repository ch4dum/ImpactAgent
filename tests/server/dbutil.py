"""Helpers for tests that write to the local Supabase (accounts, jobs, cleanup)."""

from __future__ import annotations

import functools
import uuid

import psycopg

TEST_PREFIX = "pytest-"
# A job created without an uploader (most tests do not care) belongs to this fixture profile
# instead of "whichever profile happens to be first" — a seeded dev profile (scripts/seed_dev.py)
# must never receive a test's upload request (Part C, review R146 nice).
FIXTURE_STEAM = "76561190000000777"


def make_user(conn: psycopg.Connection, steam_id: str, name: str = "tester",
              is_admin: bool = False) -> str:
    """auth.users row + profiles row (what a Steam login would create). -> user_id."""
    user_id = str(uuid.uuid4())
    conn.execute(
        """insert into auth.users (id, instance_id, aud, role, email, encrypted_password,
                                   email_confirmed_at, raw_app_meta_data, raw_user_meta_data,
                                   is_sso_user, is_anonymous, created_at, updated_at)
           values (%s, '00000000-0000-0000-0000-000000000000', 'authenticated', 'authenticated',
                   %s, '', now(), '{}'::jsonb, '{}'::jsonb, false, false, now(), now())""",
        (user_id, f"{TEST_PREFIX}{steam_id}-{uuid.uuid4().hex[:8]}@example.invalid"),
    )
    conn.execute(
        """insert into profiles (user_id, steam_id, persona_name, is_admin, last_login_at)
           values (%s, %s, %s, %s, now())""",
        (user_id, steam_id, name, is_admin),
    )
    return user_id


def drop_user(conn: psycopg.Connection, user_id: str) -> None:
    conn.execute("delete from auth.users where id = %s", (user_id,))


def drop_match(conn: psycopg.Connection, dem_sha256: str) -> None:
    conn.execute("delete from matches where dem_sha256 = %s", (dem_sha256,))


def _fixture_user(conn: psycopg.Connection) -> str:
    row = conn.execute("select user_id from profiles where steam_id = %s",
                       (FIXTURE_STEAM,)).fetchone()
    if row is not None:
        return str(row["user_id"])
    return make_user(conn, FIXTURE_STEAM, name="pytest-fixture")


def make_job(conn: psycopg.Connection, *, kind: str = "ingest", status: str = "running",
             worker: str = "pytest-worker", declared_sha256: str | None = None,
             upload_key: str | None = None, ext: str = "dem", dem_sha256: str | None = None,
             target_version: str | None = None, user_id: str | None = None) -> str:
    """Insert a job row directly (the API/worker paths are exercised by their own tests)."""
    declared_sha256 = declared_sha256 or f"{TEST_PREFIX}{uuid.uuid4().hex}"
    attempts = 0 if status in ("queued", "awaiting_upload") else 1
    job_id = conn.execute(
        """insert into jobs (kind, status, stage, upload_key, ext, declared_sha256, dem_sha256,
                             target_version, locked_by, locked_at, heartbeat_at, attempts)
           values (%s, %s, 'downloading', %s, %s, %s, %s, %s, %s, now(), now(), %s)
           returning job_id""",
        (kind, status, upload_key, ext, declared_sha256, dem_sha256, target_version,
         worker if status == "running" else None, attempts),
    ).fetchone()["job_id"]
    if kind == "ingest" and status in ("queued", "running"):
        req = conn.execute(
            """insert into upload_requests (user_id, job_id, filename, ext, declared_size,
                                            declared_sha256, status)
               values (%s, %s, 'test.dem', %s, 1, %s, 'processing')
               returning request_id""",
            (user_id or _fixture_user(conn), job_id, ext, declared_sha256),
        ).fetchone()
        if req is None:
            conn.execute("delete from jobs where job_id = %s", (job_id,))
            raise RuntimeError("make_job needs an uploader profile")
    return str(job_id)


def drop_job(conn: psycopg.Connection, job_id: str) -> None:
    conn.execute("delete from jobs where job_id = %s", (job_id,))


def demo_sha256(demo_path) -> str:
    """sha256 of the decompressed .dem (what `matches.dem_sha256` holds), cached per file."""
    from pathlib import Path

    return _demo_sha256(Path(demo_path))


@functools.lru_cache(maxsize=8)
def _demo_sha256(path) -> str:
    from impactagent.parse.demo import demo_file

    with demo_file(path) as (_plain, sha):
        return sha


def drop_demo_match(conn: psycopg.Connection, demo_path) -> str:
    """Remove a match an earlier run (or the compose demo) left for this demo file."""
    sha = demo_sha256(demo_path)
    conn.execute("delete from matches where dem_sha256 = %s", (sha,))
    return sha

def drop_fixture_user(conn: psycopg.Connection) -> None:
    """Remove the shared fixture profile/session user created by `_fixture_user`."""
    row = conn.execute("select user_id from profiles where steam_id = %s",
                       (FIXTURE_STEAM,)).fetchone()
    if row is not None:
        drop_user(conn, str(row["user_id"]))


def drop_fixture_user(conn: psycopg.Connection) -> None:
    """Remove the shared fixture profile/session user created by `_fixture_user`."""
    row = conn.execute("select user_id from profiles where steam_id = %s",
                       (FIXTURE_STEAM,)).fetchone()
    if row is not None:
        drop_user(conn, str(row[0]))
