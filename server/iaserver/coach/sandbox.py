"""NL2SQL sandbox: DuckDB in-memory with only this match's redacted data (coach.md §5.3).

The real guard is DuckDB's own config — external access off (no read_csv / read_parquet /
attach / copy / httpfs / extension install) and the configuration locked so a query cannot
turn it back on. The keyword check below is only a first, cheap filter.
"""

from __future__ import annotations

import re
import threading
from typing import Any

import duckdb
import pandas as pd

from iaserver.coach.data import MatchData

MAX_ROWS = 200
TIMEOUT_SECONDS = 2.0
MAX_QUERY_CHARS = 4000
_FORBIDDEN = re.compile(
    r"\b(attach|detach|copy|install|load|pragma|set|reset|export|import|create|insert|update|"
    r"delete|drop|alter|call|checkpoint|vacuum|use|begin|commit|rollback|prepare|execute)\b",
    re.IGNORECASE)
_STRINGS = re.compile(r"'(?:[^']|'')*'")
_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)

SCHEMA = {
    "players": "label, name, team, rounds_played, kills, deaths, assists, adr, kast_pct, hs_pct, impact",
    "metrics": "label, metric_id, value, num, den",
    "rounds": "round_no, winner_side, win_reason, ct_team, plant_site, ct_equip_value, "
              "t_equip_value, ct_buy_type, t_buy_type",
    "player_rounds": "label, round_no, side, kills, deaths, assists, damage, survived, "
                     "was_traded, kast, equip_value, rating",
    "kills": "round_no, time_s, attacker, victim, assister, weapon, attacker_side, victim_side, "
             "attacker_place, victim_place, headshot, wallbang, through_smoke, noscope, "
             "attacker_blind, flash_assist, is_team_kill, is_suicide",
}
# Units the model must not guess (review R138): the sandbox uses the same percent scale as the
# `scoreboard` tool, so `sql` and `scoreboard` never disagree about the same column.
UNITS = ("kast_pct and hs_pct are percent (0-100); adr is damage per round; "
         "impact is win-probability points per round")
PLAYER_COLUMNS = tuple(SCHEMA["players"].split(", "))
_PERCENT_COLUMNS = ("kast_pct", "hs_pct")


class SqlRejected(ValueError):
    pass


def check_query(query: str) -> str:
    q = _COMMENTS.sub(" ", str(query or "")).strip().rstrip(";").strip()
    if not q:
        raise SqlRejected("empty query")
    if len(q) > MAX_QUERY_CHARS:
        raise SqlRejected("query too long")
    bare = _STRINGS.sub("''", q)
    if ";" in bare:
        raise SqlRejected("only one statement is allowed")
    if not re.match(r"^\s*(select|with)\b", bare, re.IGNORECASE):
        raise SqlRejected("only SELECT / WITH queries are allowed")
    bad = _FORBIDDEN.search(bare)
    if bad:
        raise SqlRejected(f"keyword not allowed: {bad.group(1).lower()}")
    return q


def _player_row(player: dict) -> dict:
    """One `players` row in the same units as the `scoreboard` tool (percent, not fraction)."""
    row = {k: player.get(k) for k in PLAYER_COLUMNS}
    for col in _PERCENT_COLUMNS:
        value = player.get(col)
        row[col] = (round(float(value) * 100, 1)
                    if isinstance(value, (int, float)) and not isinstance(value, bool) else None)
    return row


def frames(data: MatchData) -> dict[str, pd.DataFrame]:
    players = pd.DataFrame([_player_row(p) for p in data.players], columns=list(PLAYER_COLUMNS))
    metrics = pd.DataFrame(
        [{"label": p["label"], "metric_id": mid,
          "value": _f(v[0] if v else None), "num": _f(v[1] if len(v) > 1 else None),
          "den": _f(v[2] if len(v) > 2 else None)}
         for p in data.players for mid, v in p["metrics"].items()],
        columns=SCHEMA["metrics"].split(", "))
    out = {
        "players": players,
        "metrics": metrics,
        "rounds": pd.DataFrame(data.rounds, columns=SCHEMA["rounds"].split(", ")),
        "player_rounds": pd.DataFrame(data.player_rounds,
                                      columns=SCHEMA["player_rounds"].split(", ")),
        "kills": pd.DataFrame(data.kills or [], columns=SCHEMA["kills"].split(", ")),
    }
    return out


def _f(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _connect() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(":memory:", config={
        "enable_external_access": False,
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "threads": 1,
        "memory_limit": "256MB",
        "lock_configuration": True,
    })


def run_sql(data: MatchData, query: str, *, max_rows: int = MAX_ROWS,
            timeout: float = TIMEOUT_SECONDS) -> dict[str, Any]:
    q = check_query(query)
    conn = _connect()
    timer = threading.Timer(timeout, conn.interrupt)
    try:
        for name, df in frames(data).items():
            conn.register(f"_{name}", df)
            # materialize into a native table: the pandas frame is not reachable afterwards
            conn.execute(f"create table {name} as select * from _{name}")
            conn.unregister(f"_{name}")
        timer.start()
        try:
            cur = conn.execute(q)
            cols = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(max_rows + 1)
        except duckdb.InterruptException as exc:
            raise SqlRejected(f"query timed out after {timeout:g}s") from exc
        except duckdb.Error as exc:
            raise SqlRejected(f"{type(exc).__name__}: {str(exc).splitlines()[0][:200]}") from exc
    finally:
        timer.cancel()
        conn.close()
    truncated = len(rows) > max_rows
    return {"columns": cols, "rows": [list(map(_plain, r)) for r in rows[:max_rows]],
            "truncated": truncated, "units": UNITS}


def _plain(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, (int, str, bool)) or v is None:
        return v
    return str(v)
