"""3.9: upload one real demo through the compose stack (API in Docker, worker in Docker).

Run by hand (not part of pytest because it needs `docker compose up` and ~75 MB of upload):

    python scripts/compose_demo.py scripts/demos/<demo>.dem.bz2

Steps: create a throw-away profile in the local Supabase (postgres superuser), mint our session
JWT like the API does, POST /uploads, PUT the file to the presigned R2 URL with httpx, complete,
then poll GET /uploads/{id} until done and print the match id + the R2 manifest warnings.
"""

from __future__ import annotations

import hashlib
import sys
import time
import uuid
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))


def load_env() -> dict:
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def make_user(conn, steam_id: str, name: str) -> str:
    user_id = str(uuid.uuid4())
    conn.execute(
        """insert into auth.users (id, instance_id, aud, role, email, encrypted_password,
                                   email_confirmed_at, raw_app_meta_data, raw_user_meta_data,
                                   is_sso_user, is_anonymous, created_at, updated_at)
           values (%s, '00000000-0000-0000-0000-000000000000', 'authenticated', 'authenticated',
                   %s, '', now(), '{}'::jsonb, '{}'::jsonb, false, false, now(), now())""",
        (user_id, f"compose-{steam_id}-{uuid.uuid4().hex[:6]}@example.invalid"))
    conn.execute("insert into profiles (user_id, steam_id, persona_name, is_admin, last_login_at) "
                 "values (%s, %s, %s, true, now())", (user_id, steam_id, name))
    return user_id


def main(demo: Path) -> int:
    env = load_env()
    api = env.get("COMPOSE_API_URL", "http://localhost:8000")
    db_url = env.get("DATABASE_URL_API", "")
    from psycopg.conninfo import conninfo_to_dict

    host = (conninfo_to_dict(db_url).get("host") or "").strip().lower()
    if host not in ("127.0.0.1", "localhost", "::1", "host.docker.internal"):
        # this script inserts an admin profile, so it must never touch a real database
        print(f"refusing to run against {host!r}: only a local database is allowed")
        return 2

    import jwt

    steam_id = "76561190000000077"
    user_id = None
    conn = psycopg.connect(db_url, autocommit=True)
    try:
        conn.execute("delete from profiles where steam_id = %s", (steam_id,))
        user_id = make_user(conn, steam_id, "compose-demo")
        token = jwt.encode({"sub": user_id, "exp": int(time.time()) + 3600},
                           env["SESSION_SECRET"], algorithm="HS256")
        cookies = {"ia_session": token}
        origin = env.get("FRONTEND_ORIGINS", "http://localhost:3000").split(",")[0].strip()
        headers = {"X-IA-CSRF": "1", "Origin": origin}

        data = demo.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        with httpx.Client(timeout=600.0) as client:
            resp = client.post(f"{api}/uploads",
                               json={"filename": demo.name, "size": len(data), "sha256": sha},
                               cookies=cookies, headers=headers)
            resp.raise_for_status()
            created = resp.json()
            print("POST /uploads ->", created["status"], created["request_id"])
            request_id = created["request_id"]

            put = client.put(created["upload_url"], content=data,
                             headers={"content-type": "application/octet-stream"})
            print("PUT ->", put.status_code, len(data), "bytes")
            put.raise_for_status()

            done = client.post(f"{api}/uploads/{request_id}/complete", cookies=cookies,
                               headers=headers)
            done.raise_for_status()
            print("complete ->", done.json()["status"])

            deadline = time.time() + 900
            while time.time() < deadline:
                status = client.get(f"{api}/uploads/{request_id}", cookies=cookies).json()
                print("  ", status["status"], status.get("stage"))
                if status["status"] in ("done", "failed"):
                    print("final:", status)
                    if status["status"] == "done":
                        match = client.get(f"{api}/matches/{status['match_id']}").json()
                        print("match:", match["match"]["map"], match["match"]["score_a"],
                              ":", match["match"]["score_b"], "players",
                              len(match["players"]))
                        return 0
                    return 2
                time.sleep(10)
        print("timed out")
        return 1
    finally:
        if user_id:
            conn.execute("delete from profiles where user_id = %s", (user_id,))
            conn.execute("delete from auth.users where id = %s", (user_id,))
        conn.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(Path(sys.argv[1])))
