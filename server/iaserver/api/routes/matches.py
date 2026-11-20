"""Match endpoints (backend.md §7). Matches are unlisted: a link is enough to read one."""

from __future__ import annotations

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query

from iaserver.api.deps import current_user, get_db, get_reader, parse_uuid
from iaserver.core.parquet import ParquetError, ParquetReader

router = APIRouter(tags=["matches"])

# Public match fields: never dem_sha256 / fingerprint — knowing the sha256 lets anyone claim the
# match through POST /uploads without the file (§5.3, review R71).
MATCH_FIELDS = ("match_id", "map", "tickrate", "rounds_played", "score_a", "score_b", "winner",
                "client_build", "played_at", "pipeline_version", "created_at")
PLAYER_ROUND_FIELDS = ("round_no", "side", "kills", "deaths", "assists", "damage", "survived",
                       "was_traded", "kast", "equip_value", "rating")


def _match_or_404(db: psycopg.Connection, match_id) -> dict:
    row = db.execute("select * from matches where match_id = %s", (match_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="match not found")
    return dict(row)


def _public_match(match: dict) -> dict:
    return {k: match.get(k) for k in MATCH_FIELDS}


def _hidden_ids(db: psycopg.Connection, match_id) -> set[str]:
    """Steam ids redacted in this match: their rows are dropped from Parquet responses (§9)."""
    rows = db.execute("select steam_id from match_players where match_id = %s and redacted",
                      (match_id,)).fetchall()
    return {str(r["steam_id"]) for r in rows}


def _artifacts(db: psycopg.Connection, match: dict) -> dict[str, dict]:
    """Artifact row per layer, pinned to the version this match currently uses (review R66)."""
    rows = db.execute("select * from match_artifacts where match_id = %s",
                      (match["match_id"],)).fetchall()
    parse_version = str(match.get("pipeline_version") or "").split("-", 1)[0]
    chosen: dict[str, dict] = {}
    replay: list[dict] = []
    for r in rows:
        row = dict(r)
        if r["layer"] == "derived" and r["version"] == match.get("pipeline_version"):
            chosen["derived"] = row
        elif r["layer"] in ("events", "snapshot") and r["version"] == parse_version:
            chosen[r["layer"]] = row
        elif r["layer"] == "replay":
            replay.append(row)
    if replay:
        chosen["replay"] = max(replay, key=lambda e: str(e.get("created_at")))
    return chosen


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
    return {"match": _public_match(match), "players": out_players}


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
    if player is None or player["redacted"]:
        # a redacted player has no steam_id anymore: 404 instead of a lookup oracle (§9)
        raise HTTPException(status_code=404, detail="player not in this match")
    player = dict(player)
    player.pop("redacted", None)
    cols = ", ".join(PLAYER_ROUND_FIELDS)
    rounds = db.execute(
        f"select {cols} from player_rounds where match_id = %s and steam_id = %s "
        "order by round_no", (match["match_id"], steam_id)).fetchall()
    return {"player": player, "rounds": [dict(r) for r in rounds]}


@router.get("/matches/{match_id}/wp")
def get_wp(match_id: str, db=Depends(get_db), reader: ParquetReader = Depends(get_reader),
           max_points: int = Query(default=400, ge=20, le=2000)) -> dict:
    """Win-probability track for the round timeline (wp_states + the public WP model).

    `max_points` is a hint: the first and last state of every round are always kept, so a long
    match can return more points than asked (2 × rounds at minimum).
    """
    from impactagent.ratings.wp_model import predict_wp

    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    derived = _artifacts(db, match).get("derived")
    if not derived:
        raise HTTPException(status_code=404, detail="derived tables are not stored for this match")
    try:
        df = reader.read(match["dem_sha256"], derived["r2_prefix"], "wp_states")
        if len(df):
            df = df.sort_values(["round_no", "tick"], kind="stable")
        prob = predict_wp(df) if len(df) else None
    except (ParquetError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=502, detail=f"cannot read wp_states: {exc}") from exc
    if prob is None:
        return {"points": [], "rounds": [], "tickrate": match.get("tickrate")}
    by_round: dict[int, list[dict]] = {}
    rounds: dict[int, dict] = {}
    for row, wp in zip(df.to_dict(orient="records"), prob):
        round_no = int(row["round_no"])
        value = round(float(wp), 4)
        by_round.setdefault(round_no, []).append(
            {"round_no": round_no, "tick": int(row["tick"]), "wp": value})
        entry = rounds.setdefault(round_no, {
            "round_no": round_no,
            "winner_side": "T" if int(row.get("t_won") or 0) == 1 else "CT",
            "opening_wp": value,
            "closing_wp": value,
        })
        entry["closing_wp"] = value
    budget = max(2, max_points // max(1, len(by_round)))
    points = []
    for round_no in sorted(by_round):
        states = by_round[round_no]
        if len(states) > budget:
            step = (len(states) - 1) / (budget - 1)
            picked = sorted({min(len(states) - 1, round(i * step)) for i in range(budget)})
            states = [states[i] for i in picked]
        points.extend(states)
    return {"points": points, "rounds": [rounds[k] for k in sorted(rounds)],
            "tickrate": match.get("tickrate")}


@router.get("/matches/{match_id}/kills")
def get_kills(match_id: str, db=Depends(get_db), reader: ParquetReader = Depends(get_reader),
              round_no: int | None = Query(default=None, ge=1)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    artifacts = _artifacts(db, match)
    events = artifacts.get("events")
    if not events:
        raise HTTPException(status_code=404, detail="event tables are not stored for this match")
    try:
        df = reader.read(match["dem_sha256"], events["r2_prefix"], "kills")
    except (ParquetError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=f"cannot read kills: {exc}") from exc
    if round_no is not None:
        df = df[df["round_no"] == round_no]
    hidden = _hidden_ids(db, match["match_id"])
    if hidden:
        # §9: the Parquet is rewritten by the redact job, but before that (or if it fails) the
        # ids are blanked — the kill stays in the feed, only the identity is gone (review R81).
        for col in ("attacker_id", "victim_id", "assister_id"):
            if col in df.columns:
                mask = df[col].astype(str).isin(hidden)
                if mask.any():
                    df.loc[mask, col] = None
    return {"kills": df.replace({float("nan"): None}).to_dict(orient="records")}


@router.get("/matches/{match_id}/rating-breakdown")
def rating_breakdown(match_id: str, steam_id: str, db=Depends(get_db),
                     reader: ParquetReader = Depends(get_reader)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    player = db.execute("select redacted from match_players where match_id = %s and steam_id = %s",
                        (match["match_id"], steam_id)).fetchone()
    if player is None or player["redacted"]:
        raise HTTPException(status_code=404, detail="player not in this match")
    derived = _artifacts(db, match).get("derived")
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
