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
FIRE_BURN_S = 7.0               # CS2 molotov / incendiary burn time (fallback for pre-p3 bundles)
# §8.9: the fire shape comes from the flames, never from the players it burned. demoparser2 0.42
# lists CInferno's `Grenade.m_firePositions` in `list_updated_fields()` but cannot return it
# (`parse_ticks` is player props only, `parse_grenades(extra=...)` keeps its own columns), and
# awpy's `Demo.fires` is one row per inferno with just the impact point. So the field is rebuilt as
# a fixed 7-flame pattern around the impact point, inside the spread radius.
# Radius evidence: across the stored test matches the median distance of a burning victim from the
# detonation is 162 units (416 damage samples), so the flames cover a 200-unit field.
FIRE_SPREAD_RADIUS = 200.0      # world units, outer edge of the flame field around the impact
FIRE_FLAME_RADIUS = 62.0        # world units, one flame blob (the field is covered by 7 of them)
FIRE_FLAMES = 7

FIRE_WEAPONS = {"molotov", "incgrenade", "inferno", "molotovgrenade"}
POP_KINDS = {"flash": "flash", "he": "he"}


def fire_flames(entity_id: int) -> list[list[float]]:
    """Flame offsets (dx, dy) of one fire, in world units (§8.9 fallback).

    One ring of `FIRE_FLAMES` flames at ~0.62 of the spread radius around a slightly offset centre,
    rotated and jittered from the entity id so two mollies never look identical. Deterministic: the
    same fire draws the same shape on every frame, so the area only grows and shrinks with time.
    """
    seed = (int(entity_id) * 2654435761 + 0x9E3779B9) & 0xFFFFFFFF

    def rand() -> float:
        nonlocal seed
        seed = (seed * 1664525 + 1013904223) & 0xFFFFFFFF
        return seed / 0xFFFFFFFF

    ring = (FIRE_SPREAD_RADIUS - FIRE_FLAME_RADIUS) * 0.94
    spin = rand() * math.tau
    out: list[list[float]] = []
    for index in range(FIRE_FLAMES):
        angle = spin + index * math.tau / FIRE_FLAMES + (rand() - 0.5) * 0.35
        radius = ring * (0.86 + rand() * 0.14)
        jitter = (rand() - 0.5) * 0.16
        out.append([round(math.cos(angle + jitter) * radius, 1),
                    round(math.sin(angle + jitter) * radius, 1)])
    return out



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
            "he", "molly", "spotted_by", "place")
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
            columns["place"][rank_i].append(str(row.get("place") or "") or None)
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


def _round_shots(shots: pd.DataFrame | None, label_of: dict[str, str],
                 round_no: int, ticks: list[int]) -> list[dict]:
    """Every bullet of the round (replay-standard §8.5): the tracer is drawn from these.

    Only events inside the sampled window (a warmup shot has no frames to draw from), no steam id
    and no hit data - the tracer follows the shooter's aim yaw at that tick. `weapon_fire` also
    fires for knife swings, which have no tracer: those rows are dropped here.
    """
    if shots is None or not len(shots):
        return []
    first, last = (ticks[0], ticks[-1]) if ticks else (None, None)
    out: list[dict] = []
    for row in _rows(shots):
        if int(row.get("round_no") or 0) != round_no:
            continue
        weapon = row.get("weapon")
        name = None if pd.isna(weapon) else str(weapon)
        if name is None or name.startswith("knife") or name == "bayonet":
            continue
        tick = int(row["tick"])
        if first is not None and not first <= tick <= last:
            continue
        label = _label(label_of, row.get("shooter_id"))
        if not label:
            continue
        out.append({"tick": tick, "a": label, "w": name})
    return sorted(out, key=lambda shot: shot["tick"])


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
            "wallbang": bool(row.get("wallbang")),
            "through_smoke": bool(row.get("through_smoke")),
            "noscope": bool(row.get("noscope")),
            "attacker_blind": bool(row.get("attacker_blind")),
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


