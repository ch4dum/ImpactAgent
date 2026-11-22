"""Match endpoints (backend.md §7). Matches are unlisted: a link is enough to read one."""

from __future__ import annotations

import logging

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from impactagent.metrics.aim_score import aim_score_value
from iaserver.analysis.replay_view import label_map
from iaserver.api.deps import current_user, get_db, get_reader, optional_user, parse_uuid
from iaserver.core.parquet import ParquetError, ParquetReader

router = APIRouter(tags=["matches"])
logger = logging.getLogger(__name__)

# Public match fields: never dem_sha256 / fingerprint — knowing the sha256 lets anyone claim the
# match through POST /uploads without the file (§5.3, review R71).
MATCH_FIELDS = ("match_id", "map", "tickrate", "rounds_played", "score_a", "score_b", "winner",
                "client_build", "played_at", "pipeline_version", "created_at", "source")
PLAYER_ROUND_FIELDS = ("round_no", "side", "kills", "deaths", "assists", "damage", "survived",
                       "was_traded", "kast", "equip_value", "rating")


def _match_or_404(db: psycopg.Connection, match_id) -> dict:
    row = db.execute("select * from matches where match_id = %s", (match_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="match not found")
    return dict(row)


def _public_match(match: dict) -> dict:
    out = {k: match.get(k) for k in MATCH_FIELDS}
    played, created = match.get("played_at"), match.get("created_at")
    try:
        gap = abs((played - created).total_seconds())
    except (TypeError, AttributeError):
        gap = None
    # finish_job stores the upload time when the demo carries no match date; say so in the UI
    out["played_at_is_upload"] = bool(gap is not None and gap < 120)
    return out


def _team_name(team) -> str | None:
    return {"a": "Team A", "b": "Team B"}.get(str(team)) if team is not None else None


def _round_context(db: psycopg.Connection, match: dict, reader: ParquetReader | None) -> dict:
    """Ticks per round (events) and the A/B site (replay + kill places), best effort.

    Returns round_no -> {start_tick, freeze_end_tick, end_tick, plant_tick, defuse_tick,
    plant_site}. A missing layer leaves the extra fields out; a site that cannot be resolved is
    None (never the raw bomb-target id).
    """
    arts = _artifacts(db, match)
    events = arts.get("events")
    out: dict[int, dict] = {}
    if reader is None or not events:
        return out
    try:
        ticks = reader.read(match["dem_sha256"], events["r2_prefix"], "rounds")
    except (ParquetError, ValueError, KeyError):
        return out
    for row in ticks.to_dict(orient="records"):
        round_no = int(row["round_no"])
        out[round_no] = {
            "start_tick": _int_or_none(row.get("start_tick")),
            "freeze_end_tick": _int_or_none(row.get("freeze_end_tick")),
            "end_tick": _int_or_none(row.get("end_tick")),
            "plant_tick": None,
            "defuse_tick": None,
        }
    try:                     # ticks are useful without the bomb table; site labels are not
        bomb_events = reader.read(match["dem_sha256"], events["r2_prefix"], "bomb")
    except (ParquetError, ValueError, KeyError):
        bomb_events = None
    if bomb_events is not None and len(bomb_events):
        for row in bomb_events.to_dict(orient="records"):
            round_no = int(row["round_no"])
            if round_no not in out:
                continue
            key = "plant_tick" if row.get("type") == "plant" else (
                "defuse_tick" if row.get("type") == "defuse" else None)
            if key and out[round_no][key] is None:
                out[round_no][key] = _int_or_none(row.get("tick"))
    return out


def _int_or_none(value) -> int | None:
    try:
        if value is None:
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else int(number)


def _hidden_ids(db: psycopg.Connection, match_id) -> set[str]:
    """Steam ids redacted in this match: their rows are dropped from Parquet responses (§9)."""
    rows = db.execute("select steam_id from match_players where match_id = %s and redacted",
                      (match_id,)).fetchall()
    return {str(r["steam_id"]) for r in rows}


def _pseudonyms(db: psycopg.Connection, players: list[dict]) -> dict[str, str]:
    """Redacted steam id -> the hash the worker wrote into the bundle (review R161).

    The API never holds `REDACTION_SALT` (review R74); the worker records the one-way mapping in
    `redacted_pseudonyms`, so a hidden player can still be labelled in the replay and the kill
    feed without being identified.
    """
    hidden = [str(p["steam_id"]) for p in players if p.get("redacted") and p.get("steam_id")]
    if not hidden:
        return {}
    try:
        rows = db.execute(
            "select steam_id, pseudonym from redacted_pseudonyms where steam_id = any(%s)",
            (hidden,)).fetchall()
    except psycopg.Error:          # an older database without migration 0003: no mapping
        logger.exception("redacted_pseudonyms is not available")
        return {}
    return {str(r["steam_id"]): str(r["pseudonym"]) for r in rows}


def _artifacts(db: psycopg.Connection, match: dict) -> dict[str, dict]:
    """Artifact row per layer, pinned to the version this match currently uses (review R66)."""
    rows = db.execute("select * from match_artifacts where match_id = %s",
                      (match["match_id"],)).fetchall()
    parse_version = str(match.get("pipeline_version") or "").split("-", 1)[0]
    chosen: dict[str, dict] = {}
    replay: list[dict] = []
    analysis: list[dict] = []
    for r in rows:
        row = dict(r)
        if r["layer"] == "derived" and r["version"] == match.get("pipeline_version"):
            chosen["derived"] = row
        elif r["layer"] in ("events", "snapshot") and r["version"] == parse_version:
            chosen[r["layer"]] = row
        elif r["layer"] == "replay":
            replay.append(row)
        elif r["layer"] == "analysis":
            analysis.append(row)
    if replay:
        chosen["replay"] = max(replay, key=lambda e: str(e.get("created_at")))
    # analysis is versioned with the derived pipeline version: only the layer built for this
    # match's version may be served (a rollback falls back to computing on request, R202)
    from iaserver.pipeline.analysis import ANALYSIS_VERSION

    wanted = f"{ANALYSIS_VERSION}-{match.get('pipeline_version')}"
    for row in analysis:
        if str(row.get("version")) == wanted:
            chosen["analysis"] = row
            break
    return chosen


def _match_payload(db: psycopg.Connection, match: dict, *,
                   include_steam_ids: bool = True) -> dict:
    """The scoreboard payload. `include_steam_ids=False` is for the public sample endpoint."""
    players = db.execute(
        """select steam_id, name, team, rounds_played, kills, deaths, assists, adr, kast_pct,
                  hs_pct, impact, metrics, redacted
             from match_players where match_id = %s order by kills desc nulls last, steam_id""",
        (match["match_id"],)).fetchall()
    # P1..P10, the same labels the coach, export and findings use (team a first, kills desc)
    from iaserver.coach.data import MatchData

    rows = [dict(p) for p in players]
    label_of = MatchData.label_map(rows)
    out_players = []
    for i, p in enumerate(rows):
        label = label_of.get(str(p.get("steam_id")))
        if p.pop("redacted"):
            p["steam_id"] = None
            p["name"] = f"Player {i + 1}"
        elif not include_steam_ids:
            p["steam_id"] = None
        p["label"] = label
        # §F: our own 0-100 aim score for this match (None when there is too little evidence)
        p["aim_score"] = aim_score_value((p.get("metrics") or {}).get("all") or {})
        # a match stored before the new scores existed: fill the ones its jsonb can answer
        from impactagent.metrics.ratings import backfill

        all_metrics = (p.get("metrics") or {}).setdefault("all", {})
        for metric_id, value in backfill(all_metrics, p.get("rounds_played")).items():
            all_metrics[metric_id] = [value, None, None]
        out_players.append(p)
    return {"match": _public_match(match), "players": out_players}


def _display_names(rows: list[dict]) -> dict[str, str]:
    """label -> the name the page shows (a redacted player is "Player N", kills order)."""
    from iaserver.coach.data import MatchData

    label_of = MatchData.label_map(rows)
    by_kills = sorted(range(len(rows)),
                      key=lambda i: (-(rows[i].get("kills") or 0),
                                     str(rows[i].get("steam_id") or "")))
    anon = {i: f"Player {rank + 1}" for rank, i in enumerate(by_kills)}
    out: dict[str, str] = {}
    for i, row in enumerate(rows):
        label = label_of.get(str(row.get("steam_id")))
        if label:
            out[label] = anon[i] if row.get("redacted") else str(row.get("name") or label)
    return out


def _analysis_tables(db: psycopg.Connection, match: dict, reader: ParquetReader | None,
                     only: tuple[str, ...] | None = None) -> dict:
    """The precomputed findings / team analysis / zone overlay, or {} when the bundle has none.

    `ก้อน 0 (cache)`: these used to be rebuilt on every request; an older bundle (or one whose
    analysis layer failed) simply falls back to the on-request path.
    """
    from iaserver.pipeline.analysis import read_analysis_tables

    layer = _artifacts(db, match).get("analysis")
    if not layer or reader is None:
        return {}
    try:
        return read_analysis_tables(
            lambda table: reader.read(match["dem_sha256"], layer["r2_prefix"], table), only=only)
    except (ParquetError, ValueError, KeyError):
        logger.exception("analysis layer unreadable for %s", match["match_id"])
        return {}


@router.get("/matches/{match_id}")
def get_match(match_id: str, db=Depends(get_db)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    return _match_payload(db, match)


@router.get("/sample")
def get_sample(request: Request, db=Depends(get_db)) -> dict:
    """The landing page's public sample match (next-phase §A): scoreboard, no steam ids.

    The id comes from `SAMPLE_MATCH_ID`; the match stays unlisted, so this is the only way the
    landing points at it. The replay/team/findings/coach endpoints are already readable by link.
    """
    sample_id = (request.app.state.settings.sample_match_id or "").strip()
    if not sample_id:
        raise HTTPException(status_code=404, detail="no sample match is configured")
    match = _match_or_404(db, parse_uuid(sample_id, "sample_match_id"))
    payload = _match_payload(db, match, include_steam_ids=False)
    payload["match"]["match_id"] = str(match["match_id"])
    return payload


def _rounds_payload(db: psycopg.Connection, match: dict, reader: ParquetReader | None) -> list[dict]:
    """Rounds with ticks, teams, sides and the A/B site (shared by `/rounds` and `/replay`)."""
    rounds = [dict(r) for r in db.execute(
        "select * from rounds where match_id = %s order by round_no",
        (match["match_id"],)).fetchall()]
    context = _round_context(db, match, reader)
    raw_sites: dict[int, str] = {}
    known_sites: dict[int, str] = {}
    for r in rounds:
        value = r.get("plant_site")
        if value is None:
            continue
        if str(value) in ("A", "B"):          # already resolved by a newer pipeline
            known_sites[int(r["round_no"])] = str(value)
        else:
            raw_sites[int(r["round_no"])] = str(value)
    labels: dict[int, str] = dict(known_sites)
    if raw_sites and reader is not None:
        arts = _artifacts(db, match)
        events = arts.get("events")
        replay = arts.get("replay")
        if events and replay:
            try:
                kills = reader.read(match["dem_sha256"], events["r2_prefix"], "kills")
                replay_data = reader.read_replay(match["dem_sha256"], replay["r2_prefix"])
                from iaserver.pipeline.sites import site_labels

                scale = float((replay_data.get("meta") or {}).get("scale_xyz") or 1.0)
                labels.update(site_labels(raw_sites, kills, replay_data.get("bomb"), scale))
            except (ParquetError, ValueError, KeyError):
                pass
    for r in rounds:
        round_no = int(r["round_no"])
        extra = context.get(round_no, {})
        r["start_tick"] = extra.get("start_tick")
        r["freeze_end_tick"] = extra.get("freeze_end_tick")
        r["end_tick"] = extra.get("end_tick")
        r["plant_tick"] = extra.get("plant_tick")
        r["defuse_tick"] = extra.get("defuse_tick")
        ct_team = r.get("ct_team")
        r["t_team"] = None if ct_team is None else ("b" if str(ct_team) == "a" else "a")
        r["side_a"] = None if ct_team is None else ("CT" if str(ct_team) == "a" else "T")
        r["ct_team_name"] = _team_name(ct_team)
        r["t_team_name"] = _team_name(r.get("t_team"))
        winner_side = r.get("winner_side")
        r["winner_team"] = (ct_team if winner_side == "CT" else r.get("t_team")) \
            if winner_side in ("CT", "T") else None
        r["winner_team_name"] = _team_name(r.get("winner_team"))
        # never expose the demo's raw bomb-target entity id
        if r.get("plant_site") is not None:
            r["plant_site"] = labels.get(round_no)
    return rounds


@router.get("/matches/{match_id}/rounds")
def get_rounds(match_id: str, db=Depends(get_db), reader: ParquetReader = Depends(get_reader)) -> dict:
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    return {"rounds": _rounds_payload(db, match, reader)}


# ---------------------------------------------------------------- 2D replay (§C)
EVENT_TABLES = ("kills", "smokes", "detonations", "grenades", "damages", "blinds")


def _event_tables(reader: ParquetReader | None, match: dict, arts: dict) -> dict:
    """Best-effort event tables for the replay: a missing one only removes its layer."""
    events = arts.get("events")
    out: dict = {}
    if reader is None or not events:
        return out
    for table in EVENT_TABLES:
        try:
            out[table] = reader.read(match["dem_sha256"], events["r2_prefix"], table)
        except (ParquetError, ValueError, KeyError):
            out[table] = None
    return out


@router.get("/matches/{match_id}/replay/{round_no}")
def get_replay_round(match_id: str, round_no: int, db=Depends(get_db),
                     reader: ParquetReader = Depends(get_reader)) -> dict:
    """One round of the 8 Hz replay for the 2D player (§C): positions, bomb, kills, utility.

    One request per round; no steam id (redacted players are just a dot without a name).
    """
    from iaserver.analysis.radar import map_plan
    from iaserver.analysis.replay_view import build_round, label_map
    from iaserver.analysis.team import build_zone_overlay

    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    if round_no < 1:
        raise HTTPException(status_code=422, detail="round_no starts at 1")
    arts = _artifacts(db, match)
    replay = arts.get("replay")
    if not replay or reader is None:
        raise HTTPException(status_code=404, detail="the replay is not stored for this match")
    try:
        data = reader.read_replay(match["dem_sha256"], replay["r2_prefix"])
    except (ParquetError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=502, detail=f"cannot read the replay: {exc}") from exc
    frame = (data.get("rounds") or {}).get(int(round_no))
    if frame is None:
        raise HTTPException(status_code=404, detail=f"round {round_no} is not in the replay")
    rounds = _rounds_payload(db, match, reader)
    round_meta = next((r for r in rounds if int(r["round_no"]) == int(round_no)), None)
    if round_meta is None:
        raise HTTPException(status_code=404, detail=f"round {round_no} is not in this match")

    rows = [dict(p) for p in db.execute(
        """select steam_id, name, team, kills, redacted from match_players
            where match_id = %s order by kills desc nulls last, steam_id""",
        (match["match_id"],)).fetchall()]
    label_of = label_map(rows, _pseudonyms(db, rows))
    players = []
    for i, p in enumerate(rows):
        redacted = bool(p.get("redacted"))
        players.append({"label": label_of.get(str(p.get("steam_id"))),
                        "name": f"Player {i + 1}" if redacted else p.get("name"),
                        "team": p.get("team"), "redacted": redacted})
    plan = map_plan(match.get("map"))
    events = _event_tables(reader, match, arts)
    body = build_round(round_meta={k: round_meta.get(k) for k in (
                          "round_no", "start_tick", "freeze_end_tick", "end_tick", "plant_tick",
                          "defuse_tick", "plant_site", "ct_team", "t_team", "winner_team",
                          "winner_side")},
                       replay_meta=data.get("meta") or {}, replay_round=frame,
                       players=players, label_of=label_of,
                       tickrate=float(match.get("tickrate") or 64), bomb=data.get("bomb"),
                       plan=plan,
                       kills=events.get("kills"), smokes=events.get("smokes"),
                       detonations=events.get("detonations"), grenades=events.get("grenades"),
                       damages=events.get("damages"), blinds=events.get("blinds"))
    # §C zone overlay: the same callout map / 5 s buckets as §D1, for both teams. Precomputed at
    # parse (analysis/zones); a bundle without it rebuilds the one round on this request.
    from iaserver.pipeline.analysis import zone_payload

    stored = zone_payload(_analysis_tables(db, match, reader, only=("zones",)),
                          int(round_no))
    if stored is not None:
        body["zones"] = stored
    else:
        try:
            body["zones"] = build_zone_overlay(
                replay=data, rounds=rounds, players=rows, label_of=label_of,
                round_no=int(round_no), kills=events.get("kills"), damages=events.get("damages"))
        except Exception:  # noqa: BLE001 - the replay itself must still load
            logger.exception("replay: zone overlay failed for %s round %s",
                             match["match_id"], round_no)
            body["zones"] = {"bucket_s": 5.0, "zones": [], "buckets": []}
    return body


@router.get("/matches/{match_id}/team")
def get_team(match_id: str, team: str | None = Query(default=None, pattern="^[ab]$"),
             db=Depends(get_db), reader: ParquetReader = Depends(get_reader),
             user: dict | None = Depends(optional_user)) -> dict:
    """Team analysis (next-phase §D1–D5): zone control, entries, commitment, patterns.

    Read from the precomputed `analysis/` layer (ก้อน 0); the fallback rebuilds it on request.
    `team` defaults to the signed-in player's team, else the uploader's team, else the loser.
    """
    from iaserver.pipeline.analysis import team_payload

    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    rows = [dict(p) for p in db.execute(
        """select steam_id, name, team, kills, redacted from match_players
            where match_id = %s order by kills desc nulls last, steam_id""",
        (match["match_id"],)).fetchall()]
    chosen = team or _team_for(db, match, rows, user)
    your_team = _player_team(db, match, user)
    names = _display_names(rows)
    stored = team_payload(_analysis_tables(db, match, reader, only=("teams",)), chosen)
    if stored:
        result = _fill_team_names(stored, names)
        result["you"] = bool(your_team and your_team == chosen)
        result["your_team"] = your_team
        return result

    from iaserver.analysis.team import build_team_analysis
    from iaserver.analysis.replay_view import label_map

    arts = _artifacts(db, match)
    replay = arts.get("replay")
    if not replay or reader is None:
        raise HTTPException(status_code=404, detail="the replay is not stored for this match")
    try:
        data = reader.read_replay(match["dem_sha256"], replay["r2_prefix"])
    except (ParquetError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=502, detail=f"cannot read the replay: {exc}") from exc
    label_of = label_map(rows, _pseudonyms(db, rows))
    rounds = _rounds_payload(db, match, reader)
    events = _event_tables(reader, match, arts)
    result = build_team_analysis(replay=data, rounds=rounds, players=rows, label_of=label_of,
                                 team=chosen, round_ticks=None, kills=events.get("kills"),
                                 damages=events.get("damages"),
                                 detonations=events.get("detonations"))
    result["you"] = bool(your_team and your_team == chosen)
    result["your_team"] = your_team
    return result


def _fill_team_names(block: dict, names: dict[str, str]) -> dict:
    """Put the display names back into the stored team analysis (patterns carry labels only)."""
    result = dict(block)
    patterns = result.get("patterns")
    if isinstance(patterns, dict):
        result["patterns"] = {
            key: {**value, "ct_holds": [
                {**hold, "name": names.get(str(hold.get("label")))} for hold in value.get("ct_holds", [])
            ]} if isinstance(value, dict) else value
            for key, value in patterns.items()
        }
    return result


def _player_team(db: psycopg.Connection, match: dict, user: dict | None) -> str | None:
    if not user or not user.get("steam_id"):
        return None
    row = db.execute("select team from match_players where match_id = %s and steam_id = %s",
                     (match["match_id"], user["steam_id"])).fetchone()
    return None if row is None else str(row["team"])


def _team_for(db: psycopg.Connection, match: dict, rows: list[dict], user: dict | None) -> str:
    """The signed-in player's team, else the uploader's team, else the side that lost."""
    mine = _player_team(db, match, user)
    if mine:
        return mine
    row = db.execute(
        """select mp.team from user_matches um
             join profiles p on p.user_id = um.user_id
             join match_players mp on mp.match_id = um.match_id and mp.steam_id = p.steam_id
            where um.match_id = %s and um.relation = 'uploader'
            limit 1""", (match["match_id"],)).fetchone()
    if row is not None:
        return str(row["team"])
    winner = str(match.get("winner") or "")
    if winner in ("a", "b"):
        return "b" if winner == "a" else "a"
    return str(rows[0]["team"]) if rows else "a"


@router.get("/matches/{match_id}/findings")
def get_findings(match_id: str, db=Depends(get_db),
                 reader: ParquetReader = Depends(get_reader),
                 user: dict | None = Depends(optional_user)) -> dict:
    """Three deterministic findings per player + MVP + the player the coach treats as "you".

    Read from the precomputed `analysis/` layer (ก้อน 0); a bundle without it falls back to
    computing `all_findings` on this request. The stored payload carries labels only, so the names
    are resolved here from `match_players` — the same place redaction already happens.
    """
    from iaserver.coach.data import MatchData
    from iaserver.pipeline.analysis import findings_payload

    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    rows = [dict(p) for p in db.execute(
        """select steam_id, name, team, kills, redacted from match_players
            where match_id = %s order by kills desc nulls last, steam_id""",
        (match["match_id"],)).fetchall()]
    label_of = MatchData.label_map(rows)
    you = label_of.get(str(user.get("steam_id"))) if user and user.get("steam_id") else None
    stored = findings_payload(_analysis_tables(db, match, reader, only=("findings",)))
    if stored is not None:
        names = _display_names(rows)
        by_label = {label_of.get(str(r.get("steam_id"))): r for r in rows}
        players = {}
        for label, entry in stored["players"].items():
            row = by_label.get(label) or {}
            players[label] = {
                **entry,
                "name": names.get(label, label),
                "team": row.get("team", entry.get("team")),
                "redacted": bool(row.get("redacted")),
            }
        return {"players": players, "mvp": stored.get("mvp"), "you": you}

    try:
        data = MatchData.load(db, reader, match, you_steam_id=user.get("steam_id") if user else None)
    except Exception:  # noqa: BLE001 - the page must still work without the replay
        logger.exception("findings: MatchData.load failed for %s", match["match_id"])
        raise HTTPException(status_code=502,
                            detail="the findings are not available for this match") from None
    from iaserver.analysis.findings import all_findings

    return all_findings(data)


@router.get("/matches/{match_id}/head-to-head")
def get_head_to_head(match_id: str, db=Depends(get_db),
                     reader: ParquetReader = Depends(get_reader)) -> dict:
    """Every attacker → victim pair of the match (ก้อน 3, sitemap "Head to Head").

    Read from the precomputed `analysis/h2h` table (labels only); a bundle without it rebuilds the
    pairs from the kill / damage tables. The page pairs a player with the five enemies.
    """
    from iaserver.pipeline.analysis import head_to_head, head_to_head_pairs

    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    rows = [dict(p) for p in db.execute(
        """select steam_id, name, team, kills, redacted from match_players
            where match_id = %s order by kills desc nulls last, steam_id""",
        (match["match_id"],)).fetchall()]
    label_of = label_map(rows, _pseudonyms(db, rows))
    names = _display_names(rows)
    pairs = head_to_head_pairs(_analysis_tables(db, match, reader, only=("h2h",)))
    if pairs is None:
        events = _event_tables(reader, match, _artifacts(db, match))
        frame = head_to_head({"kills": events.get("kills"), "damages": events.get("damages")},
                             label_of)
        pairs = head_to_head_pairs({"h2h": frame})
    players = []
    for row in rows:
        label = label_of.get(str(row.get("steam_id")))
        if not label:
            continue
        players.append({"label": label, "name": names.get(label, label), "team": row.get("team"),
                        "redacted": bool(row.get("redacted"))})
    return {"players": players, "pairs": pairs or []}


@router.get("/matches/{match_id}/activity")
def get_activity(match_id: str, db=Depends(get_db)) -> dict:
    """Player × round table (kills / deaths / damage / survived) for the Activity sub-tab.

    Read from Postgres `player_rounds`; labels instead of steam ids, so a redacted player stays a
    label. Totals are computed here once so the table and its summary row cannot disagree.
    """
    from iaserver.coach.data import MatchData

    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    rows = [dict(p) for p in db.execute(
        """select steam_id, name, team, kills, redacted from match_players
            where match_id = %s order by kills desc nulls last, steam_id""",
        (match["match_id"],)).fetchall()]
    label_of = MatchData.label_map(rows)
    names = _display_names(rows)
    rounds = [dict(r) for r in db.execute(
        "select round_no, ct_team from rounds where match_id = %s order by round_no",
        (match["match_id"],)).fetchall()]
    per_round = [dict(r) for r in db.execute(
        """select round_no, steam_id, kills, deaths, damage, survived from player_rounds
            where match_id = %s order by round_no""", (match["match_id"],)).fetchall()]
    by_player: dict[str, dict] = {}
    for row in rows:
        label = label_of.get(str(row.get("steam_id")))
        if not label:
            continue
        by_player[label] = {"label": label, "name": names.get(label, label),
                            "team": row.get("team"), "rounds": [], "kills": 0, "deaths": 0,
                            "damage": 0.0}
    for row in per_round:
        label = label_of.get(str(row.get("steam_id")))
        entry = by_player.get(label)
        if entry is None:
            continue
        kills = int(row.get("kills") or 0)
        deaths = int(row.get("deaths") or 0)
        damage = float(row.get("damage") or 0)
        entry["rounds"].append({"round_no": int(row["round_no"]), "kills": kills,
                                "deaths": deaths, "damage": round(damage, 1),
                                "survived": bool(row.get("survived"))})
        entry["kills"] += kills
        entry["deaths"] += deaths
        entry["damage"] = round(entry["damage"] + damage, 1)
    for entry in by_player.values():
        entry["rounds"].sort(key=lambda r: r["round_no"])
        entry["damage"] = round(entry["damage"], 0)
    return {"rounds": [{"round_no": int(r["round_no"]), "ct_team": r.get("ct_team")}
                       for r in rounds],
            "players": list(by_player.values())}


@router.get("/matches/{match_id}/zones")
def get_zones(match_id: str, db=Depends(get_db),
              reader: ParquetReader = Depends(get_reader),
              side: str = Query(default="all", pattern="^(all|T|CT)$"),
              phase: str = Query(default="all", pattern="^(all|pre|post)$"),
              economy: str = Query(default="all",
                                   pattern="^(all|pistol|eco|semi-eco|force|full)$"),
              scope: str = Query(default="team", pattern="^(me|team)$"),
              label: str | None = Query(default=None)) -> dict:
    """Map Zones with the sitemap's four filters (side / phase / economy / me-team)."""
    from iaserver.analysis.zones import build_zone_stats, focus_ids, zone_tone

    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    rows = [dict(p) for p in db.execute(
        """select steam_id, name, team, kills, redacted from match_players
            where match_id = %s order by kills desc nulls last, steam_id""",
        (match["match_id"],)).fetchall()]
    label_of = label_map(rows, _pseudonyms(db, rows))
    events = _event_tables(reader, match, _artifacts(db, match))
    rounds = _rounds_payload(db, match, reader)
    focus = focus_ids(rows, label_of, scope, label)
    if focus is None:
        raise HTTPException(status_code=404, detail=f"unknown player label {label!r}")
    body = build_zone_stats(kills=events.get("kills"), damages=events.get("damages"),
                            rounds=rounds, focus=focus, side=side, phase=phase,
                            economy=economy)
    for zone in body["zones"]:
        zone["tone"] = zone_tone(zone["kd"])
    body["scope"] = scope
    body["label"] = str(label or "").strip().upper() or None
    return body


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
    ct_teams = {int(r["round_no"]): r["ct_team"] for r in db.execute(
        "select round_no, ct_team from rounds where match_id = %s",
        (match["match_id"],)).fetchall()}
    by_round: dict[int, list[dict]] = {}
    rounds: dict[int, dict] = {}
    for row, wp in zip(df.to_dict(orient="records"), prob):
        round_no = int(row["round_no"])
        value = round(float(wp), 4)
        by_round.setdefault(round_no, []).append(
            {"round_no": round_no, "tick": int(row["tick"]), "wp": value})
        ct_team = ct_teams.get(round_no)
        t_team = None if ct_team is None else ("b" if str(ct_team) == "a" else "a")
        winner_side = "T" if int(row.get("t_won") or 0) == 1 else "CT"
        entry = rounds.setdefault(round_no, {
            "round_no": round_no,
            "winner_side": winner_side,
            "t_team": t_team,
            "winner_team": t_team if winner_side == "T" else ct_team,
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
                     reader: ParquetReader = Depends(get_reader),
                     by_round: bool = Query(default=False)) -> dict:
    """One player's Impact: the total, the parts by category, optionally the per-round bars.

    `delta` in rating_events is a fraction of the round's win probability; the API returns it as
    is (the web shows `×100` pp), matching `/wp` and the coach.
    """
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
    out = {"steam_id": steam_id, "parts": per_part,
           "total": float(df["delta"].sum()) if len(df) else 0.0}
    if by_round and len(df):
        rounds = []
        for round_no, group in df.groupby("round_no"):
            parts: dict[str, float] = {}
            for row in group.itertuples(index=False):
                parts[str(row.category)] = parts.get(str(row.category), 0.0) + float(row.delta)
            rounds.append({"round_no": int(round_no), "total": float(group["delta"].sum()),
                           "parts": [{"category": key, "sum": value}
                                     for key, value in sorted(parts.items())]})
        out["rounds"] = sorted(rounds, key=lambda item: item["round_no"])
    return out


@router.delete("/matches/{match_id}")
def unlink_match(match_id: str, user: dict = Depends(current_user),
                 db=Depends(get_db)) -> dict:
    """§7: remove the match from my account (the match itself stays for the other players)."""
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    db.execute("delete from user_matches where user_id = %s and match_id = %s",
               (user["user_id"], match["match_id"]))
    return {"ok": True}
