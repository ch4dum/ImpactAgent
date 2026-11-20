"""Local dev seed: the dev profile + one real match through the pipeline (not a mock).

    python scripts/seed_dev.py                 # de_mirage 13:11 (a demo the tests do not touch)
    python scripts/seed_dev.py --demo path.dem.bz2

What it does, in the same order the product does it:
 1. creates the dev profile (the steam id in `settings.dev_steam_id`, by default
    `76561190000000099`) that `POST /auth/dev-login` signs in
 2. queues an ingest job and puts the demo into `incoming/` in R2 (the same key the API's
    presigned PUT would use)
 3. runs ONE worker iteration: download -> verify -> parse -> bundle -> R2 upload -> finish_job
 4. prints the match URL for the web app

Refuses to run against anything but a local database / local-only setup. The dev login it enables
is still gated by `ENV=development` + a loopback Host in the API.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

DEV_NAME = "Dev Player"
DEFAULT_DEMO = ROOT / "scripts" / "demos" / "003850878442929127864_1489073941.dem.bz2"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _local_only(conninfo: str) -> str:
    from psycopg.conninfo import conninfo_to_dict

    host = (conninfo_to_dict(conninfo).get("host") or "").strip().lower()
    if host not in LOCAL_HOSTS:
        raise SystemExit(f"refusing to seed a non-local database ({host!r})")
    return host


def ensure_dev_profile(db, steam_id: str, *, admin: bool) -> str:
    row = db.execute("select user_id from profiles where steam_id = %s", (steam_id,)).fetchone()
    if row is not None:
        # --admin can grant the flag but never silently take it away from an existing profile
        db.execute("update profiles set last_login_at = now(), "
                   "is_admin = profiles.is_admin or %s where user_id = %s",
                   (admin, row["user_id"]))
        return str(row["user_id"])
    email = f"dev-{steam_id}@example.invalid"
    # a previous seed may have left the auth user without a profile (the old test deleted the
    # profile directly); reuse that id instead of failing on the unique email
    orphan = db.execute("select id from auth.users where email = %s", (email,)).fetchone()
    user_id = str(orphan["id"]) if orphan is not None else str(uuid.uuid4())
    if orphan is None:
        db.execute(
            """insert into auth.users (id, instance_id, aud, role, email, encrypted_password,
                                       email_confirmed_at, raw_app_meta_data, raw_user_meta_data,
                                       is_sso_user, is_anonymous, created_at, updated_at)
               values (%s, '00000000-0000-0000-0000-000000000000', 'authenticated',
                       'authenticated', %s, '', now(), '{}'::jsonb, '{}'::jsonb, false, false,
                       now(), now())""",
            (user_id, email),
        )
    db.execute(
        """insert into profiles (user_id, steam_id, persona_name, is_admin, last_login_at)
           values (%s, %s, %s, %s, now())
           on conflict (user_id) do update
               set steam_id = excluded.steam_id, last_login_at = now(),
                   is_admin = profiles.is_admin or excluded.is_admin""",
        (user_id, steam_id, DEV_NAME, admin),
    )
    note = " (reused an existing auth user)" if orphan is not None else ""
    print(f"created dev profile {DEV_NAME} ({steam_id}){note}")
    return user_id


def main(demo: Path, *, steam_id: str | None = None, admin: bool = False) -> int:
    import psycopg
    from psycopg.rows import dict_row

    from iaserver.core.db import open_pool
    from iaserver.core.r2 import R2Store, extension_of
    from iaserver.core.settings import get_settings
    from iaserver.worker.main import Worker

    if not demo.is_file():
        print(f"demo not found: {demo}")
        return 2
    settings = get_settings()
    steam_id = steam_id or settings.dev_steam_id
    _local_only(settings.database_url_api.get_secret_value())
    _local_only(settings.database_url_worker.get_secret_value())
    if not settings.r2_account_id:
        print("R2 is not configured in .env (R2_ACCOUNT_ID / keys / bucket)")
        return 2
    try:
        ext = extension_of(demo.name)
    except ValueError as exc:
        print(exc)
        return 2

    db = psycopg.connect(settings.database_url_api.get_secret_value(), autocommit=True,
                         row_factory=dict_row)
    try:
        user_id = ensure_dev_profile(db, steam_id, admin=admin)
        data = demo.read_bytes()
        upload_sha = hashlib.sha256(data).hexdigest()
        job_id = uuid.uuid4()
        store = R2Store(settings=settings)
        key = store.incoming_key(str(job_id), ext)
        db.execute(
            """insert into jobs (job_id, kind, status, stage, upload_key, ext, declared_size,
                                 declared_sha256, attempts)
               values (%s, 'ingest', 'awaiting_upload', 'downloading', %s, %s, %s, %s, 0)""",
            (job_id, key, ext, len(data), upload_sha),
        )
        db.execute(
            """insert into upload_requests (user_id, job_id, filename, ext, declared_size,
                                            declared_sha256, status)
               values (%s, %s, %s, %s, %s, %s, 'processing')""",
            (user_id, job_id, demo.name, ext, len(data), upload_sha),
        )
        print(f"uploading {demo.name} ({len(data) / 1024 / 1024:.1f} MB) to {key}")
        store.put_bytes(key, data)
        # the job only becomes claimable once the file exists (the API does the same on complete)
        db.execute("update jobs set status = 'queued', run_after = now() where job_id = %s",
                   (job_id,))

        pool = open_pool(settings.database_url_worker.get_secret_value(), "worker_role",
                         min_size=1, max_size=2)
        try:
            worker = Worker(settings=settings, store=store, worker_id="dev-seed", pool=pool)
            worker.register()
            print("running one worker iteration (parse + bundle + upload + finish_job)…")
            worker.run_once()
        finally:
            pool.close()
        # another worker (the compose stack) may have claimed the job first: wait for it
        for _ in range(180):
            row = db.execute("select status, stage, match_id, error_code, error_message from jobs "
                             "where job_id = %s", (job_id,)).fetchone()
            if row["status"] in ("done", "duplicate", "failed"):
                break
            time.sleep(2)
        row = db.execute("select status, stage, match_id, error_code, error_message from jobs "
                         "where job_id = %s", (job_id,)).fetchone()
        if row is None or row["status"] not in ("done", "duplicate"):
            print(f"job ended as {row['status'] if row else 'missing'} at {row['stage'] if row else ''}: "
                  f"{row['error_code'] if row else ''} {row['error_message'] if row else ''}")
            return 1
        match_id = str(row["match_id"])
        db.execute("""insert into user_matches (user_id, match_id, relation)
                      values (%s, %s, 'uploader') on conflict do nothing""", (user_id, match_id))
        match = db.execute("select map, score_a, score_b from matches where match_id = %s",
                           (match_id,)).fetchone()
        print(f"\njob: {row['status']}")
        print(f"match: {match['map']} {match['score_a']}:{match['score_b']} ({match_id})")
        print(f"open:  http://localhost:3001/matches/{match_id}")
        print(f"sign in with the dev button (ENV=development, localhost) as {DEV_NAME}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", default=str(DEFAULT_DEMO))
    parser.add_argument("--steam-id", default=None,
                        help="dev steam id; must equal the API settings.dev_steam_id "
                             "(default: that setting)")
    parser.add_argument("--admin", action="store_true", help="make the dev profile an admin")
    args = parser.parse_args()
    raise SystemExit(main(Path(args.demo), steam_id=args.steam_id, admin=args.admin))
