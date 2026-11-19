"""Player endpoints: profile, match list, cross-match metrics (backend.md §2.1, §7)."""

from __future__ import annotations

import base64
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from impactagent.metrics.registry import load_registry

from iaserver.api.deps import get_db

router = APIRouter(tags=["players"])


def _cross_match() -> dict[str, str]:
    return {m["id"]: m.get("cross_match", "recompute") for m in load_registry()}


def _profile_or_404(db: psycopg.Connection, steam_id: str) -> dict:
    row = db.execute("select user_id, steam_id, persona_name, avatar_url from profiles "
                     "where steam_id = %s", (steam_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no profile for this steam id")
    # §9: after a redaction request the profile disappears immediately (review R82); a profile
    # that simply has no matches yet still works.
    hidden = db.execute("select 1 from redactions where steam_id = %s", (steam_id,)).fetchone()
    if hidden is not None:
        raise HTTPException(status_code=404, detail="no profile for this steam id")
    return dict(row)


@router.get("/players/{steam_id}")
def get_player(steam_id: str, db=Depends(get_db)) -> dict:
    profile = _profile_or_404(db, steam_id)
    totals = db.execute(
        """select count(*) as matches, sum(kills) as kills, sum(deaths) as deaths,
                  sum(assists) as assists
             from match_players where steam_id = %s and not redacted""", (steam_id,)).fetchone()
    return {"profile": profile, "totals": dict(totals)}


def _encode_cursor(played_at, match_id) -> str:
    raw = f"{played_at.isoformat()}|{match_id}".encode()
    return base64.urlsafe_b64encode(raw).decode()


def _decode_cursor(cursor: str) -> tuple[str, str]:
    import uuid as _uuid
    from datetime import datetime

    try:
        played, match_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
        datetime.fromisoformat(played)
        str(_uuid.UUID(match_id))
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="invalid cursor") from exc
    return played, match_id


@router.get("/players/{steam_id}/matches")
def player_matches(steam_id: str, db=Depends(get_db),
                   cursor: str | None = None, limit: int = Query(default=30, ge=1, le=100)) -> dict:
    _profile_or_404(db, steam_id)
    params: list = [steam_id]
    where = "mp.steam_id = %s and not mp.redacted"
    if cursor:
        played, match_id = _decode_cursor(cursor)
        # keyset on (played_at, match_id): rows that share played_at are never skipped (R70)
        where += " and (mp.played_at, mp.match_id) < (%s::timestamptz, %s::uuid)"
        params += [played, match_id]
    params.append(limit)
    rows = db.execute(
        f"""select mp.match_id, mp.name, mp.team, mp.played_at, mp.map, mp.rounds_played,
                   mp.kills, mp.deaths, mp.assists, mp.adr, mp.kast_pct, mp.hs_pct, mp.impact,
                   m.score_a, m.score_b, m.winner
              from match_players mp join matches m on m.match_id = mp.match_id
             where {where} order by mp.played_at desc, mp.match_id desc limit %s""",
        params).fetchall()
    out = [dict(r) for r in rows]
    next_cursor = None
    if len(out) == limit:   # played_at is NOT NULL, so every page can continue
        next_cursor = _encode_cursor(out[-1]["played_at"], out[-1]["match_id"])
    return {"matches": out, "next_cursor": next_cursor}


@router.get("/players/{steam_id}/metrics")
def player_metrics(steam_id: str, db=Depends(get_db), ids: str | None = None,
                   last_n: int = Query(default=30, ge=1, le=200)) -> dict:
    """Combine the last_n matches by each metric's `cross_match` rule (backend.md §2.1, R70).

    `sum_numden` -> Σnum/Σden, `sum` -> Σvalue, `recompute` (medians, hltv) -> null: those have
    to be recomputed from the Parquet tables."""
    _profile_or_404(db, steam_id)
    wanted = [i.strip() for i in (ids or "").split(",") if i.strip()]
    rules = _cross_match()
    rows = db.execute(
        """select mp.metrics from match_players mp
            where mp.steam_id = %s and not mp.redacted
            order by mp.played_at desc limit %s""",
        (steam_id, last_n)).fetchall()
    sums: dict[str, dict] = {}
    for row in rows:
        metrics = (row["metrics"] or {}).get("all", {})
        for metric_id, triple in metrics.items():
            if wanted and metric_id not in wanted:
                continue
            rule = rules.get(metric_id, "recompute")
            if rule == "recompute":
                sums.setdefault(metric_id, {"value": None, "num": 0.0, "den": 0.0})
                continue
            value, num, den = triple if len(triple) == 3 else (triple[0], None, None)
            agg = sums.setdefault(metric_id, {"value": None, "num": 0.0, "den": 0.0})
            if rule == "sum_numden" and num is not None and den is not None:
                agg["num"] += float(num)
                agg["den"] += float(den)
            elif value is not None:
                agg["value"] = (agg["value"] or 0.0) + float(value)
    out = {}
    for metric_id, agg in sums.items():
        rule = rules.get(metric_id, "recompute")
        if rule == "sum_numden":
            out[metric_id] = agg["num"] / agg["den"] if agg["den"] else None
        elif rule == "sum":
            out[metric_id] = agg["value"]
        else:
            out[metric_id] = None
    if wanted:
        out = {k: out.get(k) for k in wanted}
    return {"steam_id": steam_id, "matches": len(rows), "metrics": out}
