"""`MatchData`: everything the coach may see about one match (coach.md §5.1).

Built once per request from Postgres rows (+ the kills Parquet) or from a local bundle (eval
set). Redaction is applied here and steam ids are replaced by labels P1…P10: no steam id,
dem_sha256, fingerprint, user id or storage path is kept in the object, so nothing a tool
returns can carry them.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from impactagent.metrics.aim_score import aim_score_value
from iaserver.api.registry import registry_public

NAME_MAX = 32
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f​-‏ -‮⁦-⁩]")

MATCH_KEYS = ("map", "tickrate", "rounds_played", "score_a", "score_b", "winner", "played_at")
SCORE_KEYS = ("rounds_played", "kills", "deaths", "assists", "adr", "kast_pct", "hs_pct",
              "impact")
ROUND_KEYS = ("round_no", "winner_side", "win_reason", "ct_team", "plant_site", "ct_equip_value",
              "t_equip_value", "ct_buy_type", "t_buy_type")
PLAYER_ROUND_KEYS = ("round_no", "side", "kills", "deaths", "assists", "damage", "survived",
                     "was_traded", "kast", "equip_value", "rating")
KILL_FLAGS = ("headshot", "wallbang", "through_smoke", "noscope", "attacker_blind",
              "flash_assist", "is_team_kill", "is_suicide")


def clean_name(name: Any) -> str:
    """Player names are user-controlled (coach.md §4): no control / bidi characters, no angle
    brackets (cannot close the <match_data> tag), at most 32 characters."""
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = _CONTROL.sub(" ", text).replace("<", "‹").replace(">", "›")
    text = " ".join(text.split())
    return (text[:NAME_MAX] or "?")


def _num(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    if math.isnan(f) or math.isinf(f):
        return None
    return int(f) if f.is_integer() and not isinstance(v, float) else round(f, 4)


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


@dataclass
class MatchData:
    match: dict[str, Any]
    players: list[dict[str, Any]]           # label, name, team, scoreboard…, metrics, redacted
    rounds: list[dict[str, Any]]
    player_rounds: list[dict[str, Any]]     # label + PLAYER_ROUND_KEYS
    kills: list[dict[str, Any]] | None      # None = event tables not stored
    you: str | None = None                  # label of the requesting user, if they played
    registry: dict[str, dict] = field(default_factory=dict)
    deaths: list[dict[str, Any]] | None = None   # compact death facts (coach/deaths.py)
    wp_rounds: list[dict[str, Any]] = field(default_factory=list)  # T-perspective opening/closing
    team: dict[str, dict[str, Any]] | None = None  # §D1–D3 analysis per team ("a" / "b")

    # -------------------------------------------------------------- construction
    @staticmethod
    def _pseudonyms(db, players: list[dict]) -> dict[str, str]:
        """Redacted steam id -> the hash the worker wrote into the bundle (review R163).

        Same source as `GET /matches/{id}/replay`: `redacted_pseudonyms` (the API never holds the
        salt). Without the table (an older database) the team analysis just sees the real ids.
        """
        hidden = [str(p["steam_id"]) for p in players if p.get("redacted") and p.get("steam_id")]
        if not hidden:
            return {}
        try:
            rows = db.execute(
                "select steam_id, pseudonym from redacted_pseudonyms where steam_id = any(%s)",
                (hidden,)).fetchall()
        except Exception:  # noqa: BLE001 - team analysis is optional, the chat must still work
            return {}
        return {str(r["steam_id"]): str(r["pseudonym"]) for r in rows}

    @staticmethod
    def label_map_with(players: list[dict], pseudonyms: dict[str, str]) -> dict[str, str]:
        """`label_map` plus the pseudonym of every redacted player (analysis/replay_view)."""
        from iaserver.analysis.replay_view import label_map

        return label_map(players, pseudonyms)

    @staticmethod
    def label_map(players: list[dict]) -> dict[str, str]:
        """steam_id -> label: team a then team b, each by kills desc (stable and readable).

        Ties on kills are broken by deaths, assists and ADR - numbers a redaction never changes -
        and only then by the id. The id alone (review R197) differs between the API (real steam id
        from Postgres) and a bundle rewritten by a redact job (pseudonym), so two players on the
        same kills could swap labels between the stored analysis and the API.
        """
        def num(value) -> float:
            try:
                return float(value) if value is not None else 0.0
            except (TypeError, ValueError):
                return 0.0

        order = sorted(range(len(players)),
                       key=lambda i: (str(players[i].get("team") or "z"),
                                      -num(players[i].get("kills")),
                                      num(players[i].get("deaths")),
                                      -num(players[i].get("assists")),
                                      -round(num(players[i].get("adr")), 1),
                                      str(players[i].get("steam_id") or "")))
        return {str(players[i].get("steam_id")): f"P{n + 1}" for n, i in enumerate(order)}

    @classmethod
    def build(cls, match: dict, players: list[dict], rounds: list[dict],
              player_rounds: list[dict], kills: pd.DataFrame | None = None,
              round_ticks: pd.DataFrame | None = None, you_steam_id: str | None = None,
              registry: list[dict] | None = None, you_label: str | None = None,
              deaths: list[dict] | None = None,
              wp_rounds: list[dict] | None = None,
              site_labels: dict[int, str] | None = None,
              team: dict[str, dict] | None = None) -> MatchData:
        # "Player N" follows the scoreboard order of GET /matches/{id} (kills desc, then steam id
        # as the tiebreak, §9).
        by_kills = sorted(range(len(players)),
                          key=lambda i: (-(players[i].get("kills") or 0),
                                         str(players[i].get("steam_id") or "")))
        anon = {i: f"Player {rank + 1}" for rank, i in enumerate(by_kills)}
        order = sorted(range(len(players)),
                       key=lambda i: (str(players[i].get("team") or "z"),
                                      -(players[i].get("kills") or 0),
                                      str(players[i].get("steam_id") or "")))
        label_of = cls.label_map(players)
        out_players = []
        for n, i in enumerate(order):
            p = players[i]
            label = f"P{n + 1}"
            redacted = bool(p.get("redacted"))
            metrics = (p.get("metrics") or {}).get("all", {})
            score = aim_score_value(metrics)
            out_players.append({
                "label": label,
                "name": anon[i] if redacted else clean_name(p.get("name")),
                "team": p.get("team"),
                **{k: _num(p.get(k)) for k in SCORE_KEYS},
                "aim_score": score,
                "metrics": {mid: [_num(x) for x in (vals if isinstance(vals, list) else [vals])]
                            for mid, vals in metrics.items()},
                "redacted": redacted,
            })
        out_rounds = [{k: _num(r.get(k)) if k != "win_reason" else r.get(k)
                       for k in ROUND_KEYS} for r in rounds]
        for r in out_rounds:
            for k in ("winner_side", "ct_team", "plant_site", "ct_buy_type", "t_buy_type"):
                r[k] = None if r[k] is None else str(r[k])
        # A raw bomb-target entity id never leaves this object, even when the site could not be
        # resolved (no replay / no bomb parquet / an ambiguous match): it becomes None instead.
        for r in out_rounds:
            value = r["plant_site"]
            if value is None or value in ("A", "B"):
                continue
            r["plant_site"] = (site_labels or {}).get(int(r["round_no"]))
        out_pr = []
        for r in player_rounds:
            label = label_of.get(str(r.get("steam_id")))
            if label is None:
                continue
            out_pr.append({"label": label, **{k: _num(r.get(k)) for k in PLAYER_ROUND_KEYS}})
        out_pr.sort(key=lambda r: (r["round_no"] or 0, r["label"]))
        out_kills = None
        if kills is not None:
            out_kills = cls._kills(kills, label_of, round_ticks, match.get("tickrate"))
        you = label_of.get(str(you_steam_id)) if you_steam_id else None
        if you is None and you_label:      # eval set: name the player by label, no steam id
            candidate = str(you_label).strip().upper()
            if candidate in label_of.values():
                you = candidate
        if you is not None and next(p for p in out_players if p["label"] == you)["redacted"]:
            you = None
        reg = {m["id"]: m for m in (registry if registry is not None else registry_public())}
        return cls(match={k: _iso(_num(match.get(k)) if k != "played_at" else match.get(k))
                          for k in MATCH_KEYS},
                   players=out_players, rounds=out_rounds, player_rounds=out_pr,
                   kills=out_kills, you=you, registry=reg, deaths=deaths,
                   wp_rounds=wp_rounds or [], team=team)

    @staticmethod
    def team_block(replay: dict | None, rounds: list[dict], players: list[dict],
                   label_of: dict[str, str], round_ticks: pd.DataFrame | None,
                   kills: pd.DataFrame | None, damages: pd.DataFrame | None,
                   detonations: pd.DataFrame | None = None) -> dict | None:
        """The §D1–D5 analysis of both teams (next-phase §E), or None without a replay.

        Built once per request: the coach's `team_patterns` / `zone_control` tools and the brief
        read this, so they cannot disagree with the Team tab. A failure here only loses the team
        block, never the chat.
        """
        if not replay:
            return None
        from iaserver.analysis.team import build_team_analysis

        # Player names are user-controlled (coach.md §4): the Team tab gets the raw rows, but the
        # block that reaches the model / export carries only cleaned names (and none for a
        # redacted player). review R175.
        safe_players = [{**p, "name": None if p.get("redacted") else clean_name(p.get("name"))}
                        for p in players]
        out: dict[str, dict] = {}
        for name in ("a", "b"):
            try:
                out[name] = build_team_analysis(replay=replay, rounds=rounds,
                                                players=safe_players,
                                                label_of=label_of, team=name,
                                                round_ticks=round_ticks, kills=kills,
                                                damages=damages, detonations=detonations)
            except (ValueError, KeyError, TypeError):
                out[name] = {}
        return out if any(out.values()) else None

    @staticmethod
    def _with_sites(rounds: list[dict], site_labels: dict[int, str]) -> list[dict]:
        """Round rows whose `plant_site` is A / B (the team block's T-site fallback needs it)."""
        out = []
        for r in rounds:
            value = r.get("plant_site")
            if value is None or value in ("A", "B"):
                out.append(r)
            else:
                out.append({**r, "plant_site": site_labels.get(int(r["round_no"]))})
        return out

    @staticmethod
    def site_labels_from(rounds: list[dict], kills: pd.DataFrame | None,
                         replay: dict | None) -> dict[int, str]:
        """Raw `plant_site` ids -> A / B, from the same replay/kill evidence the API uses."""
        raw = {int(r["round_no"]): str(r["plant_site"])
               for r in rounds if r.get("plant_site") is not None}
        if not raw:
            return {}
        from iaserver.pipeline.sites import site_labels

        replay = replay or {}
        scale = float((replay.get("meta") or {}).get("scale_xyz") or 1.0)
        try:
            return site_labels(raw, kills, replay.get("bomb"), scale)
        except (ValueError, KeyError):
            return {}

    @staticmethod
    def wp_rounds_from(states: pd.DataFrame | None, rounds: list[dict]) -> list[dict]:
        """Per round: P(T wins) at the first and last stored state (the coach brief's swings)."""
        if states is None or not len(states):
            return []
        try:
            from impactagent.ratings.wp_model import predict_wp

            df = states.sort_values(["round_no", "tick"], kind="stable")
            prob = predict_wp(df)
        except (ValueError, KeyError):
            return []
        t_team = {}
        for r in rounds:
            ct = r.get("ct_team")
            t_team[int(r["round_no"])] = None if ct is None else ("b" if str(ct) == "a" else "a")
        out: dict[int, dict] = {}
        for row, wp in zip(df.to_dict(orient="records"), prob):
            round_no = int(row["round_no"])
            value = round(float(wp), 4)
            entry = out.setdefault(round_no, {
                "round_no": round_no,
                "t_team": t_team.get(round_no),
                "opening_wp": value,
                "closing_wp": value,
                "t_won": bool(int(row.get("t_won") or 0)),
            })
            entry["closing_wp"] = value
        return [out[k] for k in sorted(out)]

    @staticmethod
    def _kills(kills: pd.DataFrame, label_of: dict[str, str], round_ticks: pd.DataFrame | None,
               tickrate: Any) -> list[dict]:
        df = kills
        if "post_match" in df.columns:
            df = df[~df["post_match"].astype(bool)]
        start = {}
        if round_ticks is not None and "freeze_end_tick" in round_ticks.columns:
            start = dict(zip(round_ticks["round_no"].astype(int),
                             round_ticks["freeze_end_tick"].astype(float)))
        rate = float(tickrate or 64) or 64.0

        def lab(v):
            if v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NA:
                return None
            return label_of.get(str(v), "other")

        out = []
        for row in df.to_dict(orient="records"):
            rn = int(row["round_no"])
            t0 = start.get(rn)
            out.append({
                "round_no": rn,
                "time_s": round((float(row["tick"]) - t0) / rate, 1) if t0 is not None else None,
                "attacker": lab(row.get("attacker_id")),
                "victim": lab(row.get("victim_id")),
                "assister": lab(row.get("assister_id")),
                "weapon": None if pd.isna(row.get("weapon")) else str(row.get("weapon")),
                "attacker_side": None if pd.isna(row.get("attacker_side")) else str(row["attacker_side"]),
                "victim_side": None if pd.isna(row.get("victim_side")) else str(row["victim_side"]),
                "attacker_place": None if pd.isna(row.get("attacker_place")) else str(row["attacker_place"]),
                "victim_place": None if pd.isna(row.get("victim_place")) else str(row["victim_place"]),
                **{f: bool(row.get(f)) for f in KILL_FLAGS if f in row},
            })
        return out

    @classmethod
    def from_bundle(cls, bundle_dir, you_steam_id: str | None = None,
                    you_label: str | None = None) -> MatchData:
        """Eval set / CLI: the same rows finish_job would write, read from a local bundle."""
        from iaserver.pipeline import rows
        from iaserver.pipeline.bundle import read_bundle
        from iaserver.pipeline.replay import read_replay

        from iaserver.coach.deaths import build_deaths

        b = read_bundle(bundle_dir, layers=("events", "derived"))
        payload = rows.bundle_payload(b["manifest"], b["events"], b["derived"])
        match = dict(payload["match"])
        try:
            replay = read_replay(bundle_dir)
        except Exception:  # noqa: BLE001 - replay is optional for the coach
            replay = {}
        deaths = build_deaths(replay, b["events"].get("kills"), b["derived"].get("rating_events"),
                              payload["players"], b["events"].get("rounds"),
                              match.get("tickrate"))
        site_labels = cls.site_labels_from(payload["rounds"], b["events"].get("kills"), replay)
        team = cls.team_block(replay, cls._with_sites(payload["rounds"], site_labels),
                              payload["players"], cls.label_map(payload["players"]),
                              b["events"].get("rounds"), b["events"].get("kills"),
                              b["events"].get("damages"), b["events"].get("detonations"))
        return cls.build(match, payload["players"], payload["rounds"], payload["player_rounds"],
                         kills=b["events"].get("kills"), round_ticks=b["events"].get("rounds"),
                         you_steam_id=you_steam_id, you_label=you_label, deaths=deaths,
                         wp_rounds=cls.wp_rounds_from(b["derived"].get("wp_states"),
                                                      payload["rounds"]),
                         site_labels=site_labels,
                         team=team)

    @classmethod
    def load(cls, db, reader, match: dict, you_steam_id: str | None = None,
             you_label: str | None = None) -> MatchData:
        """API: rows from Postgres (api_role) + kills / round ticks / replay from Parquet."""
        from iaserver.api.routes.matches import _artifacts

        from iaserver.coach.deaths import build_deaths

        mid = match["match_id"]
        players = [dict(r) for r in db.execute(
            "select steam_id, name, team, rounds_played, kills, deaths, assists, adr, kast_pct, "
            "hs_pct, impact, metrics, redacted from match_players where match_id = %s "
            "order by kills desc nulls last", (mid,)).fetchall()]
        rounds = [dict(r) for r in db.execute(
            "select * from rounds where match_id = %s order by round_no", (mid,)).fetchall()]
        prs = [dict(r) for r in db.execute(
            "select * from player_rounds where match_id = %s", (mid,)).fetchall()]
        arts = _artifacts(db, match)
        kills = ticks = rating_events = replay = wp_states = damages = detonations = None
        if arts.get("events") and reader is not None:
            try:
                kills = reader.read(match["dem_sha256"], arts["events"]["r2_prefix"], "kills")
                ticks = reader.read(match["dem_sha256"], arts["events"]["r2_prefix"], "rounds")
                damages = reader.read(match["dem_sha256"], arts["events"]["r2_prefix"], "damages")
                detonations = reader.read(match["dem_sha256"], arts["events"]["r2_prefix"],
                                          "detonations")
            except Exception:  # noqa: BLE001 - the coach works without the kill feed
                kills = ticks = damages = detonations = None
        if reader is not None:
            if arts.get("derived"):
                try:
                    rating_events = reader.read(match["dem_sha256"],
                                                arts["derived"]["r2_prefix"], "rating_events")
                except Exception:  # noqa: BLE001 - death detail is optional
                    rating_events = None
                try:
                    wp_states = reader.read(match["dem_sha256"],
                                            arts["derived"]["r2_prefix"], "wp_states")
                except Exception:  # noqa: BLE001 - swings are optional
                    wp_states = None
            if arts.get("replay") and hasattr(reader, "read_replay"):
                try:
                    replay = reader.read_replay(match["dem_sha256"], arts["replay"]["r2_prefix"])
                except Exception:  # noqa: BLE001 - death detail is optional
                    replay = None
        deaths = build_deaths(replay, kills, rating_events, players, ticks,
                              match.get("tickrate"))
        site_labels = cls.site_labels_from(rounds, kills, replay)
        team = cls.team_block(replay, cls._with_sites(rounds, site_labels), players,
                              cls.label_map_with(players, cls._pseudonyms(db, players)),
                              ticks, kills, damages, detonations)
        return cls.build(match, players, rounds, prs, kills=kills, round_ticks=ticks,
                         you_steam_id=you_steam_id, you_label=you_label, deaths=deaths,
                         wp_rounds=cls.wp_rounds_from(wp_states, rounds),
                         site_labels=site_labels,
                         team=team)

    # -------------------------------------------------------------- helpers
    def player(self, label: str) -> dict | None:
        label = str(label or "").strip().upper()
        return next((p for p in self.players if p["label"] == label), None)

    def labels(self) -> list[str]:
        return [p["label"] for p in self.players]

    def metric_value(self, player: dict, metric_id: str) -> Any:
        vals = player["metrics"].get(metric_id)
        return vals[0] if vals else None

    def team_for(self, team: str | None = None) -> tuple[str | None, dict | None]:
        """(team, §D block). Default: the user's team, else the first team we analysed."""
        block = self.team or {}
        chosen = (str(team).strip().lower() if team else None) or self.team_of_you()
        if chosen not in ("a", "b") or not block.get(chosen):
            chosen = next((name for name in ("a", "b") if block.get(name)), None)
        return chosen, (block.get(chosen) if chosen else None)

    def team_of_you(self) -> str | None:
        if not self.you:
            return None
        player = self.player(self.you)
        return None if player is None else player.get("team")
