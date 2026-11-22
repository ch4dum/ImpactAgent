"""Team-level analysis from the 8 Hz replay (next-phase §D1–D5, docs/design/team-analysis.md).

Deterministic: no LLM, no heuristic score. Every statement comes with the rounds and the second
inside the round, so the page can open the replay at that moment.

- **zone control** (§D1): the alive players are placed in a zone (nearest callout centroid, learned
  from the kill / damage positions of this map) every 0.25 s; a 5 s bucket belongs to the team
  with more players in that zone. A "loss" is a zone that belonged to us and then to them.
- **entries** (§D2): the first contact of the round (earliest enemy damage) and where it happened.
- **commitment** (§D3): after the first contact, the seconds until three players of a team are at
  least `COMMIT_UNITS` from where they stood then — the reactive rotation, ours vs theirs.
- **patterns** (§D4–D5): the T site each side hits (3+ players within 13 m of the site, or the
  plant), the utility landing spots repeated in 3+ rounds, and each player's CT hold spot at
  second 15 repeated in 3+ rounds — for the analysed team (`ours`) and the opponent (`theirs`).

Players the API cannot label (a redacted player without a recorded pseudonym) are left out of the
positions: their zone would have to be guessed, and a wrong team is worse than a missing player.
"""

from __future__ import annotations

import math
from collections import defaultdict
from statistics import median
from typing import Any

import pandas as pd

BUCKET_S = 5.0             # control is measured in 5 s windows
SAMPLE_EVERY = 2           # 8 Hz frames -> 4 Hz is plenty for zone membership
ZONE_MAX_UNITS = 1400.0    # a position further than this from every callout is unnamed (~27 m)
COMMIT_UNITS = 700.0       # a player counts as committed when 13 m from where they stood
MIN_COMMIT_PLAYERS = 3
UNIT_M = 0.01905

# §D4-D5 (their patterns / ours)
SITE_HIT_PLAYERS = 3       # a T round is a hit on a site when 3 players are within 13 m of it
SITE_HIT_UNITS = 700.0     # ...measured from the site centroid (executes spread over the site)
CT_HOLD_SECOND = 15.0      # the hold spot is sampled at second 15 after freeze end
PATTERN_MIN_ROUNDS = 3     # a "repeated" spot needs this many distinct rounds
PATTERN_CLUSTER_UNITS = 300.0   # ~6 m: the same corner, not merely the same zone
UTILITY_TYPES = {"smoke", "molotov", "he"}   # flashes are too noisy for a "same spot" claim
PATTERN_LIMIT = 6          # top spots per team


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def _zones_from_events(kills: pd.DataFrame | None, damages: pd.DataFrame | None) -> dict[str, dict]:
    """Callout name -> centroid + how many event positions back it (our own zone map)."""
    points: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for frame, cols in ((kills, (("attacker_x", "attacker_y", "attacker_place"),
                                 ("victim_x", "victim_y", "victim_place"))),
                        (damages, (("attacker_x", "attacker_y", "attacker_place"),
                                   ("victim_x", "victim_y", "victim_place")))):
        if frame is None or not len(frame):
            continue
        for x_col, y_col, place_col in cols:
            if not {x_col, y_col, place_col} <= set(frame.columns):
                continue
            for x, y, place in zip(frame[x_col], frame[y_col], frame[place_col]):
                if place is None or pd.isna(place) or _num(x) is None or _num(y) is None:
                    continue
                points[str(place)].append((float(x), float(y)))
    out = {}
    for name, rows in points.items():
        if len(rows) < 2:
            continue
        out[name] = {"x": round(sum(x for x, _ in rows) / len(rows), 1),
                     "y": round(sum(y for _, y in rows) / len(rows), 1),
                     "count": len(rows)}
    return out


def zone_at(zones: dict[str, dict], x: float, y: float) -> str | None:
    """The nearest callout within `ZONE_MAX_UNITS`, else None (never a guess)."""
    best, best_distance = None, ZONE_MAX_UNITS
    for name, zone in zones.items():
        distance = math.hypot(float(zone["x"]) - x, float(zone["y"]) - y)
        if distance <= best_distance:
            best, best_distance = name, distance
    return best


