"""Bundle -> Postgres rows (backend.md §2, §10 `pipeline/rows.py`).

Pure functions: a manifest + the bundle's event / derived tables in, `finish_job` payload dicts
out. No database handle is opened here, so the mapping is unit-testable and the worker can build
the payload from a bundle on local disk before uploading it to R2.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

import pandas as pd

# PG scoreboard columns come from these metric ids (backend.md §2 `match_players`).
BOARD = {
    "rounds_played": "rounds",
    "kills": "kills",
    "deaths": "deaths",
    "assists": "assists",
    "adr": "adr",
    "kast_pct": "kast",
    "hs_pct": "hs_kill_pct",
    "impact": "impact",
}


def _clean(value: Any) -> Any:
    """NaN / NaT / numpy scalars -> JSON-friendly Python values."""
    if value is None:
        return None
    if isinstance(value, (list, dict)):
        return value
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return None if pd.isna(value) else _iso(value)
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return _clean(value.item())
        except (AttributeError, ValueError):
            return str(value)
    if pd.isna(value):
        return None
    return value


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def score(rounds: pd.DataFrame) -> tuple[int, int, str]:
    """(score_a, score_b, winner). Team `a` is the team that started on CT (data-model §2.1)."""
    if not len(rounds):
        return 0, 0, "draw"
    won_by = rounds.apply(
        lambda r: r["ct_team"] if r["winner_side"] == "CT" else r["t_team"], axis=1)
    a = int((won_by == "a").sum())
    b = int((won_by == "b").sum())
    return a, b, ("a" if a > b else "b" if b > a else "draw")


def fingerprint(map_name: str, rounds_played: int, score_a: int, score_b: int,
                steam_ids) -> str:
    """`map|rounds|score_a-score_b|steam_ids` — the same match identity as
    `impactagent.ratings.wp_states.match_fingerprint` but with team a/b scores instead of the
    T/CT split, stored as one text column."""
    ids = ",".join(sorted(str(s) for s in steam_ids))
    return f"{map_name}|{rounds_played}|{score_a}-{score_b}|{ids}"


def metric_jsonb(metric_values: pd.DataFrame, steam_id: str) -> dict[str, dict[str, list]]:
    """One player's long `metric_values` (scope `all`) -> {"all": {"adr": [value, num, den]}}."""
    rows = metric_values[metric_values["steam_id"].astype(str) == str(steam_id)]
    return {"all": {r.metric_id: [_clean(r.value), _clean(r.numerator), _clean(r.denominator)]
                    for r in rows.itertuples(index=False)}}


def match_row(manifest: dict, events: dict, *, played_at: datetime | None = None) -> dict:
    rounds = events["rounds"]
    a, b, winner = score(rounds)
    played = played_at or datetime.now(timezone.utc)
    return {
        "dem_sha256": manifest["dem_sha256"],
        "fingerprint": fingerprint(manifest["map"], len(rounds), a, b,
                                   events["players"]["steam_id"]),
        "map": manifest["map"],
        "tickrate": int(manifest["tickrate"]) if manifest.get("tickrate") else None,
        "rounds_played": int(len(rounds)),
        "score_a": a,
        "score_b": b,
        "winner": winner,
        "client_build": manifest.get("client_build"),
        "played_at": _iso(played),
        "pipeline_version": manifest["pipeline_version"],
        # upload / mm / faceit (pipeline/source.py); finish_job ignores it, the worker writes it
        # through register_match_source (migration 0006)
        "source": manifest.get("source") or "upload",
    }


def player_rows(metrics: pd.DataFrame, metric_values: pd.DataFrame, map_name: str,
                played_at: datetime) -> list[dict]:
    """Scoreboard columns + the full metric jsonb, one dict per player.

    `adr` / `kast_pct` / `hs_pct` keep the raw fraction of `metrics` (`hs_pct` is the
    `hs_kill_pct` metric); the UI multiplies by 100 for display, exactly like the jsonb.
    `played_at` is the match's single value (backend.md §13: upload time when the demo has no
    date) — the caller passes the same one to `match_row`, so both rows agree."""
    played = _iso(played_at)
    out = []
    for _, r in metrics.iterrows():
        sid = str(r["steam_id"])
        out.append({
            "steam_id": sid,
            "name": _clean(r.get("name")),
            "team": _clean(r.get("team")),
            "played_at": played,
            "map": map_name,
            "rounds_played": _int(r.get("rounds")),
            "kills": _int(r.get("kills")),
            "deaths": _int(r.get("deaths")),
            "assists": _int(r.get("assists")),
            "adr": _clean(r.get("adr")),
            "kast_pct": _clean(r.get("kast")),
            "hs_pct": _clean(r.get("hs_kill_pct")),
            "impact": _clean(r.get("impact")),
            "metrics": metric_jsonb(metric_values, sid),
            "redacted": False,
        })
    return out


