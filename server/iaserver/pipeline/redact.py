"""Redaction of a bundle's Parquet / JSON files (backend.md §9).

Lives under `pipeline/` so the worker does not import the FastAPI package (review R65).

Rules (review R88): only cells that equal a redacted id are rewritten, so other values keep
their dtype and nulls stay null; a name is replaced only in the rows of its own redacted id;
`replay/…/meta.json` is rewritten field by field. The manifest is updated so the upload check
still passes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable, Mapping

import pandas as pd

from iaserver.pipeline.bundle import _file_info

PLAYER = "Player"
NAME_SUFFIXES = ("name", "_name", "_persona")


def pseudonym(steam_id: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}:{steam_id}".encode()).hexdigest()[:12]
    return f"redacted-{digest}"


def numeric_pseudonym(steam_id: str, salt: str) -> int:
    """A stable int64 for id columns that are numeric (`state_ticks.steamid` is uint64), so the
    column keeps its dtype and Parquet round-trips (review R88)."""
    digest = hashlib.sha256(f"{salt}:{steam_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


def _id_mask(series: pd.Series, ids: set[str]) -> pd.Series:
    """Rows whose value is one of `ids`, without turning the whole column into strings."""
    mask = series.astype("string").isin(ids)
    return mask.fillna(False)


def redact_table(df: pd.DataFrame, steam_ids: Iterable[str], salt: str,
                 names: Mapping[str, str] | Iterable[str] = ()) -> pd.DataFrame:
    """Replace the redacted ids (and the names of their rows) in one table."""
    ids = {str(s) for s in steam_ids}
    if isinstance(names, Mapping):
        name_map = {str(k): str(v) for k, v in names.items() if v}
        name_set: set[str] = set()
    else:
        name_map = {}
        name_set = {str(n) for n in names if n}
    out = df.copy()

    id_columns = [c for c in out.columns if _id_mask(out[c], ids).any()]
    row_masks: dict[str, pd.Series] = {}
    for col in id_columns:
        mask = _id_mask(out[col], ids)
        row_masks[col] = mask
        values = out[col]
        if pd.api.types.is_integer_dtype(values):
            mapped = [numeric_pseudonym(str(v), salt) if m else v
                      for v, m in zip(values, mask)]
            # keep the original width (state_ticks.steamid is uint64, review R94)
            out[col] = pd.Series(mapped, index=out.index).astype(values.dtype)
        else:
            out[col] = pd.Series([pseudonym(str(v), salt) if m else v
                                  for v, m in zip(values, mask)], index=out.index)

    # names: only in the row of the redacted id, never in other rows or other columns
    for col in out.columns:
        lower = str(col).lower()
        if not any(lower == s or lower.endswith(s) for s in NAME_SUFFIXES):
            continue
        for id_col, mask in row_masks.items():
            row_ids = df[id_col].astype("string")
            for sid, name in name_map.items():
                hit = mask & (row_ids == sid) & (out[col].astype("string") == name)
                if hit.any():
                    out.loc[hit, col] = PLAYER
            if name_set:
                hit = mask & out[col].astype("string").isin(name_set)
                if hit.any():
                    out.loc[hit, col] = PLAYER
    return out


def _redact_json(obj, ids: set[str], mapping: dict[str, str], names: dict[str, str]):
    """Replace ids anywhere and a player's name only next to their own id."""
    if isinstance(obj, list):
        return [_redact_json(v, ids, mapping, names) for v in obj]
    if not isinstance(obj, dict):
        if isinstance(obj, str):
            return mapping.get(obj, obj)
        return obj

    out = {}
    redacted_here: list[str] = []
    for key, value in obj.items():
        if isinstance(value, str) and value in ids:
            out[key] = mapping[value]
            redacted_here.append(value)
        elif key.lower() in ("steam_id", "steamid", "id") and str(value) in ids:
            out[key] = mapping[str(value)]
            redacted_here.append(str(value))
        else:
            out[key] = _redact_json(value, ids, mapping, names)
    for key, value in out.items():
        lower = str(key).lower()
        if any(lower == s or lower.endswith(s) for s in NAME_SUFFIXES) and isinstance(value, str):
            if any(names.get(sid) == value for sid in redacted_here):
                out[key] = PLAYER
    return out


def redact_bundle(bundle_dir: str | Path, steam_ids: Iterable[str], salt: str,
                  names: Mapping[str, str] | Iterable[str] = ()) -> list[str]:
    """Rewrite every file of the bundle that contains a redacted id / name; -> changed paths."""
    d = Path(bundle_dir)
    manifest_path = d / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    ids = {str(s) for s in steam_ids}
    mapping = {sid: pseudonym(sid, salt) for sid in ids}
    if isinstance(names, Mapping):
        name_map: dict[str, str] = {str(k): str(v) for k, v in names.items() if v}
        name_arg: Mapping[str, str] | set[str] = name_map
    else:
        name_map = {}
        name_arg = {str(n) for n in names if n}
    changed: list[str] = []

    for info in manifest["layers"].values():
        rel_prefix = info["prefix"]
        for name in info["files"]:
            path = d / rel_prefix / name
            if name.endswith(".parquet"):
                df = pd.read_parquet(path)
                new = redact_table(df, ids, salt, name_arg)
                if new.equals(df):
                    continue
                new.to_parquet(path, index=False)
                info["files"][name] = _file_info(path, len(new))
                changed.append(f"{rel_prefix}/{name}")
            elif name.endswith(".json"):
                obj = json.loads(path.read_text(encoding="utf-8"))
                new_obj = _redact_json(obj, ids, mapping, name_map)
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