def _tracks(frame: pd.DataFrame, meta: dict, label_of: dict[str, str],
            team_of: dict[str, str], zones: dict[str, dict]) -> dict[int, dict[str, tuple[str, str, float, float]]]:
    """-> tick -> label -> (team, zone, x, y) for players alive at that sampled tick."""
    scale = float(meta.get("scale_xyz") or 1.0)
    step = max(1, int(meta.get("step_ticks") or 1))
    by_index = {int(p["index"]): label_of.get(str(p.get("steam_id")))
                for p in (meta.get("players") or [])}
    out: dict[int, dict[str, tuple[str, str, float, float]]] = defaultdict(dict)
    for row in frame.to_dict(orient="records"):
        if int(row.get("alive") or 0) != 1:
            continue
        tick = int(row["tick"])
        if (tick // step) % SAMPLE_EVERY != 0:      # 8 Hz -> 4 Hz: zone membership is slow
            continue
        label = by_index.get(int(row["player"]))
        team = team_of.get(label) if label else None
        if not label or not team:
            continue
        x, y = float(row["x"]) * scale, float(row["y"]) * scale
        if abs(x) < 1e-6 and abs(y) < 1e-6:
            continue                      # not spawned yet: not a position
        zone = zone_at(zones, x, y)
        if zone is None:
            continue
        out[int(row["tick"])][label] = (team, zone, x, y)
    return dict(out)


def _bucket_owners(tracks: dict[int, dict], freeze_end: float,
                   tickrate: float) -> dict[int, dict[str, str]]:
    """5 s bucket -> {zone: team} for the last sampled tick of the bucket (ties are left out)."""
    last_sample: dict[int, int] = {}
    for tick in sorted(tracks):
        second = (tick - freeze_end) / tickrate
        if second < 0:
            continue
        last_sample[int(second // BUCKET_S) * int(BUCKET_S)] = tick
    owners: dict[int, dict[str, str]] = {}
    for bucket in sorted(last_sample):
        counts: dict[str, dict[str, int]] = defaultdict(lambda: {"a": 0, "b": 0})
        for _label, (side_team, zone, _x, _y) in tracks[last_sample[bucket]].items():
            counts[zone]["a" if side_team == "a" else "b"] += 1
        owners[bucket] = {zone: ("a" if value["a"] > value["b"] else "b")
                          for zone, value in counts.items() if value["a"] != value["b"]}
    return owners


def zone_owners(tracks: dict[int, dict], freeze_end: float,
                tickrate: float) -> list[dict]:
    """The replay overlay (§C): every 5 s bucket and which team held each callout in it."""
    owners = _bucket_owners(tracks, freeze_end, tickrate)
    return [{"second": bucket, "owners": owners[bucket]} for bucket in sorted(owners)]


def _control(tracks: dict[int, dict], freeze_end: float, tickrate: float,
             team: str) -> tuple[list[dict], dict[str, int]]:
    """5 s buckets of zone control + the first loss of every zone (round level).

    A bucket takes the state of its last sampled tick (one state per 5 s, not an average), and a
    zone belongs to the team with more alive players there; a tie is not a state at all.
    """
    owners = _bucket_owners(tracks, freeze_end, tickrate)
    timeline: list[dict] = []
    losses: dict[str, int] = {}
    seen: set[str] = set()
    buckets = sorted(owners)
    for i, bucket in enumerate(buckets):
        previous_owner = owners[buckets[i - 1]] if i else {}
        for zone, owner in owners[bucket].items():
            if zone in seen or previous_owner.get(zone) != team or owner == team:
                continue
            # a sustained loss: the zone is still theirs one bucket (5 s) later; a flip that is
            # already back in the next bucket was a skirmish, not losing the zone
            later = owners[buckets[i + 1]].get(zone) if i + 1 < len(buckets) else None
            if later == owner:
                losses[zone] = bucket
                timeline.append({"zone": zone, "second": bucket})
                seen.add(zone)
    return timeline, losses


def build_zone_overlay(*, replay: dict, rounds: list[dict], players: list[dict],
                       label_of: dict[str, str], round_no: int,
                       kills: pd.DataFrame | None = None,
                       damages: pd.DataFrame | None = None) -> dict:
    """`zones` block of one `/replay/{round}` response: callouts + their 5 s control buckets.

    Same zone map / membership rules as §D1, but for BOTH teams and without the loss logic: the
    replay toggle only needs "who holds what, when". Coordinates are game units, the same space as
    the kill / smoke positions in the replay payload.
    """
    meta = replay.get("meta") or {}
    frame = (replay.get("rounds") or {}).get(int(round_no))
    start = next((_num(r.get("freeze_end_tick")) for r in rounds
                  if int(r.get("round_no", -1)) == int(round_no)), None)
    tickrate = float(meta.get("tickrate") or 64) or 64.0
    if frame is None or start is None:
        return {"bucket_s": BUCKET_S, "zones": [], "buckets": []}
    team_of = {label_of.get(str(p.get("steam_id"))): p.get("team")
               for p in players if label_of.get(str(p.get("steam_id")))}
    zones = _zones_from_events(kills, damages)
    tracks = _tracks(frame, meta, label_of, team_of, zones)
    return {
        "bucket_s": BUCKET_S,
        "zones": [{"name": name, "x": zone["x"], "y": zone["y"]}
                  for name, zone in sorted(zones.items(), key=lambda kv: -kv[1]["count"])],
        "buckets": zone_owners(tracks, start, tickrate),
    }


def _first_contact(round_no: int, kills: pd.DataFrame | None, damages: pd.DataFrame | None,
                   freeze_end: float, tickrate: float, our_side: str,
                   zones: dict[str, dict]) -> dict | None:
    """Earliest enemy-to-enemy damage / kill of the round -> tick, second, zone, position.

    `enemy_attacked` is true when the opponent was the attacker of that contact (their push);
    the position is then the attacker's one, otherwise the victim's.
    """
    candidates = []
    if damages is not None and len(damages):
        df = damages[(damages["round_no"] == round_no) & (~damages["is_team"].astype(bool))]
        for row in df.to_dict(orient="records"):
            if row.get("attacker_side") is None or row.get("victim_side") is None:
                continue
            if str(row["attacker_side"]) == str(row["victim_side"]):
                continue
            candidates.append(row)
    if not candidates and kills is not None and len(kills):
        df = kills[(kills["round_no"] == round_no)
                   & ~kills.get("is_team_kill", pd.Series(False, index=kills.index)).astype(bool)
                   & ~kills.get("is_suicide", pd.Series(False, index=kills.index)).astype(bool)]
        candidates = df.to_dict(orient="records")
    if not candidates:
        return None
    row = min(candidates, key=lambda item: int(item["tick"]))
    enemy_attacked = str(row.get("attacker_side")) != str(our_side)
    if enemy_attacked and _num(row.get("attacker_x")) is not None:
        x, y, place = float(row["attacker_x"]), float(row["attacker_y"]), row.get("attacker_place")
    else:
        x, y = _num(row.get("victim_x")), _num(row.get("victim_y"))
        place = row.get("victim_place")
        if x is None or y is None:
            return None
    zone = str(place) if place is not None and not pd.isna(place) else None
    if zone not in zones:
        # the event's place name may be a callout we could not confirm (fewer than two points);
        # fall back to the same nearest-centroid rule the positions use
        zone = zone_at(zones, x, y)
    return {"tick": int(row["tick"]), "second": round((int(row["tick"]) - freeze_end) / tickrate, 1),
            "zone": zone, "x": x, "y": y, "enemy_attacked": enemy_attacked}


def _commit_seconds(tracks: dict[int, dict], tick: int, team: str) -> float | None:
    """Seconds until three players of `team` are >= COMMIT_UNITS from where they stood at `tick`."""
    base = min((t for t in tracks if t >= tick), default=None)
    if base is None:
        base = max((t for t in tracks if t <= tick), default=None)
    if base is None:
        return None
    start = tracks.get(base)
    if not start:
        return None
    mine = {label: (x, y) for label, (side, _zone, x, y) in start.items() if side == team}
    if len(mine) < MIN_COMMIT_PLAYERS:
        return None
    for later in sorted(t for t in tracks if t > base):
        frame = tracks[later]
        committed = 0
        for label, (x0, y0) in mine.items():
            entry = frame.get(label)
            if entry is None:
                continue
            if math.hypot(entry[2] - x0, entry[3] - y0) >= COMMIT_UNITS:
                committed += 1
        if committed >= MIN_COMMIT_PLAYERS:
            return later - base
    return None


def _deaths_by_zone(kills: pd.DataFrame | None, team_of: dict[str, str], label_of: dict[str, str],
                    team: str, freeze_end_of: dict[int, float], tickrate: float) -> list[dict]:
    if kills is None or not len(kills):
        return []
    out = []
    for row in kills.to_dict(orient="records"):
        if bool(row.get("post_match")) or bool(row.get("is_team_kill")) or bool(row.get("is_suicide")):
            continue
        victim = label_of.get(str(row.get("victim_id")))
        if victim is None or team_of.get(victim) != team:
            continue
        x, y = _num(row.get("victim_x")), _num(row.get("victim_y"))
        if x is None or y is None:
            continue
        start = freeze_end_of.get(int(row["round_no"]))
        place = row.get("victim_place")
        out.append({"round_no": int(row["round_no"]), "x": round(x, 1), "y": round(y, 1),
                    "zone": None if place is None or pd.isna(place) else str(place),
                    "second": None if start is None else round((int(row["tick"]) - start) / tickrate, 1)})
    return out


def _site_name(zone: str) -> str:
    return "A" if zone.endswith("A") else "B"


def _site_hit(tracks: dict[int, dict], freeze_end: float, tickrate: float,
              side_team: str, zones: dict[str, dict]) -> dict | None:
    """A T round lands on a site when 3+ alive players are within 13 m of the site centroid."""
    sites = {name: zones[name] for name in ("BombsiteA", "BombsiteB") if name in zones}
    if not sites:
        return None
    last_sample: dict[int, int] = {}
    for tick in sorted(tracks):
        second = (tick - freeze_end) / tickrate
        if second < 0:
            continue
        last_sample[int(second // BUCKET_S) * int(BUCKET_S)] = tick
    for bucket in sorted(last_sample):
        frame = tracks[last_sample[bucket]]
        counts = {name: 0 for name in sites}
        for _label, (team, _zone, x, y) in frame.items():
            if team != side_team:
                continue
            for name, centroid in sites.items():
                if math.hypot(centroid["x"] - x, centroid["y"] - y) <= SITE_HIT_UNITS:
                    counts[name] += 1
        reached = {name: count for name, count in counts.items() if count >= SITE_HIT_PLAYERS}
        if reached:
            # the FIRST bucket that reaches 3 (the earliest second); if both sites reach it in
            # the same bucket, the one with more players, then A before B
            name = max(reached, key=lambda site: (reached[site], -list(sites).index(site)))
            return {"site": _site_name(name), "second": bucket, "players": reached[name]}
    return None


def _ct_hold_points(tracks: dict[int, dict], freeze_end: float, tickrate: float,
                    side_team: str) -> list[tuple[str, str, float, float]]:
    """(label, zone, x, y) of the CT side's players at second 15 (nearest 8 Hz sample)."""
    target = freeze_end + CT_HOLD_SECOND * tickrate
    near = [tick for tick in tracks if abs(tick - target) <= tickrate * 2]
    if not near:
        return []
    tick = min(near, key=lambda value: abs(value - target))
    return [(label, zone, x, y) for label, (team, zone, x, y) in tracks[tick].items()
            if team == side_team]


def _clusters(points: list[dict], threshold: float) -> list[dict]:
    """Greedy position clusters anchored on the first point (no drift across a long chain)."""
    out: list[dict] = []
    ordered = sorted(points, key=lambda p: (p["round_no"], p.get("second") or 0.0, p["x"], p["y"]))
    for point in ordered:
        for cluster in out:
            if math.hypot(cluster["x"] - point["x"], cluster["y"] - point["y"]) <= threshold:
                cluster["n"] += 1
                cluster["members"].append(point)
                break
        else:
            out.append({"x": point["x"], "y": point["y"], "n": 1, "members": [point]})
    return out


def _site_summary(hits: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for hit in hits:
        groups[hit["site"]].append(hit)
    out = []
    for site, rows in groups.items():
        seconds = [hit["second"] for hit in rows if hit["second"] is not None]
        players = [hit["players"] for hit in rows if hit.get("players") is not None]
        out.append({
            "site": site, "rounds": len(rows),
            "second": int(median(seconds)) if seconds else None,
            "players": int(median(players)) if players else None,
            "refs": sorted(({"round_no": hit["round_no"], "second": hit["second"]}
                            for hit in rows), key=lambda ref: (ref["round_no"], ref["second"] or 0)),
        })
    return sorted(out, key=lambda row: (-row["rounds"], row["site"]))


def _utility_points(detonations: pd.DataFrame | None, *, team_of: dict[str, str],
                    label_of: dict[str, str], starts: dict[int, float], tickrate: float,
                    side_team: str) -> list[dict]:
    """Utility detonations of one team, with their round and second (the landing position)."""
    if detonations is None or not len(detonations):
        return []
    points = []
    for row in detonations.to_dict(orient="records"):
        kind = str(row.get("type") or "")
        if kind not in UTILITY_TYPES:
            continue
        label = label_of.get(str(row.get("thrower_id")))
        if label is None or team_of.get(label) != side_team:
            continue
        round_no = int(row.get("round_no") or 0)
        start = starts.get(round_no)
        if start is None:
            continue
        x, y, tick = _num(row.get("x")), _num(row.get("y")), _num(row.get("tick"))
        if x is None or y is None or tick is None:
            continue
        points.append({"x": x, "y": y, "round_no": round_no, "type": kind,
                       "second": round((tick - start) / tickrate, 1)})
    return points


def _utility_summary(points: list[dict], zones: dict[str, dict]) -> list[dict]:
    by_type: dict[str, list[dict]] = defaultdict(list)
    for point in points:
        by_type[point["type"]].append(point)
    out = []
    for kind, rows in by_type.items():
        for cluster in _clusters(rows, PATTERN_CLUSTER_UNITS):
            seconds_by_round: dict[int, list[float]] = defaultdict(list)
            for member in cluster["members"]:
                seconds_by_round[member["round_no"]].append(member["second"])
            if len(seconds_by_round) < PATTERN_MIN_ROUNDS:
                continue
            out.append({
                "type": kind, "zone": zone_at(zones, cluster["x"], cluster["y"]),
                "x": round(cluster["x"], 1), "y": round(cluster["y"], 1),
                "rounds": len(seconds_by_round),
                "refs": [{"round_no": round_no, "second": min(seconds)}
                         for round_no, seconds in sorted(seconds_by_round.items())],
            })
    return sorted(out, key=lambda row: (-row["rounds"], row["type"]))[:PATTERN_LIMIT]


def _hold_summary(points: list[dict], zones: dict[str, dict],
                  name_of: dict[str, str] | None = None) -> list[dict]:
    by_label: dict[str, list[dict]] = defaultdict(list)
    for point in points:
        by_label[str(point["label"])].append(point)
    out = []
    for label, rows in by_label.items():
        for cluster in _clusters(rows, PATTERN_CLUSTER_UNITS):
            rounds = sorted({member["round_no"] for member in cluster["members"]})
            if len(rounds) < PATTERN_MIN_ROUNDS:
                continue
            zone = zone_at(zones, cluster["x"], cluster["y"])
            if zone is None:
                continue
            out.append({
                "label": label, "name": (name_of or {}).get(label),
                "zone": zone, "x": round(cluster["x"], 1),
                "y": round(cluster["y"], 1), "rounds": len(rounds),
                "refs": [{"round_no": round_no, "second": int(CT_HOLD_SECOND)}
                         for round_no in rounds],
            })
    return sorted(out, key=lambda row: (-row["rounds"], row["label"]))[:PATTERN_LIMIT]


def build_team_analysis(*, replay: dict, rounds: list[dict], players: list[dict],
                        label_of: dict[str, str], team: str, round_ticks: pd.DataFrame | None = None,
                        kills: pd.DataFrame | None = None,
                        damages: pd.DataFrame | None = None,
                        detonations: pd.DataFrame | None = None) -> dict:
    """The `/matches/{id}/team` body (see the module docstring)."""
    meta = replay.get("meta") or {}
    frames = replay.get("rounds") or {}
    tickrate = float(meta.get("tickrate") or 64) or 64.0
    team_of = {label_of.get(str(p.get("steam_id"))): p.get("team")
               for p in players if label_of.get(str(p.get("steam_id")))}
    name_of = {label_of.get(str(p.get("steam_id"))): (None if p.get("redacted") else p.get("name"))
               for p in players if label_of.get(str(p.get("steam_id")))}
    zones = _zones_from_events(kills, damages)
    opponent = "b" if team == "a" else "a"
    starts: dict[int, float] = {}
    if round_ticks is not None and "freeze_end_tick" in round_ticks.columns:
        starts = {int(r["round_no"]): float(r["freeze_end_tick"])
                  for r in round_ticks.to_dict(orient="records")
                  if _num(r.get("freeze_end_tick")) is not None}
    for r in rounds:              # a payload that already carries the ticks wins
        if _num(r.get("freeze_end_tick")) is not None:
            starts[int(r["round_no"])] = float(r["freeze_end_tick"])
    side_of = {}
    for r in rounds:
        ct_team = r.get("ct_team")
        # no guessed side: an unknown ct_team would flip "enemy attacked" and the side split
        side_of[int(r["round_no"])] = None if ct_team is None else (
            "CT" if str(ct_team) == team else "T")

    zone_losses: list[dict] = []
    entries: list[dict] = []
    commit_pairs: list[tuple[float, float]] = []
    commit_rounds: list[int] = []
    seconds_by_round: dict[int, float] = {}
    zone_by_round: dict[int, str | None] = {}
    per_round: list[dict] = []
    # §D4-D5: the T hits and the CT hold spots are collected inside the same round loop
    t_hits: dict[str, list[dict]] = {team: [], opponent: []}
    hold_points: dict[str, list[dict]] = {team: [], opponent: []}
    analysed_t_rounds: dict[str, int] = {team: 0, opponent: 0}
    for r in rounds:
        round_no = int(r["round_no"])
        frame = frames.get(round_no)
        start = starts.get(round_no)
        if frame is None or start is None or side_of.get(round_no) is None:
            continue
        tracks = _tracks(frame, meta, label_of, team_of, zones)
        if side_of.get(round_no) == "T":
            analysed_t_rounds[team] += 1
        else:
            analysed_t_rounds[opponent] += 1
        timeline, losses = _control(tracks, start, tickrate, team)
        for zone, bucket in losses.items():
            zone_losses.append({"round_no": round_no, "zone": zone, "second": bucket,
                                "side": side_of.get(round_no)})
        contact = _first_contact(round_no, kills, damages, start, tickrate,
                                 side_of.get(round_no) or "CT", zones)
        if contact is not None:
            entries.append({"round_no": round_no, "zone": contact["zone"],
                            "second": contact["second"], "x": contact["x"], "y": contact["y"],
                            "side": side_of.get(round_no),
                            "enemy_attacked": contact["enemy_attacked"]})
            mine = _commit_seconds(tracks, contact["tick"], team)
            theirs = _commit_seconds(tracks, contact["tick"], opponent)
            if mine is not None and theirs is not None:
                commit_pairs.append((mine / tickrate, theirs / tickrate))
                commit_rounds.append(round_no)
                seconds_by_round[round_no] = contact["second"]
                zone_by_round[round_no] = contact["zone"]
        # §D4: on T, which site the team hit and with how many players; a plant is a hit even
        # when the 3-player cluster was never sampled. On CT, where each player stood at 15 s.
        team_side = side_of.get(round_no)
        for side_team in (team, opponent):
            side = team_side if side_team == team else ("T" if team_side == "CT" else "CT")
            if side == "T":
                hit = _site_hit(tracks, start, tickrate, side_team, zones)
                if hit is None and r.get("plant_site") in ("A", "B"):
                    plant_tick = _num(r.get("plant_tick"))
                    hit = {"site": str(r["plant_site"]), "players": None,
                           "second": None if plant_tick is None
                           else round((plant_tick - start) / tickrate, 1)}
                if hit:
                    t_hits[side_team].append({"round_no": round_no, **hit})
            else:
                for label, zone, x, y in _ct_hold_points(tracks, start, tickrate, side_team):
                    if zone:
                        hold_points[side_team].append({"round_no": round_no, "label": label,
                                                       "zone": zone, "x": x, "y": y})
        per_round.append({"round_no": round_no, "side": side_of.get(round_no),
                          "lost_zones": [{"zone": z, "second": s} for z, s in losses.items()]})

    items = []
    total = len(rounds) or 1
    deaths = _deaths_by_zone(kills, team_of, label_of, team, starts, tickrate)
    # §D1 (a): where this team dies — the most stable signal of a zone that is not held
    by_death_zone: dict[str, list[dict]] = defaultdict(list)
    for death in deaths:
        if death["zone"]:
            by_death_zone[str(death["zone"])].append(death)
    if by_death_zone:
        zone, rows = max(by_death_zone.items(), key=lambda kv: len(kv[1]))
        if len(rows) >= 4:
            seconds = [death["second"] for death in rows if death["second"] is not None]
            items.append({
                "id": "zone_deaths", "kind": "control",
                "sentence": (f"{len(rows)} of our {len(deaths)} deaths happened at {zone}"
                             + (f", around second {int(median(seconds))}." if seconds else ".")),
                "value": str(len(rows)), "value_label": f"deaths at {zone}", "zone": zone,
                "rounds": [{"round_no": death["round_no"], "second": death["second"], "zone": zone}
                           for death in sorted(rows, key=lambda x: x["round_no"])],
            })
    # §D1 (b) zone control losses
    by_zone: dict[str, list[dict]] = defaultdict(list)
    for loss in zone_losses:
        by_zone[str(loss["zone"])].append(loss)
    if by_zone:
        zone, rows = max(by_zone.items(), key=lambda kv: len(kv[1]))
        seconds = sorted(loss["second"] for loss in rows)
        sides = defaultdict(int)
        for loss in rows:
            sides[str(loss["side"])] += 1
        worst_side = max(sides, key=lambda s: sides[s]) if sides else None
        items.append({
            "id": "zone_lost", "kind": "control",
            "sentence": (f"We lost control of {zone} in {len(rows)} of {total} rounds, around second "
                         f"{int(median(seconds))}" + (f", mostly on {worst_side}." if worst_side else ".")),
            "value": str(len(rows)), "value_label": f"rounds lost {zone}",
            "side": worst_side, "zone": zone,
            "rounds": [{"round_no": loss["round_no"], "second": loss["second"], "zone": zone}
                       for loss in sorted(rows, key=lambda x: x["round_no"])],
        })
    # §D2 entries: their pushes (the enemy was the attacker of the first contact)
    pushes = [entry for entry in entries if entry.get("enemy_attacked") and entry.get("zone")]
    by_entry: dict[str, list[dict]] = defaultdict(list)
    for entry in (pushes or [e for e in entries if e.get("zone")]):
        by_entry[str(entry["zone"])].append(entry)
    if by_entry:
        zone, rows = max(by_entry.items(), key=lambda kv: len(kv[1]))
        seconds = sorted(entry["second"] for entry in rows)
        verb = "The opponent entered" if pushes else "First contact came at"
        items.append({
            "id": "enemy_entry", "kind": "entry",
            "sentence": (f"{verb} {zone} first in {len(rows)} of {total} rounds, around second "
                         f"{int(median(seconds))}."),
            "value": str(len(rows)), "value_label": f"rounds opened at {zone}",
            "zone": zone,
            "rounds": [{"round_no": entry["round_no"], "second": entry["second"], "zone": zone}
                       for entry in sorted(rows, key=lambda x: x["round_no"])],
        })
    # §D3 commitment after first contact
    if commit_pairs:
        ours = median(pair[0] for pair in commit_pairs)
        theirs = median(pair[1] for pair in commit_pairs)
        items.append({
            "id": "commitment", "kind": "rotation",
            "sentence": (f"After first contact they had three players committed in {theirs:.0f} s "
                         f"(median over {len(commit_pairs)} rounds); we "
                         f"took {ours:.0f} s."),
            "value": f"{theirs:.0f} s vs {ours:.0f} s", "value_label": "their commit vs ours",
            "rounds": [{"round_no": round_no, "second": seconds_by_round.get(round_no),
                        "zone": zone_by_round.get(round_no)}
                       for round_no in commit_rounds[:6]],
        })

    zones_out = [{"name": name, **zone} for name, zone in sorted(zones.items(),
                                                                key=lambda kv: -kv[1]["count"])]
    # §D4-D5: their patterns and ours — T site hits, repeated utility spots, CT hold spots.
    utility_points = {
        side: _utility_points(detonations, team_of=team_of, label_of=label_of, starts=starts,
                              tickrate=tickrate, side_team=side)
        for side in (team, opponent)
    }
    t_rounds = analysed_t_rounds
    patterns = {}
    for side, key in ((team, "ours"), (opponent, "theirs")):
        patterns[key] = {
            "team": side,
            "t_rounds": t_rounds[side],
            "t_sites": _site_summary(t_hits[side]),
            "utility": _utility_summary(utility_points[side], zones),
            "ct_holds": _hold_summary(hold_points[side], zones, name_of),
        }
    return {
        "team": team,
        "team_name": "Team A" if team == "a" else "Team B",
        "opponent": opponent,
        "sides": {"CT": sum(1 for side in side_of.values() if side == "CT"),
                  "T": sum(1 for side in side_of.values() if side == "T")},
        "rounds_played": len(rounds),
        "items": items,
        "patterns": patterns,
        "zones": zones_out,
        "zone_losses": sorted(zone_losses, key=lambda x: (x["round_no"], x["second"])),
        "entries": sorted(entries, key=lambda x: (x["round_no"], x["second"])),
        "deaths": deaths,
        "commit": {"ours_s": round(median(pair[0] for pair in commit_pairs), 1) if commit_pairs else None,
                   "theirs_s": round(median(pair[1] for pair in commit_pairs), 1) if commit_pairs else None,
                   "rounds": len(commit_pairs), "round_numbers": commit_rounds},
        "per_round": per_round,
        "units": {"commit_units": COMMIT_UNITS, "commit_metres": round(COMMIT_UNITS * UNIT_M),
                  "bucket_s": BUCKET_S, "zone_max_units": ZONE_MAX_UNITS,
                  "zone_max_metres": round(ZONE_MAX_UNITS * UNIT_M),
                  "site_hit_players": SITE_HIT_PLAYERS, "site_hit_units": SITE_HIT_UNITS,
                  "site_hit_metres": round(SITE_HIT_UNITS * UNIT_M),
                  "ct_hold_second": CT_HOLD_SECOND,
                  "pattern_min_rounds": PATTERN_MIN_ROUNDS,
                  "pattern_cluster_units": PATTERN_CLUSTER_UNITS,
                  "pattern_cluster_metres": round(PATTERN_CLUSTER_UNITS * UNIT_M)},
    }
