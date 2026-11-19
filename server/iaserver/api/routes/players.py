"""Player endpoints: profile, match list, cross-match metrics (backend.md §2.1, §7)."""

from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from iaserver.api.deps import current_user, get_db

router = APIRouter(tags=["players"])


def _profile_or_404(db: psycopg.Connection, steam_id: str) -> dict:
    row = db.execute("select user_id, steam_id, persona_name, avatar_url from profiles "
                     "where steam_id = %s", (steam_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no profile for this steam id")
    # §9: a redacted player has no public profile anymore, even while the Parquet rewrite runs.
    visible = db.execute("select 1 from match_players where steam_id = %s and not redacted "
                         "limit 1", (steam_id,)).fetchone()
    if visible is None:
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


@router.get("/players/{steam_id}/matches")
def player_matches(steam_id: str, db=Depends(get_db),
                   cursor: str | None = None, limit: int = Query(default=30, ge=1, le=100)) -> dict:
    _profile_or_404(db, steam_id)
    params: list = [steam_id]
    where = "mp.steam_id = %s and not mp.redacted"
    if cursor:
        where += " and mp.played_at < %s"
        params.append(cursor)
    params.append(limit)
    rows = db.execute(
        f"""select mp.match_id, mp.name, mp.team, mp.played_at, mp.map, mp.rounds_played,
                   mp.kills, mp.deaths, mp.assists, mp.adr, mp.kast_pct, mp.hs_pct, mp.impact,
                   m.score_a, m.score_b, m.winner
              from match_players mp join matches m on m.match_id = mp.match_id
             where {where} order by mp.played_at desc nulls last limit %s""", params).fetchall()
    out = [dict(r) for r in rows]
    next_cursor = str(out[-1]["played_at"]) if len(out) == limit and out[-1]["played_at"] else None
    return {"matches": out, "next_cursor": next_cursor}


@router.get("/players/{steam_id}/metrics")
def player_metrics(steam_id: str, db=Depends(get_db), ids: str | None = None,
                   last_n: int = Query(default=30, ge=1, le=200)) -> dict:
    """Σnumerator / Σdenominator over the last_n matches (backend.md §2.1, never a mean of %)."""
    _profile_or_404(db, steam_id)
    wanted = [i.strip() for i in (ids or "").split(",") if i.strip()]
    rows = db.execute(
        """select mp.metrics from match_players mp
            where mp.steam_id = %s and not mp.redacted
            order by mp.played_at desc nulls last limit %s""",
        (steam_id, last_n)).fetchall()
    sums: dict[str, dict] = {}
    for row in rows:
        metrics = (row["metrics"] or {}).get("all", {})
        for metric_id, triple in metrics.items():
            if wanted and metric_id not in wanted:
                continue
            value, num, den = triple if len(triple) == 3 else (triple[0], None, None)
            agg = sums.setdefault(metric_id, {"value": None, "num": 0.0, "den": 0.0,
                                              "matches": 0})
            agg["matches"] += 1
            if num is not None and den is not None:
                agg["num"] += float(num)
                agg["den"] += float(den)
    out = {}
    for metric_id, agg in sums.items():
        if agg["den"]:
            out[metric_id] = agg["num"] / agg["den"]
        else:
            out[metric_id] = None
    if wanted:
        out = {k: out.get(k) for k in wanted}
    return {"steam_id": steam_id, "matches": len(rows), "metrics": out}
