"""Match endpoints (backend.md §7). Matches are unlisted: a link is enough to read one."""

from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from iaserver.api.deps import current_user, get_db, get_reader, parse_uuid
from iaserver.core.parquet import ParquetError, ParquetReader

router = APIRouter(tags=["matches"])


def _match_or_404(db: psycopg.Connection, match_id) -> dict:
    row = db.execute("select * from matches where match_id = %s", (match_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="match not found")
    return dict(row)


def _artifacts(db: psycopg.Connection, match_id) -> dict[str, dict]:
    rows = db.execute("select * from match_artifacts where match_id = %s", (match_id,)).fetchall()
    return {r["layer"]: dict(r) for r in rows}


@router.get("/matches/{match_id}")
def get_match(match_id: str, db=Depends(get_db)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    players = db.execute(
        """select steam_id, name, team, rounds_played, kills, deaths, assists, adr, kast_pct,
                  hs_pct, impact, metrics, redacted
             from match_players where match_id = %s order by kills desc nulls last""",
        (match["match_id"],)).fetchall()
    out_players = []
    for i, p in enumerate(players):
        p = dict(p)
        if p.pop("redacted"):
            p["steam_id"] = None
            p["name"] = f"Player {i + 1}"
        out_players.append(p)
    return {"match": match, "players": out_players}


@router.get("/matches/{match_id}/rounds")
def get_rounds(match_id: str, db=Depends(get_db)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    rounds = db.execute("select * from rounds where match_id = %s order by round_no",
                        (match["match_id"],)).fetchall()
    return {"rounds": [dict(r) for r in rounds]}


@router.get("/matches/{match_id}/players/{steam_id}")
def get_match_player(match_id: str, steam_id: str, db=Depends(get_db)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    player = db.execute("select * from match_players where match_id = %s and steam_id = %s",
                        (match["match_id"], steam_id)).fetchone()
    if player is None:
        raise HTTPException(status_code=404, detail="player not in this match")
    player = dict(player)
    redacted = player.pop("redacted")
    if redacted:
        player["steam_id"] = None
        player["name"] = "Player"
    rounds = db.execute(
        "select * from player_rounds where match_id = %s and steam_id = %s order by round_no",
        (match["match_id"], steam_id)).fetchall()
    return {"player": player, "rounds": [dict(r) for r in rounds]}


@router.get("/matches/{match_id}/kills")
def get_kills(match_id: str, db=Depends(get_db), reader: ParquetReader = Depends(get_reader),
              round_no: int | None = Query(default=None, ge=1)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    artifacts = _artifacts(db, match["match_id"])
    events = artifacts.get("events")
    if not events:
        raise HTTPException(status_code=404, detail="event tables are not stored for this match")
    try:
        df = reader.read(match["dem_sha256"], events["r2_prefix"], "kills")
    except (ParquetError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"cannot read kills: {exc}") from exc
    if round_no is not None:
        df = df[df["round_no"] == round_no]
    return {"kills": df.replace({float("nan"): None}).to_dict(orient="records")}


@router.get("/matches/{match_id}/rating-breakdown")
def rating_breakdown(match_id: str, steam_id: str, db=Depends(get_db),
                     reader: ParquetReader = Depends(get_reader)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    derived = _artifacts(db, match["match_id"]).get("derived")
    if not derived:
        raise HTTPException(status_code=404, detail="derived tables are not stored")
    try:
        df = reader.read(match["dem_sha256"], derived["r2_prefix"], "rating_events")
    except (ParquetError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"cannot read rating_events: {exc}") from exc
    df = df[df["steam_id"].astype(str) == str(steam_id)]
    per_part = (df.groupby(["part", "category"])["delta"].agg(["sum", "count"])
                .reset_index().to_dict(orient="records"))
    return {"steam_id": steam_id, "parts": per_part,
            "total": float(df["delta"].sum()) if len(df) else 0.0}


@router.delete("/matches/{match_id}")
def unlink_match(match_id: str, user: dict = Depends(current_user),
                 db=Depends(get_db)) -> dict:
    """§7: remove the match from my account (the match itself stays for the other players)."""
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    db.execute("delete from user_matches where user_id = %s and match_id = %s",
               (user["user_id"], match["match_id"]))
    return {"ok": True}