def _utility(paths: pd.DataFrame | None, smokes: pd.DataFrame | None,
             detonations: pd.DataFrame | None, damages: pd.DataFrame | None,
             grenades: pd.DataFrame | None, frames: dict, round_no: int,
             label_of: dict[str, str], players: list[dict], scale: float,
             tickrate: float, fires: pd.DataFrame | None = None) -> list[dict]:
    """One object per thrown grenade (replay-standard §7.3).

    The flight path is the real projectile track (8 Hz, `events/grenade_paths.parquet`), matched
    to its detonation by entity id. A smoke keeps its stored lifetime; a molotov's fire is the
    real damage footprint; flash / HE are a short burst. A bundle parsed before the path table
    existed still gets the old straight throw -> detonation fallback (marked `approx`).
    """
    side_of = {p["label"]: p.get("team") for p in players if p.get("label")}
    out: list[dict] = []
    seen: set[int] = set()
    track = [] if paths is None or not len(paths) else [
        row for row in _rows(paths) if int(row.get("round_no") or 0) == round_no]
    by_entity: dict[tuple[int, int], list[dict]] = {}
    for row in track:
        entity = int(row.get("entity_id") or 0)
        segment = int(row.get("segment") or 0)
        by_entity.setdefault((entity, segment), []).append(row)
    # smoke lifetimes by entity id, so a smoke's disc lasts exactly as long as the game's
    smoke_by_entity: dict[int, dict] = {}
    for row in _rows(smokes):
        if int(row.get("round_no") or 0) == round_no:
            smoke_by_entity[int(row.get("entity_id") or 0)] = row
    fire_rows = _fires(fires, detonations, round_no, tickrate)
    used_fires: set[int] = set()
    pops = _pops(detonations, round_no)
    covered: set[int] = set()
    for (entity, segment), rows in sorted(by_entity.items()):
        rows.sort(key=lambda r: int(r["tick"]))
        kind = str(rows[0].get("type") or "")
        thrower = _label(label_of, rows[0].get("thrower_id"))
        throw_tick = int(rows[0]["tick"])
        detonate = int(rows[-1]["tick"])
        # the same entity id can survive a flight (or be reused): the next event of this kind is
        # the real end of the throw, never "the last row the parser returned"
        if kind in ("smoke", "molotov", "flash", "he"):
            later = [int(det["tick"]) for det in _rows(detonations)
                     if int(det.get("round_no") or 0) == round_no
                     and str(det.get("type")) == kind
                     and throw_tick <= int(det["tick"]) <= throw_tick + tickrate * 6]
            if later:
                detonate = min(later)
        path = [[int(r["tick"]), round(float(r["x"]), 1),
                 round(float(r["y"]), 1), round(float(r.get("z") or 0), 1)]
                for r in rows if int(r["tick"]) <= detonate]
        fire = None
        if kind == "smoke":
            smoke = smoke_by_entity.get(entity)
            if smoke is not None:
                detonate = int(smoke.get("detonate_tick") or detonate)
                path = [point for point in path if point[0] <= detonate] or path
        elif kind == "molotov":
            # one fire per molly: nearest unused fire to where THIS bottle landed (review R233)
            land = (path[-1][1], path[-1][2]) if path else None
            fire = _claim_fire(fire_rows, used_fires, detonate, land, tickrate * 2)
            if fire is not None:
                detonate = int(fire["start"])
                path = [point for point in path if point[0] <= detonate] or path
        # the projectile entity of a smoke lives on as the cloud: keep the flight only
        if path and path[-1][0] < throw_tick:
            path = [path[-1]]
        start_tick = throw_tick
        end_tick = detonate
        item: dict = {"id": entity * 1000 + segment, "kind": kind, "thrower": thrower,
                      "side": side_of.get(thrower or ""), "throw_tick": throw_tick,
                      "detonate_tick": detonate, "start": end_tick, "end": end_tick,
                      "path": path, "approx": False,
                      "x": path[-1][1] if path else 0.0, "y": path[-1][2] if path else 0.0}
        if kind == "smoke":
            smoke = smoke_by_entity.get(entity)
            if smoke is not None:
                item["start"] = int(smoke.get("detonate_tick") or start_tick)
                item["end"] = max(item["start"], int(smoke.get("expire_tick") or end_tick))
                item["x"] = round(float(smoke["x"]), 1)
                item["y"] = round(float(smoke["y"]), 1)
            item["r"] = SMOKE_RADIUS
        elif kind == "molotov":
            item["start"], item["end"] = end_tick, end_tick + int(FIRE_BURN_S * tickrate)
            if fire is not None:
                # the game's own interval (startburn -> inferno_expire) and the flame field (§8.9)
                item["start"], item["end"] = int(fire["start"]), max(
                    int(fire["start"]) + 1, int(fire["end"]))
                item["x"], item["y"] = fire["x"], fire["y"]
                item["flames"] = fire["flames"]
            else:
                item["flames"] = fire_flames(0)
                item["approx"] = True
            item["flame_r"] = FIRE_FLAME_RADIUS
        covered.add(detonate if kind != "smoke" else int(item["start"]))
        seen.add(entity)
        out.append(item)
    # detonations without a path (an old bundle, or a projectile the parser could not track):
    # keep the layer with the straight throw -> detonation line the first replay drew
    for throw in _throws(detonations, grenades, round_no, label_of, frames):
        kind = throw["kind"]
        start = int(throw["tick"])
        end = next((int(det["tick"]) for det in _rows(detonations)
                    if int(det.get("round_no") or 0) == round_no
                    and str(det.get("type")) == kind and int(det["tick"]) >= start), start)
        if any(abs(end - covered_tick) <= tickrate for covered_tick in covered):
            continue
        if any(item["kind"] == kind and int(item.get("throw_tick") or 0) >= start - tickrate * 6
               for item in out):
            continue
        path = [[start, throw["from"][0], throw["from"][1], 0],
                [end, throw["to"][0], throw["to"][1], 0]]
        item = {"id": None, "kind": kind, "thrower": throw["thrower"],
                "side": side_of.get(throw["thrower"] or ""), "throw_tick": start,
                "detonate_tick": end, "start": end, "end": end,
                "path": path, "approx": True, "x": throw["to"][0], "y": throw["to"][1]}
        if kind == "smoke":
            item["r"] = SMOKE_RADIUS
            smoke = next((s for s in _rows(smokes)
                          if int(s.get("round_no") or 0) == round_no
                          and abs(int(s.get("detonate_tick") or 0) - end) <= tickrate), None)
            if smoke is not None:
                item["end"] = max(end, int(smoke.get("expire_tick") or end))
        elif kind == "molotov":
            fire = _claim_fire(fire_rows, used_fires, end, (throw["to"][0], throw["to"][1]),
                               tickrate * 1.5)
            if fire is not None:
                item["start"], item["end"] = int(fire["start"]), int(fire["end"])
                item["x"], item["y"] = fire["x"], fire["y"]
                item["flames"] = fire["flames"]
            else:
                item["flames"] = fire_flames(0)
            item["flame_r"] = FIRE_FLAME_RADIUS
        out.append(item)
    return sorted(out, key=lambda item: (int(item["start"]), item["kind"]))


