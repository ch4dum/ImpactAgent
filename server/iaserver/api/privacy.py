"""Privacy: redaction request (backend.md §9) and the Parquet rewrite of a redact job."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from iaserver.core.settings import Settings

# Columns that carry a steam_id somewhere in a bundle table.
ID_COLUMNS = ("steam_id", "attacker_id", "victim_id", "assister_id", "thrower_id", "dead_id",
              "killer_id", "teammate_id", "shooter_id", "carrier")
NAME_COLUMNS = ("name", "attacker_name", "victim_name")


def pseudonym(steam_id: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}:{steam_id}".encode()).hexdigest()[:12]
    return f"redacted-{digest}"


def redact_table(df: pd.DataFrame, steam_ids: set[str], salt: str) -> pd.DataFrame:
    """Replace the steam ids and names of `steam_ids` in one table (returns a copy)."""
    out = df.copy()
    for col in ID_COLUMNS:
        if col not in out.columns:
            continue
        out[col] = out[col].map(
            lambda v: pseudonym(str(v), salt) if v is not None and str(v) in steam_ids else v)
    for col in NAME_COLUMNS:
        if col not in out.columns:
            continue
        mask = np.zeros(len(out), dtype=bool)
        for id_col in ("steam_id", "attacker_id", "victim_id"):
            if id_col in df.columns:
                mask |= df[id_col].astype(str).isin(steam_ids).to_numpy()
        if mask.any():
            out.loc[mask, col] = "Player"
    return out


def redact_bundle(bundle_dir: str | Path, steam_ids: list[str], salt: str,
                  layers: tuple[str, ...] = ("events", "derived", "replay")) -> list[str]:
    """Rewrite every Parquet file that contains one of `steam_ids`; -> changed relative paths.
    The manifest is updated for the changed files so the upload check still matches."""
    import json

    from iaserver.pipeline.bundle import _file_info

    d = Path(bundle_dir)
    manifest_path = d / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    wanted = {str(s) for s in steam_ids}
    changed: list[str] = []
    for layer, info in manifest["layers"].items():
        if layer not in layers:
            continue
        for name in info["files"]:
            if not name.endswith(".parquet"):
                continue
            path = d / info["prefix"] / name
            df = pd.read_parquet(path)
            new = redact_table(df, wanted, salt)
            if new.equals(df):
                continue
            new.to_parquet(path, index=False)
            info["files"][name] = _file_info(path, len(new))
            changed.append(f"{info['prefix']}/{name}")
    if changed:
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    return changed


def redact_current_user(db, user: dict, settings: Settings) -> dict:
    """Create the redaction row, hide the name right away and queue the Parquet rewrite (§9)."""
    steam_id = user["steam_id"]
    with db.transaction():
        db.execute(
            """insert into redactions (steam_id, requested_by, scope)
               values (%s, %s, 'profile')
               on conflict (steam_id) do update set requested_by = excluded.requested_by""",
            (steam_id, user["user_id"]))
        db.execute("update match_players set redacted = true where steam_id = %s", (steam_id,))
        rows = db.execute(
            """select distinct mp.match_id, m.dem_sha256
                 from match_players mp join matches m on m.match_id = mp.match_id
                where mp.steam_id = %s""", (steam_id,)).fetchall()
        targets = [{"match_id": str(r["match_id"]), "dem_sha256": r["dem_sha256"]} for r in rows]
        job = db.execute(
            """insert into jobs (kind, status, progress) values ('redact', 'queued', %s)
               returning job_id""",
            (Jsonb({"steam_ids": [steam_id], "targets": targets}),)).fetchone()
    return {"steam_id": steam_id, "matches": [t["match_id"] for t in targets],
            "job_id": str(job["job_id"])}


def require_steam_id(steam_id: str) -> str:
    if not (len(steam_id) == 17 and steam_id.isdigit()):
        raise HTTPException(status_code=400, detail="invalid steam_id")
    return steam_id
