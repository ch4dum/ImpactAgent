"""One round of the 8 Hz replay as JSON for the browser (docs/design/nextphase §C).

The stored replay is a quantized parquet per round (pipeline/replay.py) plus the event tables.
This module turns those into the smallest payload the 2D player needs:

- `frames`: per player, one value per sampled tick (position, view yaw, HP, armor, weapon id,
  alive, flag bits) — columnar, so a round is tens of KB instead of a row per player per tick;
- `bomb`: the C4 path (carried / dropped / planted);
- `kills`: labels, weapon, headshot and the victim's position;
- `utility`: smokes (with their lifetime), fire footprints (from the molotov damage ticks, which
  is the only real evidence of where the fire was), flash / HE pops, and the throw line
  (approximate: the thrower's position at the throw tick → where it detonated);
- `blinds`: who was blinded when.

Privacy: no steam id ever leaves this module. Players are the P1..P10 labels of the scoreboard,
which is also what the coach uses.
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

FLAG = {"ducking": 1, "scoped": 2, "defusing": 4, "blind": 8, "has_bomb": 16}
SMOKE_RADIUS = 144.0            # game units, the radius the visibility model uses (impactagent)
FIRE_MAX_S = 8.0                # a molotov burns at most this long; the damage ticks say where
FIRE_NEAR_UNITS = 250.0         # damage inside this distance of a detonation belongs to that fire

FIRE_WEAPONS = {"molotov", "incgrenade", "inferno", "molotovgrenade"}
POP_KINDS = {"flash": "flash", "he": "he"}


def label_map(players: list[dict], pseudonyms: dict[str, str] | None = None) -> dict[str, str]:
    """Every id the bundle may hold -> the P1..P10 label of the scoreboard.

    A redact job rewrites the bundle's ids to `pseudonym(steam_id, salt)`
    (`pipeline/redact.py`), so the replay / kill tables are keyed by that pseudonym while
    `match_players` still keeps the real id (the row is only flagged `redacted`). The worker
    records the hash in `redacted_pseudonyms` (the API never holds the salt, review R74), and
    this function maps both ids to the same label — otherwise a redacted player would silently
    disappear from the replay after the job ran (review R160/R161).
    """
    from iaserver.coach.data import MatchData

    base = MatchData.label_map(players)
    out = {str(key): value for key, value in base.items() if value}
    for steam_id, pseudonym in (pseudonyms or {}).items():
        label = base.get(str(steam_id))
        if label and pseudonym:
            out[str(pseudonym)] = label
    return out


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _label(label_of: dict[str, str], steam_id: Any) -> str | None:
    if steam_id is None or (isinstance(steam_id, float) and math.isnan(steam_id)):
        return None
    return label_of.get(str(steam_id))


def _rows(frame: pd.DataFrame | None) -> list[dict]:
    return [] if frame is None or not len(frame) else frame.to_dict(orient="records")


def _frames(frame: pd.DataFrame, meta: dict, label_of: dict[str, str], players: list[dict],
            scale: float) -> dict:
    """Columnar per-player track, one entry per tick of the round (dead players keep the last
    position, so the client can draw the cross where they fell).

    r3 (replay-standard §5) adds what the HUD needs beyond the first replay: the money, the utility
    in the inventory, the helmet / defuse kit / airborne / spotted flag bits and the spotted-by
    mask (a bit per player index) — `spotted` and `approximate_spotted_by` in the demo.
    """
    ticks = sorted(int(t) for t in frame["tick"].unique())
    by_index: dict[int, dict] = {}
    for row in meta.get("players") or []:
        by_index[int(row["index"])] = {"label": label_of.get(str(row.get("steam_id")))}
    order = sorted(by_index)
    rank = {pi: i for i, pi in enumerate(order)}
    keys = ("x", "y", "z", "yaw", "pitch", "hp", "armor", "weapon", "money", "flash", "smoke",
            "he", "molly", "spotted_by")
    columns = {key: [[] for _ in order] for key in keys}
    alive = [[] for _ in order]
    flags = [[] for _ in order]
    last_pos: dict[int, tuple[float, float, float]] = {}
    grouped = {int(pi): g.set_index("tick") for pi, g in frame.groupby("player")}
    for tick in ticks:
        for pi in order:
            g = grouped.get(pi)
            row = g.loc[tick] if g is not None and tick in g.index else None
            rank_i = rank[pi]
            if row is None:
                # a player without a sample at this tick: keep the last known position (a dead
                # player's cross must not jump to 0,0), and say alive = 0
                x, y, z = last_pos.get(pi, (None, None, None))
                for key in columns:
                    columns[key][rank_i].append(None)
                for key, value in (("x", x), ("y", y), ("z", z)):
                    columns[key][rank_i][-1] = round(value, 1) if value is not None else None
                alive[rank_i].append(0)
                flags[rank_i].append(0)
                continue
            x, y = float(row["x"]) * scale, float(row["y"]) * scale
            z = float(row.get("z") or 0) * scale    # an r2 replay has no z column
            if int(row.get("alive") or 0):
                last_pos[pi] = (x, y, z)
            elif pi in last_pos:
                x, y, z = last_pos[pi]
            columns["x"][rank_i].append(round(x, 1))
            columns["y"][rank_i].append(round(y, 1))
            columns["z"][rank_i].append(round(z, 1))
            columns["yaw"][rank_i].append(int(round(float(row["yaw"]) * float(meta.get("yaw_scale") or 1.0))))
            columns["pitch"][rank_i].append(int(row.get("pitch") or 0))
            columns["hp"][rank_i].append(int(row.get("hp") or 0))
            columns["armor"][rank_i].append(int(row.get("armor") or 0))
            columns["weapon"][rank_i].append(int(row.get("weapon") or 0))
            for key in ("money", "flash", "smoke", "he", "molly", "spotted_by"):
                if key in frame.columns:
                    columns[key][rank_i].append(int(row.get(key) or 0))
                else:                    # an r2 replay: the column does not exist
                    columns[key][rank_i].append(None)
            alive[rank_i].append(int(row.get("alive") or 0))
            flags[rank_i].append(int(row.get("flags") or 0))
    team_of = {p["label"]: p["team"] for p in players if p.get("label")}
    return {
        "ticks": ticks,
        "players": [{"label": by_index[pi]["label"], "team": team_of.get(by_index[pi]["label"]),
                     **{key: columns[key][rank[pi]] for key in keys},
                     "alive": alive[rank[pi]], "flags": flags[rank[pi]]}
                    for pi in order],
    }


def _nearest_track(frames: dict, label: str, tick: int) -> tuple[float, float] | None:
    ticks = frames["ticks"]
    if not ticks:
        return None
    entry = next((p for p in frames["players"] if p["label"] == label), None)
    if entry is None:
        return None
    i = min(range(len(ticks)), key=lambda k: abs(ticks[k] - tick))
    x, y = entry["x"][i], entry["y"][i]
    return None if x is None or y is None else (x, y)


def _round_kills(kills: pd.DataFrame | None, label_of: dict[str, str], round_no: int,
                 frames: dict, freeze_end: int | None, tickrate: float) -> list[dict]:
    out: list[dict] = []
    ticks = frames["ticks"]
    first, last = (ticks[0], ticks[-1]) if ticks else (None, None)
    for row in _rows(kills):
        if int(row.get("round_no") or 0) != round_no or bool(row.get("post_match")):
            continue
        tick = int(row["tick"])
        if first is not None and not first <= tick <= last:
            continue                       # outside the sampled window (e.g. a warmup kill)
        victim = _label(label_of, row.get("victim_id"))
        pos = None
        if _num(row.get("victim_x")) is not None:
            pos = (float(row["victim_x"]), float(row["victim_y"]))
        elif victim:
            pos = _nearest_track(frames, victim, tick)
        out.append({
            "tick": tick,
            "time_s": round((tick - freeze_end) / tickrate, 1) if freeze_end is not None else None,
            "attacker": _label(label_of, row.get("attacker_id")),
            "victim": victim,
            "assister": _label(label_of, row.get("assister_id")),
            "weapon": None if pd.isna(row.get("weapon")) else str(row.get("weapon")),
            "headshot": bool(row.get("headshot")),
            "team_kill": bool(row.get("is_team_kill")),
            "x": round(pos[0], 1) if pos else None,
            "y": round(pos[1], 1) if pos else None,
        })
    return sorted(out, key=lambda k: k["tick"])


def _bomb_path(bomb: pd.DataFrame | None, round_no: int, scale: float) -> list[list]:
    out = []
    for row in _rows(bomb):
        if int(row.get("round_no") or 0) != round_no:
            continue
        out.append([int(row["tick"]), round(float(row["x"]) * scale, 1),
                    round(float(row["y"]) * scale, 1), int(row.get("kind") or 0)])
    return sorted(out, key=lambda r: r[0])


def _smokes(smokes: pd.DataFrame | None, round_no: int) -> list[dict]:
    out = []
    for row in _rows(smokes):
        if int(row.get("round_no") or 0) != round_no:
            continue
        start, end = int(row.get("detonate_tick") or 0), int(row.get("expire_tick") or 0)
        out.append({"start": start, "end": max(end, start), "x": round(float(row["x"]), 1),
                    "y": round(float(row["y"]), 1), "r": SMOKE_RADIUS})
    return out


def _fires(detonations: pd.DataFrame | None, damages: pd.DataFrame | None, round_no: int,
           tickrate: float) -> list[dict]:
    """Molotov / incendiary footprints: the damage ticks inside the fire (real evidence)."""
    out = []
    dmg = [row for row in _rows(damages)
           if int(row.get("round_no") or 0) == round_no
           and str(row.get("weapon") or "").lower() in FIRE_WEAPONS]
    for det in _rows(detonations):
        if int(det.get("round_no") or 0) != round_no or det.get("type") != "molotov":
            continue
        start = int(det["tick"])
        last = start + int(FIRE_MAX_S * tickrate)
        dx, dy = float(det["x"]), float(det["y"])
        # only damage that is near this detonation: two mollies can burn at the same time
        inside = [d for d in dmg if start <= int(d["tick"]) <= last
                  and _num(d.get("victim_x")) is not None
                  and math.hypot(float(d["victim_x"]) - dx,
                                 float(d["victim_y"]) - dy) <= FIRE_NEAR_UNITS]
        points = sorted({(round(float(d["victim_x"]), 1), round(float(d["victim_y"]), 1))
                         for d in inside})
        out.append({
            "start": start,
            "end": max([int(d["tick"]) for d in inside] + [start]),
            "points": [[x, y] for x, y in points[:40]] or [[round(dx, 1), round(dy, 1)]],
        })
    return out


def _pops(detonations: pd.DataFrame | None, round_no: int) -> list[dict]:
    return [{"tick": int(row["tick"]), "kind": POP_KINDS[str(row["type"])],
             "x": round(float(row["x"]), 1), "y": round(float(row["y"]), 1)}
            for row in _rows(detonations)
            if int(row.get("round_no") or 0) == round_no and str(row.get("type")) in POP_KINDS]


def _throws(detonations: pd.DataFrame | None, grenades: pd.DataFrame | None, round_no: int,
            label_of: dict[str, str], frames: dict) -> list[dict]:
    """Approximate throw line: the thrower at the throw tick → where it detonated."""
    throws = [row for row in _rows(grenades) if int(row.get("round_no") or 0) == round_no]
    out = []
    for det in _rows(detonations):
        if int(det.get("round_no") or 0) != round_no:
            continue
        same = [t for t in throws
                if str(t.get("type")) == str(det.get("type"))
                and str(t.get("thrower_id")) == str(det.get("thrower_id"))
                and int(t.get("throw_tick") or 0) <= int(det["tick"])]
        if not same:
            continue
        throw = max(same, key=lambda t: int(t["throw_tick"]))
        label = _label(label_of, throw.get("thrower_id"))
        origin = _nearest_track(frames, label, int(throw["throw_tick"])) if label else None
        if origin is None:
            continue
        out.append({"kind": str(det.get("type")), "from": [round(origin[0], 1), round(origin[1], 1)],
                    "to": [round(float(det["x"]), 1), round(float(det["y"]), 1)],
                    "tick": int(throw["throw_tick"]), "approx": True})
    return out


def _blinds(blinds: pd.DataFrame | None, round_no: int, label_of: dict[str, str],
            tickrate: float) -> list[dict]:
    out = []
    for row in _rows(blinds):
        if int(row.get("round_no") or 0) != round_no:
            continue
        duration = _num(row.get("duration"))
        out.append({"tick": int(row["tick"]), "end": int(int(row["tick"]) + (duration or 0) * tickrate),
                    "victim": _label(label_of, row.get("victim_id")),
                    "thrower": _label(label_of, row.get("thrower_id"))})
    return out


def build_round(*, round_meta: dict, replay_meta: dict, replay_round: pd.DataFrame,
                players: list[dict], label_of: dict[str, str], tickrate: float,
                bomb: pd.DataFrame | None = None, kills: pd.DataFrame | None = None,
                smokes: pd.DataFrame | None = None, detonations: pd.DataFrame | None = None,
                grenades: pd.DataFrame | None = None, damages: pd.DataFrame | None = None,
                blinds: pd.DataFrame | None = None, plan: dict | None = None) -> dict:
    """The `/matches/{id}/replay/{round_no}` body. `players`: label/name/team/redacted."""
    scale = float(replay_meta.get("scale_xyz") or 1.0)
    round_no = int(round_meta["round_no"])
    freeze_end = round_meta.get("freeze_end_tick")
    frames = _frames(replay_round, replay_meta, label_of, players, scale)
    return {
        "round": {**round_meta, "tickrate": tickrate,
                  "hz": int(replay_meta.get("hz") or 8),
                  "step_ticks": int(replay_meta.get("step_ticks") or 1)},
        "map": plan,
        "players": [{"label": p["label"], "name": p["name"], "team": p["team"],
                     "redacted": bool(p.get("redacted"))} for p in players if p.get("label")],
        "weapons": replay_meta.get("weapons") or [],
        "frames": frames,
        "bomb": _bomb_path(bomb, round_no, scale),
        "kills": _round_kills(kills, label_of, round_no, frames, freeze_end, tickrate),
        "smokes": _smokes(smokes, round_no),
        "fires": _fires(detonations, damages, round_no, tickrate),
        "pops": _pops(detonations, round_no),
        "throws": _throws(detonations, grenades, round_no, label_of, frames),
        "blinds": _blinds(blinds, round_no, label_of, tickrate),
    }
