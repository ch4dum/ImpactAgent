"""Precomputed per-match analysis: findings, the team analysis and the replay zone overlay.

They are deterministic and viewer-independent, yet the API used to rebuild `MatchData` (PG rows +
four Parquet tables + the whole replay) on every `/findings`, `/team` and `/replay/{round}`
request. Build them once at parse into `analysis/a{N}/` and let the API read one small table
(`ก้อน 0: cache`).

Privacy: the stored payloads never contain a player name or a steam id. Findings and team items are
keyed by the P1..P10 labels of the scoreboard; the API resolves a label to the display name from
`match_players` on the way out, which is also where redaction already happens. A later redact job
therefore cannot leak a name through this layer.

`analysis_version` has its own prefix so an analysis-only change does not force a parse bump
(same rule as replay/r2). Old bundles without the layer still work: the API falls back to
computing on request.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from iaserver.pipeline import rows

ANALYSIS_VERSION = "a1"
TABLES = ("findings", "teams", "zones", "h2h")


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _rounds_with_ticks(rounds: list[dict], events: dict) -> list[dict]:
    """The PG round rows + the ticks the replay / zone overlay builders expect.

    `rows.bundle_payload` gives the round fields that live in Postgres; `freeze_end_tick` and
    `plant_tick` only exist in the event tables, and `build_zone_overlay` needs the freeze end to
    know when the round started. Without this the stored overlay was empty.
    """
    ticks = events.get("rounds")
    by_round = ({int(r.round_no): r for r in ticks.itertuples(index=False)}
                if ticks is not None and len(ticks) else {})
    plants: dict[int, int] = {}
    bomb = events.get("bomb")
    if bomb is not None and len(bomb):
        for row in bomb[bomb["type"] == "plant"].itertuples(index=False):
            plants.setdefault(int(row.round_no), int(row.tick))
    out = []
    for row in rounds:
        round_no = int(row["round_no"])
        tick = by_round.get(round_no)
        out.append({
            **row,
            "start_tick": None if tick is None else int(tick.start_tick),
            "freeze_end_tick": None if tick is None else int(tick.freeze_end_tick),
            "end_tick": None if tick is None else int(tick.end_tick),
            "plant_tick": plants.get(round_no),
        })
    return out


def _match_data(manifest: dict, events: dict, derived: dict, replay: dict | None):
    """The `MatchData` the page / coach use, built once (same code path as the API fallback)."""
    from iaserver.coach.data import MatchData
    from iaserver.coach.deaths import build_deaths

    payload = rows.bundle_payload(manifest, events, derived)
    players, rounds = payload["players"], _rounds_with_ticks(payload["rounds"], events)
    match = payload["match"]
    kills, ticks = events.get("kills"), events.get("rounds")
    site_labels = MatchData.site_labels_from(rounds, kills, replay)
    # map the raw bomb-target id to A/B here and hand the *mapped* rows to every consumer: the
    # team analysis would otherwise store the raw entity id in its T-site patterns (review R196)
    rounds = MatchData._with_sites(rounds, site_labels)
    deaths = build_deaths(replay, kills, derived.get("rating_events"), players, ticks,
                          match.get("tickrate"))
    return MatchData.build(
        match, players, rounds, payload["player_rounds"],
        kills=kills, round_ticks=ticks, site_labels=site_labels, deaths=deaths,
        wp_rounds=MatchData.wp_rounds_from(derived.get("wp_states"), rounds),
    ), players, rounds


def head_to_head(events: dict, label_of: dict[str, str]) -> pd.DataFrame:
    """Every attacker -> victim pair: kills and damage dealt (labels only, no steam ids)."""
    rows: list[dict] = []
    kills = events.get("kills")
    if kills is not None and len(kills):
        clean = kills[~kills["is_team_kill"].astype(bool) & ~kills["is_suicide"].astype(bool)]
        if "post_match" in clean.columns:      # kills after the final round are not part of it
            clean = clean[~clean["post_match"].astype(bool)]
        for (attacker, victim), group in clean.groupby(["attacker_id", "victim_id"]):
            a, v = label_of.get(str(attacker)), label_of.get(str(victim))
            if a and v:
                rows.append({"attacker": a, "victim": v, "kills": int(len(group)),
                             "damage": 0.0})
    damage = events.get("damages")
    if damage is not None and len(damage):
        clean = damage[~damage["is_team"].astype(bool) & damage["attacker_id"].notna()]
        for (attacker, victim), group in clean.groupby(["attacker_id", "victim_id"]):
            a, v = label_of.get(str(attacker)), label_of.get(str(victim))
            if not (a and v):
                continue
            hit = next((row for row in rows if row["attacker"] == a and row["victim"] == v), None)
            if hit is None:
                hit = {"attacker": a, "victim": v, "kills": 0, "damage": 0.0}
                rows.append(hit)
            hit["damage"] = round(float(group["dmg_effective"].sum()), 1)
    return pd.DataFrame(rows, columns=["attacker", "victim", "kills", "damage"])


def build_analysis(manifest: dict, events: dict, derived: dict,
                   replay: dict | None = None) -> dict[str, pd.DataFrame]:
    """-> {"findings", "teams", "zones"} tables (one parquet each)."""
    from iaserver.analysis.findings import all_findings, player_findings
    from iaserver.analysis.team import build_team_analysis, build_zone_overlay

    data, players, rounds = _match_data(manifest, events, derived, replay)
    findings = all_findings(data)

    # findings: one row per label + the MVP. The `name` field is replaced by the label (see the
    # module docstring); the API puts the display name back.
    finding_rows = []
    for label, entry in (findings.get("players") or {}).items():
        finding_rows.append({"key": str(label), "payload": _json({**entry, "name": str(label)})})
    finding_rows.append({"key": "mvp", "payload": _json(findings.get("mvp"))})

    # team analysis: both sides, names stripped (the API resolves a label on the way out)
    safe_players = [{**p, "name": None} for p in players]
    label_of = data.label_map(players)
    team_rows = []
    if replay:
        for team in ("a", "b"):
            try:
                block = build_team_analysis(
                    replay=replay, rounds=rounds, players=safe_players, label_of=label_of,
                    team=team, round_ticks=events.get("rounds"), kills=events.get("kills"),
                    damages=events.get("damages"), detonations=events.get("detonations"))
            except (ValueError, KeyError, TypeError):   # one missing layer loses one team only
                block = {}
            team_rows.append({"team": team, "payload": _json(block)})

    zone_rows = []
    if replay:
        for r in rounds:
            round_no = int(r["round_no"])
            try:
                overlay = build_zone_overlay(
                    replay=replay, rounds=rounds, players=players, label_of=label_of,
                    round_no=round_no, kills=events.get("kills"), damages=events.get("damages"))
            except Exception:  # noqa: BLE001 - the replay must still load without the overlay
                overlay = {"bucket_s": 5.0, "zones": [], "buckets": []}
            zone_rows.append({"round_no": round_no, "payload": _json(overlay)})

    return {
        "findings": pd.DataFrame(finding_rows, columns=["key", "payload"]),
        "teams": pd.DataFrame(team_rows, columns=["team", "payload"]),
        "zones": pd.DataFrame(zone_rows, columns=["round_no", "payload"])
                     .astype({"round_no": "int32"}),
        "h2h": head_to_head(events, label_of),
    }


def write_analysis(out: str | Path, analysis: dict[str, pd.DataFrame], pv: str) -> dict:
    """Write `analysis/{version}-{pipeline_version}/` -> the manifest layer dict.

    The prefix carries the derived pipeline version so a rollback (which repoints PG at an older
    derived prefix) can never serve analysis computed from the newer metric values (review R202).
    The API looks for the layer of the match's own `pipeline_version` and falls back to
    computing on request when there is none (for example after a rollback).
    """
    from iaserver.pipeline.bundle import _file_info

    version = f"{ANALYSIS_VERSION}-{pv}"
    d = Path(out) / "analysis" / version
    d.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in TABLES:
        df = analysis.get(name)
        if df is None:
            continue
        path = d / f"{name}.parquet"
        df.to_parquet(path, index=False, compression="zstd")
        files[f"{name}.parquet"] = _file_info(path, len(df))
    return {"prefix": f"analysis/{version}", "files": files, "version": version}


def read_analysis_tables(read, only: tuple[str, ...] | None = None) -> dict[str, pd.DataFrame]:
    """`read(table) -> DataFrame` -> the decoded tables, missing ones skipped."""
    out: dict[str, pd.DataFrame] = {}
    for name in (only or TABLES):
        try:
            out[name] = read(name)
        except Exception:  # noqa: BLE001 - an old bundle simply has no analysis layer
            continue
    return out


def findings_payload(tables: dict[str, pd.DataFrame]) -> dict | None:
    """Stored findings -> {"players": {label: entry}, "mvp": label} (names still labels)."""
    df = tables.get("findings")
    if df is None or not len(df):
        return None
    players: dict[str, dict] = {}
    mvp = None
    for row in df.to_dict(orient="records"):
        value = json.loads(row["payload"])
        if row["key"] == "mvp":
            mvp = value
        else:
            players[str(row["key"])] = value
    return {"players": players, "mvp": mvp}


def team_payload(tables: dict[str, pd.DataFrame], team: str) -> dict | None:
    df = tables.get("teams")
    if df is None or not len(df):
        return None
    for row in df.to_dict(orient="records"):
        if str(row.get("team")) == str(team):
            return json.loads(row["payload"])
    return None


def zone_payload(tables: dict[str, pd.DataFrame], round_no: int) -> dict | None:
    df = tables.get("zones")
    if df is None or not len(df):
        return None
    for row in df.to_dict(orient="records"):
        if int(row.get("round_no") or 0) == int(round_no):
            return json.loads(row["payload"])
    return None


def head_to_head_pairs(tables: dict[str, pd.DataFrame]) -> list[dict] | None:
    """Stored attacker -> victim pairs (labels), or None when the bundle has no h2h table."""
    df = tables.get("h2h")
    if df is None or not len(df.columns):
        return None
    return [{"attacker": str(row["attacker"]), "victim": str(row["victim"]),
             "kills": int(row.get("kills") or 0), "damage": float(row.get("damage") or 0)}
            for row in df.to_dict(orient="records")]