def _claim_fire(fire_rows: list[dict], used: set[int], tick: int,
                landed: tuple[float, float] | None, window: float) -> dict | None:
    """The fire of ONE molotov: an unused fire that started within `window` ticks of `tick`,
    nearest to where the bottle landed (then nearest in time). Two mollies thrown together each get
    their own fire - matching by time alone gave both the first one (review R233)."""
    best: tuple[float, float, int] | None = None
    for index, fire in enumerate(fire_rows):
        if index in used or abs(int(fire["start"]) - tick) > window:
            continue
        distance = (math.hypot(fire["x"] - landed[0], fire["y"] - landed[1])
                    if landed is not None else 0.0)
        key = (distance, abs(int(fire["start"]) - tick), index)
        if best is None or key < best:
            best = key
    if best is None:
        return None
    used.add(best[2])
    return fire_rows[best[2]]


def _fires(fires: pd.DataFrame | None, detonations: pd.DataFrame | None,
           round_no: int, tickrate: float) -> list[dict]:
    """Molotov / incendiary fire fields: real burn interval + flame layout (8.9).

    `fires` (`events/fires.parquet`, parsed from `inferno_startburn` + `inferno_expire`) carries the
    exact start and expire tick plus the impact point per fire entity. The shape is the flame field
    around that point (`fire_flames`), never the players who took damage.

    A bundle parsed before p3 has no fires table: then the detonation tick plus the standard burn
    time is all we know (documented fallback), still never damage positions.
    """
    out: list[dict] = []
    for row in _rows(fires):
        if int(row.get("round_no") or 0) != round_no:
            continue
        entity = int(row.get("entity_id") or 0)
        start = int(row["start_tick"])
        end = max(start + 1, int(row.get("expire_tick") or start))
        out.append({"entity_id": entity, "start": start, "end": end,
                    "x": round(float(row["x"]), 1), "y": round(float(row["y"]), 1),
                    "flames": fire_flames(entity), "flame_r": FIRE_FLAME_RADIUS})
    if out:
        return out
    for det in _rows(detonations):
        if int(det.get("round_no") or 0) != round_no or det.get("type") != "molotov":
            continue
        entity = int(det.get("entity_id") or 0) if det.get("entity_id") is not None else 0
        start = int(det["tick"])
        out.append({"entity_id": entity, "start": start,
                    "end": start + int(FIRE_BURN_S * tickrate),
                    "x": round(float(det["x"]), 1), "y": round(float(det["y"]), 1),
                    "flames": fire_flames(entity), "flame_r": FIRE_FLAME_RADIUS})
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
                    "tick": int(throw["throw_tick"]), "thrower": label, "approx": True})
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


