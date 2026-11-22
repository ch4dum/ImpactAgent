"""Map Zones (§B2, sitemap "Map Zones"): one player or one team, by callout.

The input is the event tables the parse already stores: each kill carries the attacker's and the
victim's `last_place_name` (`attacker_place` / `victim_place`). The zone of an event is **our**
position there — the attacker's place when we got the kill, the victim's place when we died
(parameters.md §8.1 leaves the choice open; this is the one we document and test).

Filters: side (all / T / CT), phase (all / pre-plant / post-plant), economy (the round's buy type
for our side) and scope (me / team), exactly the four layers of the sitemap. There is no
"benchmark" for a zone K/D yet (that needs a population of players), so the colour is our own rule:
green above 1.0, red below, and a zone with no event stays uncoloured — never a fake benchmark.
"""

from __future__ import annotations

import pandas as pd

from iaserver.analysis.team import _zones_from_events

ECONOMIES = ("pistol", "eco", "semi-eco", "force", "full")


def _side_of(row: dict, focus: set[str]) -> tuple[str | None, bool] | None:
    """(our side, we were the attacker) for a kill that involves a focused player, else None."""
    attacker, victim = str(row.get("attacker_id")), str(row.get("victim_id"))
    if attacker in focus:
        return (row.get("attacker_side"), True)
    if victim in focus:
        return (row.get("victim_side"), False)
    return None


def _buy_of(round_meta: dict, side: str | None) -> str | None:
    if side == "CT":
        return round_meta.get("ct_buy_type")
    if side == "T":
        return round_meta.get("t_buy_type")
    return None


def _coord(value) -> float | None:
    """A world coordinate or None for a missing / NaN cell (never a silent 0)."""
    if value is None or pd.isna(value):
        return None
    return round(float(value), 1)


def build_zone_stats(*, kills: pd.DataFrame | None, damages: pd.DataFrame | None,
                     rounds: list[dict], focus: set[str],
                     side: str = "all", phase: str = "all",
                     economy: str = "all", max_points: int = 400,
                     tickrate: int = 64) -> dict:
    """-> {"zones": [...], "kills": n, "deaths": n, "events": n} for the focused players.

    Every point carries both positions the Map Zones map draws (replay-standard §9): `x`/`y` is
    where *we* stood (the event's zone) and `x2`/`y2` the other player (the victim of our kill, or
    the killer when we died), plus `second` - the replay time the round link opens at.
    """
    by_round = {int(r["round_no"]): r for r in rounds}
    zones = _zones_from_events(kills, damages)
    stats = {name: {"name": name, "x": zone["x"], "y": zone["y"],
                    "kills": 0, "deaths": 0, "points": []} for name, zone in zones.items()}
    total = 0
    total_kills = total_deaths = 0
    if kills is not None and len(kills):
        rows = kills[~kills["is_team_kill"].astype(bool) & ~kills["is_suicide"].astype(bool)]
        if "post_match" in rows.columns:
            rows = rows[~rows["post_match"].astype(bool)]
        for row in rows.to_dict(orient="records"):
            found = _side_of(row, focus)
            if found is None:
                continue
            our_side, we_attacked = found
            if side in ("T", "CT") and our_side != side:
                continue
            round_meta = by_round.get(int(row.get("round_no") or 0), {})
            plant_tick = round_meta.get("plant_tick")
            tick = int(row.get("tick") or 0)
            if phase == "pre" and plant_tick is not None and tick >= int(plant_tick):
                continue
            if phase == "post" and (plant_tick is None or tick < int(plant_tick)):
                continue
            if economy in ECONOMIES and _buy_of(round_meta, our_side) != economy:
                continue
            zone_name = row.get("attacker_place") if we_attacked else row.get("victim_place")
            if not zone_name or str(zone_name) not in stats:
                continue
            entry = stats[str(zone_name)]
            if we_attacked:
                entry["kills"] += 1
                total_kills += 1
                kind = "kill"
            else:
                entry["deaths"] += 1
                total_deaths += 1
                kind = "death"
            total += 1
            if len(entry["points"]) < max_points:
                x = row.get("attacker_x") if we_attacked else row.get("victim_x")
                y = row.get("attacker_y") if we_attacked else row.get("victim_y")
                x2 = row.get("victim_x") if we_attacked else row.get("attacker_x")
                y2 = row.get("victim_y") if we_attacked else row.get("attacker_y")
                freeze = round_meta.get("freeze_end_tick")
                second = (round((tick - int(freeze)) / max(1, tickrate))
                          if freeze is not None and tick >= int(freeze) else None)
                entry["points"].append({
                    "round_no": int(row.get("round_no") or 0), "tick": tick, "kind": kind,
                    "second": second,
                    "x": _coord(x), "y": _coord(y), "x2": _coord(x2), "y2": _coord(y2),
                    "weapon": None if pd.isna(row.get("weapon")) else str(row.get("weapon")),
                    "headshot": bool(row.get("headshot")),
                })
    for entry in stats.values():
        entry["events"] = entry["kills"] + entry["deaths"]
        entry["share"] = round(entry["events"] / total, 4) if total else 0.0
        entry["kd"] = (round(entry["kills"] / entry["deaths"], 2) if entry["deaths"]
                       else (float(entry["kills"]) if entry["events"] else None))
        entry["points"].sort(key=lambda p: (p["round_no"], p["tick"]))
    out = sorted(stats.values(), key=lambda z: (-z["events"], z["name"]))
    return {"zones": out, "kills": total_kills, "deaths": total_deaths, "events": total,
            "filters": {"side": side, "phase": phase, "economy": economy}}


def zone_tone(kd: float | None) -> str:
    """Our own colour rule for a zone K/D (no benchmark exists yet): >1 good, <1 bad."""
    if kd is None:
        return "none"
    if kd > 1.15:
        return "good"
    if kd < 0.85:
        return "bad"
    return "even"


def focus_ids(rows: list[dict], label_of: dict[str, str], scope: str,
              label: str | None) -> set[str] | None:
    """The ids the zone table counts: one player (`me`) or that player's team.

    The ids come from `label_of`'s keys, which includes the redacted pseudonyms a redact job wrote
    into the event tables — otherwise a hidden player's events disappeared from /zones (R198).
    An unknown label returns None instead of silently counting somebody else (R199).
    """
    labels = set(label_of.values())
    chosen = str(label or "").strip().upper() or None
    if chosen is None:
        chosen = label_of.get(str(rows[0].get("steam_id"))) if rows else None
    elif chosen not in labels:
        return None
    if chosen is None:
        return set()
    if scope == "me":
        wanted = {chosen}
    else:
        owner = next((r for r in rows if label_of.get(str(r.get("steam_id"))) == chosen), None)
        team = owner.get("team") if owner else None
        if team is None:
            return set()
        wanted = {label_of[str(r.get("steam_id"))] for r in rows
                  if r.get("team") == team and str(r.get("steam_id")) in label_of}
    return {sid for sid, value in label_of.items() if value in wanted}
