"""Redaction of a bundle's Parquet / JSON files (backend.md §9).

Lives under `pipeline/` so the worker does not import the FastAPI package (review R65). Every
column that carries a redacted steam id is rewritten (no fixed column list), names become
"Player", `replay/…/meta.json` is rewritten too, and the manifest is updated so the upload
check still passes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable

import pandas as pd

from iaserver.pipeline.bundle import _file_info

PLAYER = "Player"


def pseudonym(steam_id: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}:{steam_id}".encode()).hexdigest()[:12]
    return f"redacted-{digest}"


def _is_id_value(value, ids: set[str]) -> bool:
    return value is not None and str(value) in ids


def redact_table(df: pd.DataFrame, steam_ids: Iterable[str], salt: str,
                 names: Iterable[str] = ()) -> pd.DataFrame:
    """Replace every occurrence of `steam_ids` (and their names) in one table.

    Any column whose value equals a redacted id is rewritten, whatever its dtype (state_ticks
    keeps `steamid` as uint64), so a new id column cannot leak (review R65)."""
    ids = {str(s) for s in steam_ids}
    name_values = {str(n) for n in names if n}
    out = df.copy()
    mapping = {sid: pseudonym(sid, salt) for sid in ids}
    for col in out.columns:
        as_str = out[col].astype(str)
        hit = as_str.isin(ids)
        if hit.any():
            out[col] = as_str.where(~hit, as_str.map(mapping))
            continue
        if name_values:
            name_hit = as_str.isin(name_values)
            if name_hit.any():
                out[col] = as_str.where(~name_hit, PLAYER)
    return out


def _redact_json(obj, ids: dict[str, str], names: set[str]):
    if isinstance(obj, dict):
        return {k: _redact_json(v, ids, names) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact_json(v, ids, names) for v in obj]
    if isinstance(obj, str):
        if obj in ids:
            return ids[obj]
        if obj in names:
            return PLAYER
    return obj


def redact_bundle(bundle_dir: str | Path, steam_ids: Iterable[str], salt: str,
                  names: Iterable[str] = ()) -> list[str]:
    """Rewrite every file of the bundle that contains a redacted id / name; -> changed paths."""
    d = Path(bundle_dir)
    manifest_path = d / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ids = {str(s) for s in steam_ids}
    mapping = {sid: pseudonym(sid, salt) for sid in ids}
    name_values = {str(n) for n in names if n}
    changed: list[str] = []

    for info in manifest["layers"].values():
        rel_prefix = info["prefix"]
        for name in info["files"]:
            path = d / rel_prefix / name
            if name.endswith(".parquet"):
                df = pd.read_parquet(path)
                new = redact_table(df, ids, salt, name_values)
                if new.equals(df):
                    continue
                new.to_parquet(path, index=False)
                info["files"][name] = _file_info(path, len(new))
                changed.append(f"{rel_prefix}/{name}")
            elif name.endswith(".json"):
                obj = json.loads(path.read_text(encoding="utf-8"))
                new_obj = _redact_json(obj, mapping, name_values)
                if new_obj == obj:
                    continue
                path.write_text(json.dumps(new_obj, ensure_ascii=False, indent=1),
                                encoding="utf-8")
                info["files"][name] = _file_info(path, 1)
                changed.append(f"{rel_prefix}/{name}")

    if changed:
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    return changed