def _bomb_events(events: pd.DataFrame | None, round_no: int, label_of: dict[str, str]) -> list[dict]:
    return [{"tick": int(row["tick"]), "type": str(row.get("type") or ""),
             "label": _label(label_of, row.get("steam_id")),
             "has_kit": (None if row.get("has_kit") is None or pd.isna(row.get("has_kit"))
                          else bool(row.get("has_kit")))}
            for row in _rows(events) if int(row.get("round_no") or 0) == round_no]


def build_round(*, round_meta: dict, replay_meta: dict, replay_round: pd.DataFrame,
                players: list[dict], label_of: dict[str, str], tickrate: float,
                bomb: pd.DataFrame | None = None, kills: pd.DataFrame | None = None,
                smokes: pd.DataFrame | None = None, detonations: pd.DataFrame | None = None,
                grenades: pd.DataFrame | None = None, damages: pd.DataFrame | None = None,
                blinds: pd.DataFrame | None = None, grenade_paths: pd.DataFrame | None = None,
                bomb_events: pd.DataFrame | None = None, map_name: str | None = None,
                shots: pd.DataFrame | None = None, fires: pd.DataFrame | None = None) -> dict:
    """The `/matches/{id}/replay/{round_no}` body. `players`: label/name/team/redacted."""
    scale = float(replay_meta.get("scale_xyz") or 1.0)
    round_no = int(round_meta["round_no"])
    freeze_end = round_meta.get("freeze_end_tick")
    frames = _frames(replay_round, replay_meta, label_of, players, scale)
    return {
        "round": {**round_meta, "tickrate": tickrate,
                  "hz": int(replay_meta.get("hz") or 8),
                  "step_ticks": int(replay_meta.get("step_ticks") or 1)},
        "map_name": map_name,
        "players": [{"label": p["label"], "name": p["name"], "team": p["team"],
                     "redacted": bool(p.get("redacted"))} for p in players if p.get("label")],
        "weapons": replay_meta.get("weapons") or [],
        "frames": frames,
        "bomb": _bomb_path(bomb, round_no, scale),
        "bomb_events": _bomb_events(bomb_events, round_no, label_of),
        "kills": _round_kills(kills, label_of, round_no, frames, freeze_end, tickrate),
        "shots": _round_shots(shots, label_of, round_no, frames["ticks"]),
        "utility": _utility(grenade_paths, smokes, detonations, damages, grenades, frames,
                            round_no, label_of, players, scale, tickrate, fires),
        "blinds": _blinds(blinds, round_no, label_of, tickrate),
    }
