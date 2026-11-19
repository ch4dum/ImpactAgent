"""Privacy request (backend.md §9): create the redaction row, hide the player, queue the job.

The Parquet rewrite itself lives in `iaserver.pipeline.redact` so the worker does not import
this module (review R65).
"""

from __future__ import annotations

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from iaserver.core.settings import Settings


def redact_current_user(db, user: dict, settings: Settings) -> dict:
    """Create the redaction row, hide the name right away and queue the Parquet rewrite (§9)."""
    steam_id = user["steam_id"]
    with db.transaction():
        # the same advisory lock finish_job takes per steam id, so an ingest running at the same
        # time either sees this redaction or queues a rewrite for it (review R96)
        db.execute("select pg_advisory_xact_lock(hashtext(%s))", (steam_id,))
        db.execute(
            """insert into redactions (steam_id, requested_by, scope)
               values (%s, %s, 'profile')
               on conflict (steam_id) do update set requested_by = excluded.requested_by""",
            (steam_id, user["user_id"]))
        db.execute("update match_players set redacted = true where steam_id = %s", (steam_id,))
        rows = db.execute(
            """select distinct mp.match_id, m.dem_sha256, mp.name
                 from match_players mp join matches m on m.match_id = mp.match_id
                where mp.steam_id = %s""", (steam_id,)).fetchall()
        targets = [{"match_id": str(r["match_id"]), "dem_sha256": r["dem_sha256"],
                    "name": r["name"]} for r in rows]
        job = None
        if targets:  # a user without matches has nothing to rewrite in R2
            job = db.execute(
                """insert into jobs (kind, status, progress) values ('redact', 'queued', %s)
                   returning job_id""",
                (Jsonb({"steam_ids": [steam_id], "targets": targets}),)).fetchone()
    return {"steam_id": steam_id, "matches": [t["match_id"] for t in targets],
            "job_id": None if job is None else str(job["job_id"])}


def require_steam_id(steam_id: str) -> str:
    if not (len(steam_id) == 17 and steam_id.isdigit()):
        raise HTTPException(status_code=400, detail="invalid steam_id")
    return steam_id
