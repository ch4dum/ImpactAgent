"""Deterministic match findings and the coach's match brief.

No LLM is involved: every sentence is derived from the same numbers the page shows
(`player_rounds`, the per-death facts, the metric jsonb, the per-round WP states). The same
function feeds the API (`GET /matches/{id}/findings`) and the coach's system context, so the
page and the coach cannot disagree.

Units: `delta_wp` from `coach/deaths.py` is a fraction of the round, so ×100 = percentage points.
"""

from __future__ import annotations

from statistics import mean
from typing import Any

from iaserver.coach.data import MatchData
from iaserver.coach.deaths import traded_state

# 1 game unit ≈ 1.905 cm; a distance a player understands is metres
UNIT_M = 0.01905


def _f(value: Any, digits: int = 2) -> float | None:
    try:
        if value is None:
            return None
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, digits)


def _pct(value: Any, digits: int = 0) -> str | None:
    number = _f(value, 6)
    return None if number is None else f"{number * 100:.{digits}f}%"


def _metric(player: dict, metric_id: str) -> float | None:
    values = player.get("metrics", {}).get(metric_id)
    if not values:
        return None
    return _f(values[0], 6)


def _lobby_avg(data: MatchData, metric_id: str) -> float | None:
    values = [v for v in (_metric(p, metric_id) for p in data.players) if v is not None]
    return round(mean(values), 6) if values else None


def _m(value: float | None) -> str:
    return "?" if value is None else f"{value:.0f}"


def _deaths_of(data: MatchData, label: str) -> list[dict]:
    return [d for d in (data.deaths or []) if d.get("label") == label]


def _rounds_of(data: MatchData, label: str) -> list[dict]:
    return [r for r in data.player_rounds if r.get("label") == label]


def _avg(values: list[float]) -> float | None:
    return round(mean(values), 4) if values else None