def _int(value: Any) -> int | None:
    value = _clean(value)
    return None if value is None else int(value)


def round_rows(events: dict) -> list[dict]:
    rounds = events["rounds"]
    bomb = events.get("bomb")
    sites = {}
    if bomb is not None and len(bomb):
        plants = bomb[bomb["type"] == "plant"]
        for r in plants.itertuples(index=False):
            sites.setdefault(int(r.round_no), _clean(r.site))
    out = []
    for r in rounds.itertuples(index=False):
        site = sites.get(int(r.round_no))
        out.append({
            "round_no": int(r.round_no),
            "winner_side": _clean(r.winner_side),
            "win_reason": _clean(r.win_reason),
            "ct_team": _clean(r.ct_team),
            "plant_site": None if site is None else str(site),
            "ct_equip_value": _int(r.ct_equip_value),
            "t_equip_value": _int(r.t_equip_value),
            "ct_buy_type": _clean(r.ct_buy_type),
            "t_buy_type": _clean(r.t_buy_type),
        })
    return out


def player_round_rows(derived: dict) -> list[dict]:
    pr = derived["player_rounds"]
    ratings = derived["player_round_ratings"]
    rating = {(int(r.round_no), str(r.steam_id)): _clean(r.rating)
              for r in ratings.itertuples(index=False)}
    out = []
    for r in pr.itertuples(index=False):
        sid = str(r.steam_id)
        out.append({
            "round_no": int(r.round_no),
            "steam_id": sid,
            "side": _clean(r.side),
            "kills": _int(r.kills),
            "deaths": _int(r.deaths),
            "assists": _int(r.assists),
            "damage": _clean(r.damage),
            "survived": _clean(bool(r.survived)),
            "was_traded": _clean(bool(r.traded)),
            "kast": _clean(bool(r.kast)),
            "equip_value": _int(r.equip_value),
            "rating": rating.get((int(r.round_no), sid)),
        })
    return out


def artifact_rows(manifest: dict) -> list[dict]:
    """manifest `layers` -> match_artifacts rows (one per layer)."""
    out = []
    for layer, info in manifest.get("layers", {}).items():
        prefix = info["prefix"]
        files = info.get("files", {})
        out.append({
            "layer": layer,
            "version": prefix.rsplit("/", 1)[-1],
            "r2_prefix": prefix,
            "bytes": sum(int(f.get("bytes", 0)) for f in files.values()),
            "files": files,
        })
    return out


def versions_payload(versions: dict, version: str) -> dict:
    """`versions.components()` -> the pipeline_versions row shape finish_job expects."""
    return {
        "version": version,
        "parse_version": versions.get("parse_version"),
        "metrics_version": versions.get("metrics_sha256"),
        "wp_model": versions.get("wp_model"),
        "credit_version": versions.get("credit_sha256"),
        "impact_spec": versions.get("impact_spec"),
        "git_sha": versions.get("git_sha"),
        "components": versions,
    }


def bundle_payload(manifest: dict, events: dict, derived: dict,
                   versions: dict | None = None,
                   played_at: datetime | None = None) -> dict:
    """ingest payload for finish_job: {"status": "done", "match": {...}, "players": [...], …}.

    `played_at` is chosen once here and used for `matches` and every `match_players` row."""
    map_name = manifest["map"]
    played = played_at or datetime.now(timezone.utc)
    return {
        "status": "done",
        "match": match_row(manifest, events, played_at=played),
        "players": player_rows(derived["metrics"], derived["metric_values"], map_name,
                               played_at=played),
        "rounds": round_rows(events),
        "player_rounds": player_round_rows(derived),
        "artifacts": artifact_rows(manifest),
        "versions": versions_payload(versions, manifest["pipeline_version"]) if versions else {},
    }


def match_payload(bundle, *, versions: dict | None = None,
                  played_at: datetime | None = None) -> dict:
    """Same as `bundle_payload`, straight from a `run_match` MatchBundle."""
    manifest = {
        "dem_sha256": bundle.sha256,
        "map": bundle.map_name,
        "tickrate": bundle.tickrate,
        "client_build": bundle.client_build,
        "pipeline_version": bundle.pipeline_version,
        "layers": {},
    }
    return bundle_payload(manifest, bundle.events, bundle.derived, versions, played_at)
