"""Read-only coach tools over `MatchData` (coach.md §5). No DB, R2, files or env here."""

from __future__ import annotations

import json
from collections.abc import Callable
from statistics import mean
from typing import Any

from iaserver.coach import deaths, sandbox
from iaserver.coach.data import MatchData
from iaserver.coach.llm import ToolSpec

MAX_RESULT_CHARS = 12_000
MAX_KILLS = 300
SCOREBOARD_METRICS = ("rws", "kd", "hltv_rating", "opening_success_pct", "trade_kills_succeed",
                      "clutches_won")

_PLAYER = {"type": "string", "description": "Player label from the scoreboard, e.g. P3"}


def _metric_meta(data: MatchData, mid: str) -> dict:
    m = data.registry.get(mid, {})
    return {k: m.get(k) for k in ("label", "category", "unit", "direction", "status") if m.get(k)}


def match_overview(data: MatchData) -> dict:
    teams: dict[str, list[str]] = {}
    for p in data.players:
        teams.setdefault(str(p["team"]), []).append(p["label"])
    return {"match": data.match, "teams": teams, "you": data.you,
            "players": [{"label": p["label"], "name": p["name"], "team": p["team"]}
                        for p in data.players],
            "kill_feed_available": data.kills is not None}


def scoreboard(data: MatchData) -> dict:
    rows = []
    for p in data.players:
        row = {"label": p["label"], "name": p["name"], "team": p["team"],
               "kills": p["kills"], "deaths": p["deaths"], "assists": p["assists"],
               "adr": p["adr"], "kast_pct": _pct(p["kast_pct"]), "hs_pct": _pct(p["hs_pct"]),
               "impact": p["impact"]}
        for mid in SCOREBOARD_METRICS:
            row[mid] = data.metric_value(p, mid)
        rows.append(row)
    return {"players": rows, "note": "kast_pct / hs_pct are percent; impact = win-probability "
            "points added per round"}


def _pct(v: Any) -> Any:
    return round(v * 100, 1) if isinstance(v, (int, float)) else v


def _avg(values: list) -> float | None:
    vals = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return round(mean(vals), 4) if vals else None


def player_metrics(data: MatchData, player: str, category: str | None = None) -> dict:
    p = data.player(player)
    if p is None:
        return {"error": f"unknown player {player!r}", "players": data.labels()}
    team = [q for q in data.players if q["team"] == p["team"]]
    out = []
    for mid, vals in p["metrics"].items():
        meta = _metric_meta(data, mid)
        if category and meta.get("category") != category:
            continue
        out.append({"id": mid, **meta, "value": vals[0] if vals else None,
                    "team_avg": _avg([data.metric_value(q, mid) for q in team]),
                    "lobby_avg": _avg([data.metric_value(q, mid) for q in data.players])})
    categories = sorted({_metric_meta(data, m).get("category") or "other" for m in p["metrics"]})
    return {"player": {"label": p["label"], "name": p["name"], "team": p["team"]},
            "category": category, "categories": categories, "metrics": out}


def compare_players(data: MatchData, players: list[str], metrics: list[str]) -> dict:
    # the model sometimes sends one label as a bare string instead of a one-item list
    if isinstance(players, str):
        players = [players]
    if isinstance(metrics, str):
        metrics = [metrics]
    for name, value in (("players", players), ("metrics", metrics)):
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            return {"error": f"{name} must be a list of strings"}
    chosen = [data.player(x) for x in players[:10]]
    unknown = [x for x, p in zip(players, chosen) if p is None]
    rows = []
    for mid in metrics[:30]:
        row = {"id": mid, **_metric_meta(data, mid)}
        for p in chosen:
            if p is not None:
                row[p["label"]] = data.metric_value(p, mid)
        rows.append(row)
    return {"metrics": rows, "unknown_players": unknown}


def rounds(data: MatchData) -> dict:
    return {"rounds": data.rounds}


def player_rounds(data: MatchData, player: str) -> dict:
    p = data.player(player)
    if p is None:
        return {"error": f"unknown player {player!r}", "players": data.labels()}
    return {"player": p["label"], "rounds": [r for r in data.player_rounds
                                             if r["label"] == p["label"]]}


def kills(data: MatchData, round_no: int | None = None, player: str | None = None) -> dict:
    if data.kills is None:
        return {"error": "the kill feed is not stored for this match"}
    rows = data.kills
    if round_no is not None:
        rows = [k for k in rows if k["round_no"] == int(round_no)]
    if player:
        lab = str(player).strip().upper()
        rows = [k for k in rows if lab in (k["attacker"], k["victim"], k["assister"])]
    return {"kills": rows[:MAX_KILLS], "truncated": len(rows) > MAX_KILLS,
            "note": "time_s = seconds since the round's freeze time ended"}


def metric_info(data: MatchData, metric_id: str) -> dict:
    m = data.registry.get(metric_id)
    if m is None:
        return {"error": f"unknown metric {metric_id!r}", "metrics": sorted(data.registry)}
    return {k: m.get(k) for k in ("id", "label", "category", "unit", "format", "direction",
                                  "status", "coach_hint") if m.get(k) is not None}