def _side_split(rounds: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for side in ("CT", "T"):
        rows = [r for r in rounds if r.get("side") == side]
        kills = sum(int(r.get("kills") or 0) for r in rows)
        deaths = sum(int(r.get("deaths") or 0) for r in rows)
        ratings = [float(r["rating"]) for r in rows if _f(r.get("rating")) is not None]
        out[side] = {"rounds": len(rows), "rating": _avg(ratings),
                     "kills": kills, "deaths": deaths,
                     "kd": round(kills / deaths, 2) if deaths else (float(kills) if rows else None),
                     "worst_round": (min(rows, key=lambda r: float(r.get("rating") or 0))
                                     ["round_no"] if rows else None),
                     "best_round": (max(rows, key=lambda r: float(r.get("rating") or 0))
                                    ["round_no"] if rows else None)}
    return out


def _first_blood_round(data: MatchData, label: str) -> int | None:
    """The first round where this player was the first kill of the round (an opening death)."""
    if not data.kills:
        return None
    by_round: dict[int, dict] = {}
    for kill in data.kills:
        round_no = int(kill["round_no"])
        current = by_round.get(round_no)
        if current is None or (kill.get("time_s") or 0) < (current.get("time_s") or 0):
            by_round[round_no] = kill
    for round_no in sorted(by_round):
        if by_round[round_no].get("victim") == label:
            return round_no
    return None


def _untraded(deaths: list[dict]) -> list[dict]:
    return [d for d in deaths
            if traded_state(d) is False and d.get("delta_wp") is not None]


def _worst_death(deaths: list[dict]) -> dict | None:
    rows = [d for d in deaths if d.get("delta_wp") is not None]
    return min(rows, key=lambda d: d["delta_wp"]) if rows else None


def _death_zone(death: dict) -> str | None:
    place = death.get("place")
    if place:
        return str(place)
    return None


def _death_sentence(death: dict) -> str:
    second = _m(float(death["time_s"])) if death.get("time_s") is not None else "?"
    zone = _death_zone(death)
    where = f" at {zone}" if zone else ""
    distance = death.get("nearest_distance")
    mate = death.get("nearest_teammate")
    if distance is not None and mate:
        metres = max(1, round(float(distance) * UNIT_M))
        near = f", nearest teammate {metres} m away"
    elif mate:
        near = f", nearest teammate {mate}"
    else:
        near = ""
    return f"Worst death: second {second} of round {death['round_no']}{where}{near}."


def _candidates(data: MatchData, label: str) -> list[dict]:
    player = data.player(label)
    if player is None:
        return []
    deaths = _deaths_of(data, label)
    rounds = _rounds_of(data, label)
    sides = _side_split(rounds)
    out: list[dict] = []

    untraded = _untraded(deaths)
    if len(untraded) >= 2:
        lost = max(0.0, -sum(float(d["delta_wp"]) for d in untraded) * 100)
        worst = min(untraded, key=lambda d: float(d["delta_wp"]))
        out.append({
            "id": "untraded",
            "sentence": f"{len(untraded)} deaths went untraded, costing {lost:.0f} points of win probability.",
            "value": f"-{lost:.0f} pp",
            "value_label": "win probability lost",
            "round_no": int(worst["round_no"]),
            "rounds": sorted({int(d["round_no"]) for d in untraded}),
            "wp": -abs(lost) / 100,
            "priority": 1,
        })

    worst = _worst_death(deaths)
    if worst is not None:
        out.append({
            "id": "worst_death",
            "sentence": _death_sentence(worst),
            "value": f"-{abs(float(worst['delta_wp'])) * 100:.1f} pp",
            "value_label": "win probability",
            "round_no": int(worst["round_no"]),
            "rounds": [int(worst["round_no"])],
            "wp": float(worst["delta_wp"]),
            "priority": 2,
        })

    both = all(sides[s]["rounds"] >= 4 and sides[s]["kd"] is not None for s in ("CT", "T"))
    if both:
        weak = min(("CT", "T"), key=lambda s: sides[s]["kd"])
        strong = "T" if weak == "CT" else "CT"
        gap = float(sides[strong]["kd"]) - float(sides[weak]["kd"])
        if gap >= 0.12:
            out.append({
                "id": "side_gap",
                "sentence": (f"The {weak} half: {sides[weak]['kd']:.2f} K/D over "
                             f"{sides[weak]['rounds']} rounds, the weaker side."),
                "value": f"{sides[weak]['kd']:.2f}",
                "value_label": f"{weak} K/D",
                "side": weak,
                "round_no": sides[weak]["worst_round"],
                "rounds": [sides[weak]["worst_round"]] if sides[weak]["worst_round"] else [],
                "wp": None,
                "priority": 3,
            })

    opening = _metric(player, "opening_success_pct")
    lobby_opening = _lobby_avg(data, "opening_success_pct")
    attempts = _metric(player, "opening_attempt_pct")
    duels = round((attempts or 0) * (player.get("rounds_played") or 0))
    if opening is not None and lobby_opening is not None and duels >= 3:
        if opening < lobby_opening - 0.04:
            out.append({
                "id": "opening",
                "sentence": (f"Won {opening * 100:.0f}% of opening duels, below the match "
                             f"average of {lobby_opening * 100:.0f}%."),
                "value": f"{opening * 100:.0f}%",
                "value_label": "opening duels won",
                "round_no": _first_blood_round(data, label),
                "rounds": [],
                "wp": None,
                "priority": 4,
            })

    kast = player.get("kast_pct")
    lobby_kast = _lobby_avg(data, "kast")
    if kast is not None and lobby_kast is not None:
        relation = "above" if kast >= lobby_kast else "below"
        out.append({
            "id": "kast",
            "sentence": (f"KAST {kast * 100:.0f}%, {relation} the match average of "
                         f"{lobby_kast * 100:.0f}%."),
            "value": f"{kast * 100:.0f}%",
            "value_label": "KAST",
            "round_no": sides["CT"]["worst_round"] or sides["T"]["worst_round"],
            "rounds": [],
            "wp": None,
            "priority": 5,
        })

    survived = [r for r in rounds if bool(r.get("survived"))]
    if rounds:
        out.append({
            "id": "survived",
            "sentence": f"Survived {len(survived)} of {len(rounds)} rounds.",
            "value": f"{len(survived)}/{len(rounds)}",
            "value_label": "rounds survived",
            "round_no": int(rounds[0]["round_no"]),
            "rounds": [],
            "wp": None,
            "priority": 9,
        })

    best = [r for r in rounds if _f(r.get("rating")) is not None]
    if best:
        top = max(best, key=lambda r: float(r["rating"]))
        out.append({
            "id": "best_round",
            "sentence": (f"Best round: round {top['round_no']}, {float(top['rating']):.2f} "
                         f"rating from {int(top.get('kills') or 0)} kills."),
            "value": f"{float(top['rating']):.2f}",
            "value_label": "best round rating",
            "round_no": int(top["round_no"]),
            "rounds": [int(top["round_no"])],
            "wp": None,
            "priority": 7,
        })

    impact = _f(player.get("impact"))
    lobby_impact = _lobby_avg(data, "impact")
    if impact is not None and lobby_impact is not None and impact > lobby_impact + 1:
        out.append({
            "id": "impact",
            "sentence": (f"Impact {impact:+.1f} points per round, above the match average of "
                         f"{lobby_impact:+.1f}."),
            "value": f"{impact:+.1f}",
            "value_label": "impact per round",
            "round_no": sides["CT"]["best_round"] or sides["T"]["best_round"],
            "rounds": [],
            "wp": None,
            "priority": 6,
        })
    return out


def _suggestions(findings: list[dict]) -> list[str]:
    """Three suggested questions. No player name: the analysis layer is stored without names
    (pipeline/analysis.py) and the API resolves labels to names on the way out."""
    out: list[str] = []
    for finding in findings:
        round_no = finding.get("round_no")
        kind = finding["id"]
        if kind == "untraded" and round_no:
            out.append(f"Why did the death in round {round_no} go untraded?")
        elif kind == "worst_death" and round_no:
            out.append(f"What happened in round {round_no}?")
        elif kind == "side_gap":
            side = finding.get("side") or finding["value_label"].split()[0]
            out.append(f"How did the {side} half go?")
        elif kind == "opening":
            out.append("Where were the opening duels lost?")
        elif kind == "kast":
            out.append("Why was I out of so many rounds?"
                       if "below" in finding["sentence"] else
                       "What did I do well in the rounds I survived?")
        elif kind == "best_round" and round_no:
            out.append(f"What went right in round {round_no}?")
        elif kind == "impact":
            out.append("What did the impact come from?")
        elif kind == "survived" and round_no:
            out.append(f"Why did round {round_no} end badly?")
    for message in ("What should change first?", "What cost the most rounds?",
                    "Which round should I rewatch?"):
        if len(out) < 3 and message not in out:
            out.append(message)
    return out[:3]


def player_findings(data: MatchData, label: str) -> dict:
    """The three findings of one player, plus match-specific suggested questions."""
    player = data.player(label)
    if player is None:
        return {"error": f"unknown player {label!r}", "labels": data.labels()}
    candidates = _candidates(data, label)
    candidates.sort(key=lambda c: (c.get("wp") is None,
                                   c.get("wp") if c.get("wp") is not None else 0,
                                   c["priority"]))
    chosen = candidates[:3]
    keys = ("id", "sentence", "value", "value_label", "side", "round_no")
    findings = [{k: c[k] for k in keys if k in c} for c in chosen]
    return {
        "label": player["label"],
        "name": player["name"],
        "team": player["team"],
        "redacted": bool(player.get("redacted")),
        "findings": findings,
        "suggestions": _suggestions(findings),
        "partial": data.deaths is None,
    }


def all_findings(data: MatchData) -> dict:
    """Every labelled player's findings, computed from one MatchData (one API round trip)."""
    if not data.players:
        return {"players": {}, "mvp": None, "you": data.you}
    players = {p["label"]: player_findings(data, p["label"]) for p in data.players}
    mvp = max(data.players, key=lambda p: (_f(p.get("impact")) or -99,
                                           _metric(p, "hltv_rating") or -99))
    return {"players": players, "mvp": mvp["label"], "you": data.you}


def _swing_rounds(data: MatchData, team: str | None, limit: int = 3) -> list[dict]:
    """Rounds with the largest opening→closing swing, from *this player's team* side."""
    rows = []
    for entry in data.wp_rounds:
        opening = _f(entry.get("opening_wp"), 4)
        closing = _f(entry.get("closing_wp"), 4)
        if opening is None or closing is None:
            continue
        ours = opening if entry.get("t_team") == team else 1 - opening
        ours_end = closing if entry.get("t_team") == team else 1 - closing
        swing = (ours_end - ours) * 100
        rows.append({"round_no": int(entry["round_no"]), "from_pct": round(ours * 100),
                     "to_pct": round(ours_end * 100), "swing_pp": round(swing, 1)})
    rows.sort(key=lambda r: abs(r["swing_pp"]), reverse=True)
    return rows[:limit]


def match_brief(data: MatchData, label: str | None = None) -> dict:
    """The compact context appended once to the coach prompt (stats, findings, deaths, swings).

    Target: a general question is answerable with 0–1 tool calls.
    """
    label = label or data.you
    if not data.players:
        return {}
    if label is None or data.player(label) is None:
        label = max(data.players, key=lambda p: _f(p.get("impact")) or -99)["label"]
    player = data.player(label)
    rounds = _rounds_of(data, label)
    sides = _side_split(rounds)
    deaths = sorted((d for d in _deaths_of(data, label) if d.get("delta_wp") is not None),
                    key=lambda d: float(d["delta_wp"]))[:5]
    worst = [{
        "round_no": int(d["round_no"]),
        "second": d.get("time_s"),
        "side": d.get("side"),
        "zone": _death_zone(d),
        "nearest_teammate": d.get("nearest_teammate"),
        "nearest_m": (round(float(d["nearest_distance"]) * UNIT_M)
                      if d.get("nearest_distance") is not None else None),
        "teammates_alive": d.get("teammates_alive"),
        "killer": d.get("killer"),
        "traded": traded_state(d),
        "delta_wp_pp": round(float(d["delta_wp"]) * 100, 1),
    } for d in deaths]
    rating = _metric(player, "hltv_rating")
    impact = _f(player.get("impact"))
    team = player.get("team")
    team_name, team_block = data.team_for()
    team_brief = None
    if team_block:
        patterns = team_block.get("patterns") or {}
        team_brief = {
            "team": team_name,
            "you": team_name is not None and team_name == data.team_of_you(),
            "sides": team_block.get("sides"),
            "commit": team_block.get("commit"),
            "items": team_block.get("items"),
            "patterns": {key: {
                "t_rounds": (patterns.get(key) or {}).get("t_rounds"),
                "t_sites": (patterns.get(key) or {}).get("t_sites"),
                "utility": ((patterns.get(key) or {}).get("utility") or [])[:3],
                "ct_holds": ((patterns.get(key) or {}).get("ct_holds") or [])[:3],
            } for key in ("ours", "theirs")},
        }
    return {
        "player": {"label": label, "name": player["name"], "team": team,
                   "you": label == data.you},
        "match": {"map": data.match.get("map"), "score_a": data.match.get("score_a"),
                  "score_b": data.match.get("score_b")},
        "stats": {
            "rating": rating, "impact": impact,
            "adr": _f(player.get("adr")), "kast_pct": _pct(player.get("kast_pct")),
            "hs_pct": _pct(player.get("hs_pct")),
            "kills": player.get("kills"), "deaths": player.get("deaths"),
            "sides": {s: {"rounds": sides[s]["rounds"], "kd": sides[s]["kd"],
                          "kills": sides[s]["kills"], "deaths": sides[s]["deaths"]}
                      for s in ("CT", "T")},
        },
        "team": team_brief,
        "findings": player_findings(data, label).get("findings", []),
        "worst_deaths": worst,
        "swing_rounds": _swing_rounds(data, team),
    }
