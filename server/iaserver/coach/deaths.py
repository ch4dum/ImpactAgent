"""Per-death facts from the 8 Hz replay (coach.md §5, tool `death_context`).

One compact record per death of a player the coach may talk about: round, time in the round,
position / zone (callout from the kill, else the coordinates), the nearest living teammate, how
many teammates were alive, whether the killer was killed by a teammate within a window, and the
win-probability change of the death. Only the summary rows are kept in `MatchData` — the replay
frames themselves never reach a tool or the model.

Every value comes from the bundle (replay + kills + rating_events). A value that cannot be
computed is `None`, never a guess.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

import pandas as pd

# default window for "was this death traded?" (seconds after the death)
TRADE_WINDOW_S = 5.0


def _f(value, digits: int = 4):
    try:
        if value is None or (isinstance(value, float) and (math.isnan(value) or math.isinf(value))):
            return None
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _labels(players: list[dict]) -> dict[str, str]:
    """steam_id -> label, the same order `MatchData` uses (team a then b, kills desc)."""
    order = sorted(range(len(players)),
                   key=lambda i: (str(players[i].get("team") or "z"),
                                  -(players[i].get("kills") or 0)))
    return {str(players[i].get("steam_id")): f"P{n + 1}" for n, i in enumerate(order)}


def _round_starts(round_ticks: pd.DataFrame | None) -> dict[int, float]:
    if round_ticks is None or "freeze_end_tick" not in round_ticks.columns:
        return {}
    return {int(r["round_no"]): float(r["freeze_end_tick"])
            for r in round_ticks.to_dict(orient="records")}


def _death_delta(rating_events: pd.DataFrame | None, steam_id: str, tick: int) -> float | None:
    if rating_events is None or rating_events.empty:
        return None
    rows = rating_events
    for col, value in (("part", "death"), ("steam_id", steam_id), ("tick", tick)):
        if col not in rows.columns:
            return None
        rows = rows[rows[col].astype(str) == str(value)]
    if len(rows) == 0 or "delta" not in rows.columns:
        return None
    return _f(rows["delta"].astype(float).sum(), 4)


def _frame_at(frame: pd.DataFrame, tick: int) -> pd.DataFrame:
    """The sampled frame closest in time to `tick` (replay is 8 Hz, kills are on any tick)."""
    if frame.empty:
        return frame
    ticks = frame["tick"].to_numpy()
    nearest = int(ticks[abs(ticks - tick).argmin()]) if len(ticks) else tick
    return frame[frame["tick"] == nearest]


def build_deaths(replay: dict | None, kills: pd.DataFrame | None,
                 rating_events: pd.DataFrame | None, players: list[dict],
                 round_ticks: pd.DataFrame | None, tickrate: float | None) -> list[dict] | None:
    """-> one record per kill-fed death of a labelled player, or None without replay/kills."""
    if not replay or kills is None or kills.empty:
        return None
    meta = replay.get("meta") or {}
    frames = replay.get("rounds") or {}
    if not frames or "players" not in meta:
        return None
    index_of = {str(p["steam_id"]): int(p["index"]) for p in meta["players"]}
    steam_of = {int(p["index"]): str(p["steam_id"]) for p in meta["players"]}
    label_of = _labels(players)
    team_of = {str(p.get("steam_id")): p.get("team") for p in players}
    starts = _round_starts(round_ticks)
    scale = float(meta.get("scale_xyz") or 1.0)
    rate = float(meta.get("tickrate") or tickrate or 64) or 64.0

    df = kills
    if "post_match" in df.columns:
        df = df[~df["post_match"].astype(bool)]
    out: list[dict] = []
    for row in df.to_dict(orient="records"):
        victim = row.get("victim_id")
        if victim is None or (isinstance(victim, float) and math.isnan(victim)):
            continue
        victim = str(victim)
        label = label_of.get(victim)
        if label is None:            # a player the coach may not see, or not in this match
            continue
        rn = int(row["round_no"])
        frame = frames.get(rn)
        tick = int(row["tick"])
        start = starts.get(rn, 0.0)
        rec: dict = {
            "round_no": rn,
            "time_s": _f((tick - start) / rate, 1),
            "label": label,
            "side": None if pd.isna(row.get("victim_side")) else str(row["victim_side"]),
            "team": team_of.get(victim),
            "place": None if pd.isna(row.get("victim_place")) else str(row["victim_place"]),
            "coords": None,
            "nearest_teammate": None,
            "nearest_distance": None,
            "teammates_alive": None,
            "killer": None,
            "killer_death_in": None,
            "killer_killed_by": None,
            "killer_traded_by_teammate": None,
            "delta_wp": _death_delta(rating_events, victim, tick),
        }
        # --- position + the team around the victim, from the sampled frame closest to the death
        if frame is not None and not frame.empty and victim in index_of:
            sample = _frame_at(frame, tick)
            mine = sample[sample["player"] == index_of[victim]]
            if len(mine):
                x = round(float(mine.iloc[0]["x"]) * scale, 1)
                y = round(float(mine.iloc[0]["y"]) * scale, 1)
                z = round(float(mine.iloc[0]["z"]) * scale, 1)
                rec["coords"] = f"x={x:g} y={y:g} z={z:g}"
                team = rec["team"]
                teammates = []
                for _, other in sample.iterrows():
                    sid = steam_of.get(int(other["player"]))
                    if sid is None or sid == victim or int(other["alive"]) != 1:
                        continue
                    if team_of.get(sid) != team:
                        continue
                    ox = float(other["x"]) * scale
                    oy = float(other["y"]) * scale
                    teammates.append((round(math.hypot(ox - x, oy - y), 1), label_of.get(sid)))
                rec["teammates_alive"] = len(teammates)
                if teammates:
                    distance, mate = min(teammates, key=lambda t: t[0])
                    rec["nearest_teammate"] = mate
                    rec["nearest_distance"] = _f(distance, 1)
        # --- who killed the victim, and did a teammate trade it inside a window?
        killer = row.get("attacker_id")
        if killer is not None and not (isinstance(killer, float) and math.isnan(killer)):
            killer = str(killer)
            rec["killer"] = label_of.get(killer)
            later = df[(df["round_no"] == rn) & (df["victim_id"].astype(str) == killer)
                       & (df["tick"].astype(int) > tick)]
            if len(later):
                first = later.sort_values("tick").iloc[0]
                traveller = first.get("attacker_id")
                traveller_label = (None if traveller is None
                                   or (isinstance(traveller, float) and math.isnan(traveller))
                                   else label_of.get(str(traveller)))
                rec["killer_death_in"] = _f((int(first["tick"]) - tick) / rate, 1)
                rec["killer_killed_by"] = traveller_label
                rec["killer_traded_by_teammate"] = (
                    traveller_label is not None and team_of.get(str(traveller)) == rec["team"])
        out.append(rec)
    out.sort(key=lambda d: (d["round_no"], d["time_s"] if d["time_s"] is not None else 0.0))
    return out


def traded(death: dict, window_s: float = TRADE_WINDOW_S) -> bool:
    """A teammate of the victim killed the killer within `window_s` seconds of the death."""
    within = death.get("killer_death_in")
    return bool(death.get("killer_traded_by_teammate") and within is not None
                and within <= float(window_s))


def summarise(deaths: Iterable[dict], *, player: str, window_s: float = TRADE_WINDOW_S,
              max_events: int = 8) -> dict:
    """The compact answer of the `death_context` tool: counts, zones, worst deaths."""
    rows = [d for d in deaths if d.get("label") == player]
    total = len(rows)
    untraded = [d for d in rows if not traded(d, window_s)]
    zones: dict[str, int] = {}
    for death in untraded:
        zone = death.get("place") or death.get("coords") or "unknown"
        zones[zone] = zones.get(zone, 0) + 1
    worst = sorted((d for d in rows if d.get("delta_wp") is not None),
                   key=lambda d: d["delta_wp"])[:max_events]
    side = {}
    for name in ("CT", "T"):
        side_rows = [d for d in rows if d.get("side") == name]
        side[name] = {"deaths": len(side_rows),
                      "untraded": len([d for d in side_rows if not traded(d, window_s)])}
    return {
        "player": player,
        "trade_window_s": window_s,
        "deaths": total,
        "untraded": len(untraded),
        "untraded_pct": _f(100.0 * len(untraded) / total, 1) if total else None,
        "sides": side,
        "untraded_zones": [{"zone": z, "untraded": n}
                           for z, n in sorted(zones.items(), key=lambda kv: -kv[1])[:5]],
        "worst_deaths": [{
            "round_no": d["round_no"], "time_s": d["time_s"], "zone": d.get("place")
            or d.get("coords"), "side": d.get("side"), "nearest_teammate": d.get("nearest_teammate"),
            "nearest_distance": d.get("nearest_distance"),
            "teammates_alive": d.get("teammates_alive"), "killer": d.get("killer"),
            "traded": traded(d, window_s), "delta_wp": d.get("delta_wp"),
        } for d in worst],
        "note": "distance is in game units (1 unit ~ 1.9 cm); traded = a teammate killed the "
                "killer within the window; delta_wp = win-probability change of the death",
    }