def death_context(data: MatchData, player: str, trade_window_s: float = 5.0) -> dict:
    """Where and how a player died, from the 8 Hz replay (coach.md §5) — summary only."""
    if data.deaths is None:
        return {"error": "the per-death detail (replay) is not stored for this match"}
    p = data.player(player)
    if p is None:
        return {"error": f"unknown player {player!r}", "players": data.labels()}
    if p.get("redacted"):       # their ids were rewritten; do not report a wrong count of 0
        return {"error": "the per-death detail is not available for a hidden player"}
    try:
        window = max(0.5, min(float(trade_window_s), 15.0))
    except (TypeError, ValueError):
        window = deaths.TRADE_WINDOW_S
    summary = deaths.summarise(data.deaths, player=p["label"], window_s=window)
    summary["player"] = {"label": p["label"], "name": p["name"], "team": p["team"]}
    return summary


def sql(data: MatchData, query: str) -> dict:
    try:
        return sandbox.run_sql(data, query)
    except sandbox.SqlRejected as exc:
        return {"error": str(exc), "schema": sandbox.SCHEMA, "units": sandbox.UNITS}


TOOLS: dict[str, tuple[Callable[..., dict], ToolSpec]] = {
    "match_overview": (match_overview, ToolSpec(
        "match_overview", "Map, score, teams, player labels and which label is the user.",
        {"type": "object", "properties": {}})),
    "scoreboard": (scoreboard, ToolSpec(
        "scoreboard", "Scoreboard: K/D/A, ADR, KAST %, HS %, Impact, RWS for every player.",
        {"type": "object", "properties": {}})),
    "player_metrics": (player_metrics, ToolSpec(
        "player_metrics", "All metrics of one player with team and lobby averages. Optional "
        "category filter (general, utility, trades, opening, clutch, aim, ...).",
        {"type": "object", "properties": {"player": _PLAYER, "category": {"type": "string"}},
         "required": ["player"]})),
    "compare_players": (compare_players, ToolSpec(
        "compare_players", "Table of the given metric ids for the given players.",
        {"type": "object", "properties": {
            "players": {"type": "array", "items": {"type": "string"}},
            "metrics": {"type": "array", "items": {"type": "string"}}},
         "required": ["players", "metrics"]})),
    "rounds": (rounds, ToolSpec(
        "rounds", "Every round: winner side, win reason, buy type and equipment value per side.",
        {"type": "object", "properties": {}})),
    "player_rounds": (player_rounds, ToolSpec(
        "player_rounds", "One player's rounds: side, K/D/A, damage, survived, traded, KAST, rating.",
        {"type": "object", "properties": {"player": _PLAYER}, "required": ["player"]})),
    "kills": (kills, ToolSpec(
        "kills", "Kill feed (players as labels), optionally one round and/or one player.",
        {"type": "object", "properties": {"round_no": {"type": "integer"}, "player": _PLAYER}})),
    "metric_info": (metric_info, ToolSpec(
        "metric_info", "Definition of a metric id: label, unit, direction, status, explanation.",
        {"type": "object", "properties": {"metric_id": {"type": "string"}},
         "required": ["metric_id"]})),
    "death_context": (death_context, ToolSpec(
        "death_context",
        "Where and how this player died, from the 8 Hz replay: per death the round, time in the "
        "round, zone (callout or coordinates), nearest living teammate and the distance to them, "
        "how many teammates were alive, whether the killer was traded, and the win-probability "
        "change. Summary only (counts, zones, worst deaths), never raw replay frames. Optional "
        "trade window in seconds (default 5).",
        {"type": "object", "properties": {"player": _PLAYER,
                                          "trade_window_s": {"type": "number"}},
         "required": ["player"]})),
    "sql": (sql, ToolSpec(
        "sql", "Read-only DuckDB SQL over this match only. Tables: "
        + "; ".join(f"{t}({c})" for t, c in sandbox.SCHEMA.items())
        + f". Units: {sandbox.UNITS}. One SELECT, max {sandbox.MAX_ROWS} rows.",
        {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})),
}


def specs() -> list[ToolSpec]:
    return [spec for _, spec in TOOLS.values()]


def run_tool(data: MatchData, name: str, args: dict[str, Any]) -> str:
    """-> JSON text (never raises: errors are returned to the model as data)."""
    entry = TOOLS.get(name)
    if entry is None:
        result: dict = {"error": f"unknown tool {name!r}", "tools": sorted(TOOLS)}
    else:
        fn, spec = entry
        allowed = set(spec.parameters.get("properties", {}))
        kwargs = {k: v for k, v in (args or {}).items() if k in allowed}
        try:
            result = fn(data, **kwargs)
        except (TypeError, ValueError) as exc:
            result = {"error": f"bad arguments: {exc}"}
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = json.dumps({"truncated": True, "partial": text[:MAX_RESULT_CHARS]},
                          ensure_ascii=False)
    return text
