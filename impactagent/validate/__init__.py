"""Compare our per-player metrics with a ground-truth JSON (data/validation/*.json).

Truth format: {"demo": path, "map": str, "rounds": int,
               "players": {name: {metric: value | null, ..., "steam_id"?: str, "aliases"?: [str]}}}.
Ratios are 0-1; null / absent metrics are skipped. Players are matched by steam_id, else by
name or one of its aliases.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

# Metrics that must match exactly (counts). Everything else is compared as a ratio.
COUNT_METRICS = {
    "kills", "deaths", "assists", "damage", "rounds_survived",
    "multi1k", "multi2k", "multi3k", "multi4k", "multi5k",
    "flash_thrown", "smoke_thrown", "he_thrown", "molotov_thrown",
    "enemies_flashed", "friends_flashed", "flash_assists", "flashes_leading_to_kill",
    "he_damage_enemies", "molotov_damage_enemies", "shots_fired",
}
RATIO_REL_TOL = 0.03  # ~3% target from project conventions
# Truth values are copied from a UI that rounds; allow half of the last shown digit
# (+ epsilon: 0.125 shown as 0.13 is exactly 0.005 off).
ROUNDING_ABS_TOL = 0.005 + 1e-9


def _is_nan(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def _status(metric: str, ours, theirs, implemented: bool = True) -> str:
    if not implemented:
        return "missing"
    if _is_nan(ours):  # undefined for us (e.g. 0/0); Leetify shows 0 there
        return "ok" if float(theirs) == 0 else "OFF"
    if metric in COUNT_METRICS:
        return "ok" if round(float(ours)) == round(float(theirs)) else "OFF"
    diff = abs(float(ours) - float(theirs))
    tol = max(RATIO_REL_TOL * abs(float(theirs)), ROUNDING_ABS_TOL)
    # integer-displayed values (ADR, $, ms) are rounded to whole units
    if float(theirs).is_integer() and abs(float(theirs)) >= 10:
        tol = max(tol, 0.5)
    return "ok" if diff <= tol else "OFF"


def match_players(ours: pd.DataFrame, truth_players: dict) -> dict[str, str]:
    """truth name -> our steam_id.

    Order: steam_id, then the truth name and its "aliases" (in-game names seen in the demo),
    exact first, then case-insensitive. A demo player is never matched twice.
    """
    by_name = {str(n): sid for sid, n in ours["name"].items()}
    by_name_ci = {str(n).casefold(): sid for sid, n in ours["name"].items()}
    out: dict[str, str] = {}
    for name, vals in truth_players.items():
        sid = str(vals.get("steam_id") or "")
        if sid and sid in ours.index:
            out[name] = sid
    used = set(out.values())
    for name, vals in truth_players.items():
        if name in out:
            continue
        candidates = [name, *(vals.get("aliases") or [])]
        hit = next((by_name[c] for c in candidates if c in by_name and by_name[c] not in used), None)
        if hit is None:
            hit = next((by_name_ci[c.casefold()] for c in candidates
                        if c.casefold() in by_name_ci and by_name_ci[c.casefold()] not in used), None)
        if hit is not None:
            out[name] = hit
            used.add(hit)
    return out


def compare(ours: pd.DataFrame, truth: dict, metrics: list[str] | None = None) -> pd.DataFrame:
    mapping = match_players(ours, truth["players"])
    rows = []
    for name, sid in mapping.items():
        for metric, theirs in truth["players"][name].items():
            if metric == "steam_id" or (metrics and metric not in metrics):
                continue
            if _is_nan(theirs) or not isinstance(theirs, (int, float)):
                continue
            implemented = metric in ours.columns
            ours_v = ours.at[sid, metric] if implemented else float("nan")
            ours_v = float("nan") if _is_nan(ours_v) else float(ours_v)
            diff = ours_v - float(theirs)
            pct = diff / float(theirs) if float(theirs) else (0.0 if diff == 0 else float("inf"))
            rows.append(
                {
                    "player": name,
                    "metric": metric,
                    "ours": ours_v,
                    "leetify": float(theirs),
                    "diff": diff,
                    "pct_diff": pct,
                    "status": _status(metric, ours_v, theirs, implemented),
                }
            )
    return pd.DataFrame(rows, columns=["player", "metric", "ours", "leetify", "diff", "pct_diff", "status"])


def check_same_match(p, ours: pd.DataFrame, truth: dict) -> list[str]:
    """Reasons the demo and truth file look like different matches (empty = looks fine)."""
    problems = []
    if truth.get("map") and truth["map"] != p.map_name:
        problems.append(f"map: demo={p.map_name} truth={truth['map']}")
    if truth.get("rounds") and int(truth["rounds"]) != len(p.rounds):
        problems.append(f"rounds: demo={len(p.rounds)} truth={truth['rounds']}")
    mapping = match_players(ours, truth["players"])
    missing = sorted(set(truth["players"]) - set(mapping))
    if missing:
        problems.append(f"{len(missing)}/{len(truth['players'])} truth players not in demo: {missing}")
    return problems


def _run(demo: str | Path, truth: dict, metrics: list[str] | None = None):
    """-> (problems, comparison df without unimplemented rows, unimplemented metric names)."""
    from impactagent.metrics.compute import compute_match_metrics
    from impactagent.parse.demo import parse_demo

    p = parse_demo(demo)
    ours = compute_match_metrics(p)
    problems = check_same_match(p, ours, truth)
    df = compare(ours, truth, metrics)
    not_impl = sorted(df.loc[df["status"] == "missing", "metric"].unique())
    return problems, df[df["status"] != "missing"], not_impl


def validate_all(truth_dir: str | Path = "data/validation", metrics: list[str] | None = None) -> int:
    """Validate every truth JSON whose "demo" exists; print one score line per pair + OFF rows."""
    failed = False
    for path in sorted(Path(truth_dir).glob("*.json")):
        truth = json.loads(path.read_text(encoding="utf-8"))
        demo = Path(truth.get("demo") or "")
        if not demo.is_file():
            print(f"{path.name:<28} SKIP (demo not found: {demo})")
            continue
        problems, df, _ = _run(demo, truth, metrics)
        if problems:
            print(f"{path.name:<28} SKIP (different match: {'; '.join(problems)[:120]})")
            continue
        n_ok = int((df["status"] == "ok").sum())
        print(f"{path.name:<28} {n_ok}/{len(df)} ok")
        off = df[df["status"] != "ok"]
        if not off.empty:
            failed = True
            with pd.option_context("display.max_rows", None, "display.width", 200):
                print(off.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    return 1 if failed else 0


def validate(demo: str | Path, truth_path: str | Path, metrics: list[str] | None = None,
             only_diff: bool = False, force: bool = False) -> int:
    truth = json.loads(Path(truth_path).read_text(encoding="utf-8"))
    problems, df, not_impl = _run(demo, truth, metrics)
    if problems:
        print("Demo and truth file look like DIFFERENT matches:")
        for msg in problems:
            print("  -", msg)
        if not force:
            print("Aborting (use --force to compare anyway).")
            return 2

    if df.empty:
        print("Nothing to compare.")
        return 1
    if not_impl:
        print(f"Not implemented yet (skipped): {', '.join(not_impl)}\n")
    shown = df[df["status"] != "ok"] if only_diff else df
    with pd.option_context("display.max_rows", None, "display.width", 200):
        print(shown.to_string(index=False, float_format=lambda v: f"{v:.3f}"))

    summary = (
        df.assign(ok=df["status"] == "ok")
        .groupby("metric")
        .agg(ok=("ok", "sum"), n=("ok", "size"),
             mean_abs_pct=("pct_diff", lambda s: s.replace([float("inf")], float("nan")).abs().mean()))
        .sort_values(["ok", "metric"])
    )
    print("\nPer metric (ok / n players):")
    with pd.option_context("display.max_rows", None):
        print(summary.to_string(float_format=lambda v: f"{v:.1%}"))
    n_ok = int((df["status"] == "ok").sum())
    print(f"\nTotal: {n_ok}/{len(df)} ok, {len(not_impl)} metrics not implemented")
    return 0 if n_ok == len(df) else 1
