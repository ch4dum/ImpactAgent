"""8 Hz replay track of a match, one parquet file per round (docs/design/backend.md §6.3).

Per sampled tick (every `tickrate / 8` ticks, from freeze_end − 5 s to round_end + 5 s) and
player: quantized position, view angles, HP, armor, active weapon, alive and a flag bitfield
(ducking, scoped, defusing, blind, carrying the bomb). Plus the bomb's path for the round:
carried by a player, lying on the ground after a drop, or planted.

The bomb's state at the start of a round is read from the C4 entity (awpy's `bomb` dataset,
which reconstructs possession from entity / inventory state), not inferred from the first game
event of the round: r1 guessed from the first event and had no bomb rows before it, r2 has the
path from freeze end (backend.md §6.3).

Everything is stored as small integer columns so zstd packs it well (~1–3 MB per match). The
scales, the player index and the weapon table live in `replay/r{N}/meta.json`; the format is
versioned separately from the event tables (`REPLAY_VERSION`), so a replay-only change does not
force a parse bump.

Built from the same plain `.dem` as the state snapshot (one parser, ~1 s) after the parse child
process has finished: keeping it in `ParsedDemo` would make the pickled child result ~20x
bigger (backend.md §6.3).
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from demoparser2 import DemoParser

REPLAY_VERSION = "r4"
REPLAY_HZ = 8
WINDOW_SECONDS = 5.0  # collect this much before freeze end and after round end

# flag bits of the `flags` column (int16 since r3: helmet / defuser / airborne / spotted joined)
FLAG_BITS = {"ducking": 1, "scoped": 2, "defusing": 4, "blind": 8, "has_bomb": 16,
             "helmet": 32, "defuser": 64, "airborne": 128, "spotted": 256}

TICK_PROPS = [
    "X", "Y", "Z", "yaw", "pitch", "health", "armor_value", "active_weapon_name",
    "is_alive", "ducking", "is_scoped", "is_defusing",
    # replay-standard §5: money, helmet, defuse kit, airborne, spotted (who sees whom), utility
    "balance", "has_helmet", "has_defuser", "is_airborne", "spotted", "approximate_spotted_by",
    "inventory", "last_place_name",
]
ROUND_COLUMNS = ["tick", "player", "x", "y", "z", "yaw", "pitch", "hp", "armor", "weapon",
                 "alive", "flags", "money", "flash", "smoke", "he", "molly", "spotted_by", "place"]
BOMB_COLUMNS = ["round_no", "tick", "x", "y", "z", "carrier", "kind"]

BOMB_DROPPED, BOMB_CARRIED, BOMB_PLANTED = 0, 1, 2

# inventory display name -> the utility column it counts
UTILITY_ITEMS = {
    "flash": {"flashbang"},
    "smoke": {"smoke grenade"},
    "he": {"high explosive grenade"},
    "molly": {"molotov", "incendiary grenade"},
}

# int16 covers ±32767 quantized steps; keep headroom below the maximum.
_XYZ_STEPS = 32000.0
_YAW_SCALE = 0.01  # degrees per step (int16, ±180)
_MIN_XYZ_SCALE = 0.05  # never finer than 5 cm: demo positions are noisy floats

_ROUND_DTYPES = {"tick": "int32", "player": "int8", "x": "int16", "y": "int16", "z": "int16",
                 "yaw": "int16", "pitch": "int8", "hp": "int8", "armor": "int8", "weapon": "int8",
                 "alive": "int8", "flags": "int16", "money": "int16", "flash": "int8",
                 "smoke": "int8", "he": "int8", "molly": "int8", "spotted_by": "int16"}


@dataclass
class Replay:
    """Quantized 8 Hz track of one match: meta (indexes + scales), one frame per round, bomb."""
    meta: dict
    rounds: dict[int, pd.DataFrame]
    bomb: pd.DataFrame
    timings: dict[str, float] = field(default_factory=dict)


# --------------------------------------------------------------------------- helpers

def _file_info(path: Path, rows: int) -> dict:
    data = path.read_bytes()
    return {"rows": rows, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _round_windows(p) -> list[tuple[int, int, int]]:
    """-> [(round_no, first_tick, last_tick)] with WINDOW_SECONDS padding on both sides."""
    pad = int(WINDOW_SECONDS * p.tickrate)
    return [(int(r.round_no), max(0, int(r.freeze_end_tick) - pad), int(r.end_tick) + pad)
            for r in p.rounds.sort_values("round_no").itertuples(index=False)]


def _xyz_scale(raw: pd.DataFrame) -> float:
    """Smallest 2-decimal scale that fits every coordinate into int16."""
    values = raw[["X", "Y", "Z"]].to_numpy(dtype="float64").ravel()
    values = values[np.isfinite(values)]
    max_abs = float(np.abs(values).max()) if len(values) else 0.0
    return max(_MIN_XYZ_SCALE, math.ceil(max_abs / _XYZ_STEPS * 100.0) / 100.0)


def _quantize(v, scale: float, dtype: str, lo: int, hi: int, what: str,
              clip: bool = False) -> np.ndarray:
    """Round to integer steps. `clip`: saturate at lo/hi instead of failing (HP / armor / pitch,
    where a slightly out-of-range value is not worth losing the whole replay for)."""
    q = np.rint(np.asarray(v, dtype="float64") / scale)
    q = np.nan_to_num(q, nan=0.0, posinf=hi, neginf=lo)
    if clip:
        return np.clip(q, lo, hi).astype(dtype)
    over = (q > hi) | (q < lo)
    if over.any():  # only when a demo coordinate is far outside the usual map bounds
        raise ValueError(f"replay: {int(over.sum())} {what} values outside the int16 range "
                         f"(scale {scale}); adjust the scale")
    return q.astype(dtype)


def _norm_yaw(yaw) -> np.ndarray:
    """-> [-180, 180) degrees, so int16 at 0.01° fits."""
    return (np.asarray(yaw, dtype="float64") + 180.0) % 360.0 - 180.0


def _bomb_events(parser: DemoParser) -> pd.DataFrame:
    """bomb_pickup / bomb_dropped / bomb_beginplant / bomb_planted -> one frame, sorted by tick."""
    rows = []
    for name, kind in (("bomb_pickup", "pickup"), ("bomb_dropped", "dropped"),
                       ("bomb_beginplant", "beginplant"), ("bomb_planted", "planted")):
        try:
            ev = pd.DataFrame(parser.parse_event(name))
        except Exception:  # event missing in this demo
            continue
        if ev.empty or "tick" not in ev.columns:
            continue
        sid = ev["user_steamid"] if "user_steamid" in ev.columns else pd.Series([None] * len(ev))
        for tick, s in zip(ev["tick"], sid):
            rows.append({"tick": int(tick), "kind": kind, "steam_id": None if pd.isna(s) else str(s)})
    return pd.DataFrame(rows, columns=["tick", "kind", "steam_id"]).sort_values(
        "tick", kind="mergesort").reset_index(drop=True)


def _bomb_entity_states(plain_dem: Path, p, sampled: dict[int, np.ndarray]) -> dict[int, dict]:
    """State of the C4 entity at the first sampled tick of every round (awpy, not events).

    awpy's `bomb` dataset reconstructs possession (pickup / drop / plant / defuse) from the C4
    entity and the players' inventories, so it also knows the hand-out at the start of a round,
    which the demo fires as a `bomb_pickup` before freeze end (outside the sample window).
    -> {round_no: {"carrier": steam_id} | {"ground": (x, y, z)}}; {} when awpy is not installed
    or cannot read the demo (the caller then falls back to the first in-window event).
    """
    try:
        import awpy
    except ImportError:  # worker installed without .[visibility]
        return {}
    try:
        raw = awpy.Demo(str(plain_dem)).bomb
        # awpy returns polars: to_pandas keeps the column names (pd.DataFrame(polars) would
        # interpret each column as a row)
        frame = raw.to_pandas() if hasattr(raw, "to_pandas") else pd.DataFrame(raw)
    except Exception:  # noqa: BLE001 - a replay without the entity state is still useful
        return {}
    if frame.empty or "tick" not in frame.columns:
        return {}
    frame = frame.sort_values("tick", kind="mergesort")
    # The state of round N's bomb is decided by the actions after round N-1 ended (the hand-out
    # happens in freeze time); round 1 looks from the start of the demo. Our own `start_tick` is
    # not usable here: for the first round it equals freeze end (no round_start before it).
    ends = {int(r.round_no): int(r.end_tick) for r in p.rounds.itertuples(index=False)}
    order = sorted(ends)
    lower = {rn: (-1 if i == 0 else ends[order[i - 1]]) for i, rn in enumerate(order)}
    out: dict[int, dict] = {}
    for rn, ticks in sampled.items():
        if ticks.size == 0 or rn not in ends:
            continue
        # last possession action between the previous round end and the first sampled tick
        prior = frame[(frame["tick"] > lower[rn]) & (frame["tick"] <= int(ticks[0]))]
        if prior.empty:
            continue
        last = prior.iloc[-1]
        event = str(last["event"])
        if event == "pickup" and pd.notna(last["steamid"]):
            out[rn] = {"carrier": str(int(last["steamid"]))}
        elif event == "drop" and pd.notna(last["x"]):
            out[rn] = {"ground": (float(last["x"]), float(last["y"]), float(last["z"]))}
    return out


def _blind_pairs(p, sampled: dict[int, np.ndarray]) -> set[tuple[int, str]]:
    """(tick, steam_id) pairs where the player is still blind at a sampled tick."""
    out: set[tuple[int, str]] = set()
    bl = p.blinds
    if bl is None or bl.empty:
        return out
    for r in bl.itertuples(index=False):
        ticks = sampled.get(int(r.round_no))
        if ticks is None or ticks.size == 0 or pd.isna(r.duration) or pd.isna(r.tick):
            continue
        start = int(r.tick)
        lo, hi = np.searchsorted(ticks, [start, start + float(r.duration) * p.tickrate])
        for t in ticks[lo:hi]:
            out.add((int(t), str(r.victim_id)))
    return out


def _positions(raw: pd.DataFrame) -> dict[tuple[int, int], tuple[np.ndarray, np.ndarray]]:
    """(round_no, player index) -> (ticks, XYZ floats), for nearest-sample lookups."""
    out = {}
    for (rn, pi), g in raw.groupby(["round_no", "player"], sort=False):
        g = g.sort_values("tick", kind="mergesort")
        out[(int(rn), int(pi))] = (g["tick"].to_numpy(), g[["X", "Y", "Z"]].to_numpy(dtype="float64"))
    return out


def _nearest(raw_pos, rn: int, player: int, tick: int) -> tuple[float, float, float] | None:
    """(X, Y, Z) of one player at the sampled tick closest to `tick`."""
    entry = raw_pos.get((int(rn), int(player)))
    if entry is None:
        return None
    ticks, xyz = entry
    if ticks.size == 0:
        return None
    j = int(np.abs(ticks - int(tick)).argmin())
    return float(xyz[j, 0]), float(xyz[j, 1]), float(xyz[j, 2])


# --------------------------------------------------------------------------- build

def build_replay(plain_dem: Path, p) -> Replay:
    """Read the sampled ticks from `plain_dem` and build the quantized per-round frames."""
    t: dict[str, float] = {}
    t0 = time.perf_counter()
    step = max(1, p.tickrate // REPLAY_HZ)
    windows = _round_windows(p)
    sampled = {rn: np.arange(lo, hi + 1, step, dtype="int64") for rn, lo, hi in windows}
    all_ticks = sorted({int(x) for arr in sampled.values() for x in arr})

    parser = DemoParser(str(plain_dem))
    raw = pd.DataFrame(parser.parse_ticks(TICK_PROPS, ticks=all_ticks))
    events = _bomb_events(parser)
    start_states = _bomb_entity_states(plain_dem, p, sampled)
    t["read"] = time.perf_counter() - t0

    index = {str(s): i for i, s in enumerate(p.players["steam_id"])}
    names = {str(s): (None if pd.isna(n) else str(n)) for s, n in zip(p.players["steam_id"], p.players["name"])}
    raw["steam_id"] = raw["steamid"].astype("string").astype(str)
    raw = raw[raw["steamid"].notna() & raw["steam_id"].isin(index)].copy()
    if raw.empty:
        raise ValueError(f"{plain_dem.name}: no replay tick rows")
    raw["player"] = raw["steam_id"].map(index).astype("int8")
    round_of = pd.Series(np.nan, index=raw.index, dtype="float64")
    for rn, lo, hi in windows:
        round_of[(raw["tick"] >= lo) & (raw["tick"] <= hi)] = rn
    raw = raw[round_of.notna()].copy()
    raw["round_no"] = round_of[raw.index].astype(int)
    raw = raw.sort_values(["round_no", "tick", "player"], kind="mergesort").reset_index(drop=True)

    # ---- bomb path (+ the has_bomb flag of whoever carries it)
    t1 = time.perf_counter()
    raw_pos = _positions(raw)
    bomb_rows: list[dict] = []
    carried: set[tuple[int, int, int]] = set()  # (round_no, tick, player)
    for rn, lo, hi in windows:
        evs = [(int(e.tick), e.kind, e.steam_id)
               for e in events[(events["tick"] >= lo) & (events["tick"] <= hi)].itertuples(index=False)]
        # r2: where the C4 entity is at the first sampled tick (awpy). Falling back to r1's
        # guess — if the first in-window event is a drop / beginplant, that player carried it —
        # only when the entity state is unavailable (awpy missing / unreadable).
        start_state = start_states.get(rn, {})
        if start_state:
            carrier = index.get(start_state["carrier"]) if "carrier" in start_state else None
            ground = start_state.get("ground")
        else:
            carrier = (index.get(str(evs[0][2]))
                       if evs and evs[0][1] in ("dropped", "beginplant") and evs[0][2] else None)
            ground = None
        planted = None
        ei = 0
        for tick in (int(x) for x in sampled[rn]):
            while ei < len(evs) and evs[ei][0] <= tick:
                etick, kind, sid = evs[ei]
                pi = index.get(str(sid)) if sid else None
                if kind == "pickup":
                    carrier, ground = pi, None
                elif kind == "dropped":
                    ground = _nearest(raw_pos, rn, pi, etick) if pi is not None else None
                    carrier = None
                elif kind == "beginplant":
                    carrier, ground = pi, None
                elif kind == "planted":
                    planted = _nearest(raw_pos, rn, pi, etick) if pi is not None else None
                    carrier, ground = None, None
                ei += 1
            if planted is not None:
                x, y, z, who, kind_code = *planted, -1, BOMB_PLANTED
            elif carrier is not None:
                pos = _nearest(raw_pos, rn, carrier, tick)
                if pos is None:
                    continue
                x, y, z, who, kind_code = *pos, carrier, BOMB_CARRIED
                carried.add((rn, tick, carrier))
            elif ground is not None:
                x, y, z, who, kind_code = *ground, -1, BOMB_DROPPED
            else:
                continue
            bomb_rows.append({"round_no": rn, "tick": tick, "x": x, "y": y, "z": z,
                              "carrier": who, "kind": kind_code})
    t["bomb"] = time.perf_counter() - t1

    # ---- quantize the player frames
    t1 = time.perf_counter()
    scale = _xyz_scale(raw)
    weapons = sorted({str(w).lower() for w in raw["active_weapon_name"].dropna()})
    weapon_id = {w: i + 1 for i, w in enumerate(weapons)}
    blind = _blind_pairs(p, sampled)
    blind_mask = np.fromiter(((int(a), b) in blind for a, b in zip(raw["tick"], raw["steam_id"])),
                             dtype=bool, count=len(raw))
    flags = (np.where(raw["ducking"].fillna(False).astype(bool), FLAG_BITS["ducking"], 0)
             | np.where(raw["is_scoped"].fillna(False).astype(bool), FLAG_BITS["scoped"], 0)
             | np.where(raw["is_defusing"].fillna(False).astype(bool), FLAG_BITS["defusing"], 0)
             | np.where(blind_mask, FLAG_BITS["blind"], 0)
             | np.where(raw["has_helmet"].fillna(False).astype(bool), FLAG_BITS["helmet"], 0)
             | np.where(raw["has_defuser"].fillna(False).astype(bool), FLAG_BITS["defuser"], 0)
             | np.where(raw["is_airborne"].fillna(False).astype(bool), FLAG_BITS["airborne"], 0)
             | np.where(raw["spotted"].fillna(False).astype(bool), FLAG_BITS["spotted"], 0)
             | np.where(np.fromiter(((int(r), int(tk), int(pi)) in carried
                                     for r, tk, pi in zip(raw["round_no"], raw["tick"], raw["player"])),
                                    dtype=bool, count=len(raw)), FLAG_BITS["has_bomb"], 0))
    # utility carried, from the inventory list (display names)
    utility = {kind: np.fromiter(
        (sum(1 for item in (inv if isinstance(inv, list) else [])
             if str(item).lower() in names) for inv in raw["inventory"]),
        dtype="int64", count=len(raw)) for kind, names in UTILITY_ITEMS.items()}
    # who sees whom at this frame, as a bit per player index (approximate_spotted_by = the game's
    # spotted mask, the exact prop our demoparser2 exposes; spotted is its "anyone" boolean)
    spotted_by = np.fromiter(
        (sum(1 << index[str(sid)] for sid in (seen if isinstance(seen, list) else [])
             if str(sid) in index and index[str(sid)] < 15) for seen in raw["approximate_spotted_by"]),
        dtype="int64", count=len(raw))

    frame = pd.DataFrame({
        "round_no": raw["round_no"].to_numpy("int64"),
        "tick": raw["tick"].to_numpy("int64"),
        "player": raw["player"].to_numpy("int8"),
        "x": _quantize(raw["X"], scale, "int16", -32767, 32767, "x"),
        "y": _quantize(raw["Y"], scale, "int16", -32767, 32767, "y"),
        "z": _quantize(raw["Z"], scale, "int16", -32767, 32767, "z"),
        "yaw": _quantize(_norm_yaw(raw["yaw"]), _YAW_SCALE, "int16", -18000, 18000, "yaw"),
        "pitch": _quantize(raw["pitch"].fillna(0), 1.0, "int8", -90, 90, "pitch", clip=True),
        "hp": _quantize(raw["health"].fillna(0), 1.0, "int8", 0, 127, "hp", clip=True),
        "armor": _quantize(raw["armor_value"].fillna(0), 1.0, "int8", 0, 127, "armor", clip=True),
        "weapon": raw["active_weapon_name"].astype("string").str.lower().map(weapon_id)
        .fillna(0).astype("int8"),
        "alive": raw["is_alive"].fillna(False).astype(bool).astype("int8"),
        "flags": flags.astype("int16"),
        "money": _quantize(raw["balance"].fillna(0), 1.0, "int16", 0, 32000, "money", clip=True),
        "flash": _quantize(utility["flash"], 1.0, "int8", 0, 20, "flash", clip=True),
        "smoke": _quantize(utility["smoke"], 1.0, "int8", 0, 20, "smoke", clip=True),
        "he": _quantize(utility["he"], 1.0, "int8", 0, 20, "he", clip=True),
        "molly": _quantize(utility["molly"], 1.0, "int8", 0, 20, "molly", clip=True),
        "spotted_by": _quantize(spotted_by, 1.0, "int16", 0, 32000, "spotted_by", clip=True),
        "place": raw["last_place_name"].fillna("").astype(str),
    })
    rounds = {rn: frame[frame["round_no"] == rn].drop(columns="round_no")
              .astype(_ROUND_DTYPES).reset_index(drop=True)
              for rn, _, _ in windows}
    t["quantize"] = time.perf_counter() - t1

    # ---- quantize the bomb path with the same scale
    bomb = pd.DataFrame(bomb_rows, columns=BOMB_COLUMNS)
    if not bomb.empty:
        bomb["x"] = _quantize(bomb["x"], scale, "int16", -32767, 32767, "bomb x")
        bomb["y"] = _quantize(bomb["y"], scale, "int16", -32767, 32767, "bomb y")
        bomb["z"] = _quantize(bomb["z"], scale, "int16", -32767, 32767, "bomb z")
        bomb = bomb.astype({"round_no": "int32", "tick": "int32", "carrier": "int8", "kind": "int8"})

    meta = {
        "format": 1,
        "replay_version": REPLAY_VERSION,
        "hz": REPLAY_HZ,
        "tickrate": int(p.tickrate),
        "step_ticks": step,
        "window_s": WINDOW_SECONDS,
        "scale_xyz": scale,
        "yaw_scale": _YAW_SCALE,
        "pitch_scale": 1.0,
        "hp_scale": 1.0,
        "armor_scale": 1.0,
        "flags": dict(FLAG_BITS),
        "bomb_kinds": {"0": "dropped", "1": "carried", "2": "planted"},
        # where the round-start bomb state came from: the C4 entity (awpy) or, as a fallback,
        # the first in-window game event
        "bomb_start_source": "awpy-entity" if start_states else "first-event",
        "bomb_start_rounds": sorted(start_states),
        "columns": ROUND_COLUMNS,
        "players": [{"index": i, "steam_id": sid, "name": names.get(sid)}
                    for sid, i in sorted(index.items(), key=lambda kv: kv[1])],
        "weapons": [{"id": 0, "name": None}] + [{"id": i, "name": w} for w, i in weapon_id.items()],
        "rounds": [{"round_no": rn, "file": f"round_{rn:02d}.parquet",
                    "first_tick": int(sampled[rn][0]), "last_tick": int(sampled[rn][-1]),
                    "samples": int(len(sampled[rn])), "rows": int(len(rounds[rn]))}
                   for rn, _, _ in windows],
        "bomb_file": "bomb.parquet",
    }
    return Replay(meta=meta, rounds=rounds, bomb=bomb, timings=t)


# --------------------------------------------------------------------------- io

def write_replay(out: Path, replay: Replay) -> dict:
    """Write `replay/{version}/` under a bundle dir -> manifest layer dict."""
    d = Path(out) / "replay" / REPLAY_VERSION
    d.mkdir(parents=True, exist_ok=True)
    files = {}
    for rn, df in replay.rounds.items():
        name = f"round_{rn:02d}.parquet"
        df.to_parquet(d / name, index=False, compression="zstd")
        files[name] = _file_info(d / name, len(df))
    replay.bomb.to_parquet(d / replay.meta["bomb_file"], index=False, compression="zstd")
    files[replay.meta["bomb_file"]] = _file_info(d / replay.meta["bomb_file"], len(replay.bomb))
    meta = replay.meta | {"files": {k: {"rows": v["rows"], "bytes": v["bytes"]} for k, v in files.items()}}
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    files["meta.json"] = _file_info(d / "meta.json", 1)
    return {"prefix": f"replay/{REPLAY_VERSION}", "files": files}


def read_replay(bundle_dir: str | Path) -> dict:
    """-> {"meta", "rounds": {round_no: frame}, "bomb"}; {} when the bundle has no replay."""
    root = Path(bundle_dir)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    layer = manifest.get("layers", {}).get("replay")
    if not layer:
        return {}
    d = root / layer["prefix"]
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    rounds = {int(r["round_no"]): pd.read_parquet(d / r["file"]) for r in meta["rounds"]}
    bomb = (pd.read_parquet(d / meta["bomb_file"]) if meta.get("bomb_file")
            else pd.DataFrame(columns=BOMB_COLUMNS))
    return {"meta": meta, "rounds": rounds, "bomb": bomb}

