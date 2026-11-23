"""Our own composite ratings: Utility 0–100, Positioning 0–100, Clutching ±, Opening Duels ±.

Each is a pure function of the per-match metrics already joined before it (utility / trades /
opening / clutch columns) — no new parser data, no Leetify formula. Definitions, weights and
anchors live in `docs/design/ratings.md`; the registry entries are `status: custom`.

Cross-match: `mean` (the profile shows the mean of the per-match values, like the aim score). A
score is not a ratio, so it never aggregates as Σnum/Σden.
"""

from __future__ import annotations

import math
from typing import Iterable

import pandas as pd

# (column, weight, raw value worth 0 points, raw value worth 100 points). The anchors may descend:
# for `unused_utility_on_death_avg` $500 is 0 points and $0 is 100, i.e. no order flag needed.
UTILITY_COMPONENTS: tuple[tuple[str, float, float, float], ...] = (
    ("enemies_flashed_per_flash", 0.30, 0.10, 0.90),
    ("flash_assist_pct", 0.25, 0.03, 0.40),
    ("he_damage_per_he", 0.20, 2.0, 30.0),
    ("flash_blind_duration_avg", 0.15, 0.8, 4.0),
    ("unused_utility_on_death_avg", 0.10, 500.0, 0.0),
)

POSITIONING_COMPONENTS: tuple[tuple[str, float, float, float], ...] = (
    ("opening_success_pct", 0.30, 0.25, 0.75),
    ("trade_success_pct", 0.25, 0.15, 0.70),
    ("traded_death_pct", 0.15, 0.15, 0.70),
    ("kast", 0.15, 0.55, 0.85),
    ("rounds_survived_pct", 0.15, 0.20, 0.60),
)

# A score from one lucky column is not a score: require this many components and rounds.
MIN_COMPONENTS = 3
MIN_ROUNDS = 3


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else number


def points(value: float | None, zero: float, hundred: float) -> float | None:
    """Where a raw value sits between the 0-point and the 100-point anchor, clamped to 0–100."""
    number = _num(value)
    if number is None or hundred == zero:
        return None
    fraction = (number - zero) / (hundred - zero)
    return round(min(1.0, max(0.0, fraction)) * 100.0, 4)


def composite(row: dict, components: Iterable[tuple[str, float, float, float]],
              missing_zero: bool = False) -> float | None:
    """Weighted mean of the component points; None below MIN_COMPONENTS.

    `missing_zero`: a component whose column exists but holds NaN (no flash thrown, no trade
    opportunity, nobody to flash) scores 0 points instead of disappearing — "no utility used" is a
    fact about the match, not missing data, and the page must never show a dash for it. A column
    the bundle does not have at all is still skipped (an old bundle / a demo without the tables).
    """
    total = weight = 0.0
    seen = 0
    for column, column_weight, zero, hundred in components:
        if column not in row:
            continue
        value = points(_num(row.get(column)), zero, hundred)
        if value is None:
            if not missing_zero:
                continue
            value = 0.0
        total += value * column_weight
        weight += column_weight
        seen += 1
    if seen < MIN_COMPONENTS or weight <= 0:
        return None
    return round(total / weight, 1)


def _ratio(row: dict, numerator: str, denominator: str) -> float | None:
    num, den = _num(row.get(numerator)), _num(row.get(denominator))
    return None if num is None or den is None or den <= 0 else num / den


def utility_score(row: dict) -> float | None:
    if (_num(row.get("rounds")) or 0) < MIN_ROUNDS:
        return None
    # "unused utility on death" is NaN when the player never died: that is not "wasted $500 on
    # every death", it is a component without a denominator, so it drops out (review R191).
    row = dict(row)
    if _num(row.get("unused_utility_on_death_avg")) is None:
        row.pop("unused_utility_on_death_avg", None)
    return composite(row, UTILITY_COMPONENTS, missing_zero=True)


def positioning_row(row: dict) -> dict:
    """The two trade ratios the positioning score needs.

    A ratio is only a component when its source columns are there: counts of 0 still mean "no
    opportunity" (0 points), but a row from an old bundle without the counts is missing data and
    must stay missing (review R188).
    """
    out = dict(row)
    if "trade_kills_succeed" in row and "trade_kill_opportunities" in row:
        out["trade_success_pct"] = _ratio(row, "trade_kills_succeed", "trade_kill_opportunities")
    if "traded_deaths_succeed" in row and "traded_death_opportunities" in row:
        out["traded_death_pct"] = _ratio(row, "traded_deaths_succeed", "traded_death_opportunities")
    return out


def positioning_score(row: dict) -> float | None:
    if (_num(row.get("rounds")) or 0) < MIN_ROUNDS:
        return None
    return composite(positioning_row(row), POSITIONING_COMPONENTS, missing_zero=True)


# ------------------------------------------------------------------ ± ratings

# Clutching: a win is worth the number of enemies it was won against; a loss / a save costs a
# little. Mean per round played, so the value reads like the other ± ratings.
CLUTCH_POINTS = {"saved": -0.5, "lost": -1.0}


def clutch_rating(clutches: pd.DataFrame, rounds_by_player: dict[str, int]) -> pd.Series:
    """± points per round from the clutches table (won × vs_n, lost −1, saved −0.5)."""
    totals: dict[str, float] = {}
    if clutches is not None and len(clutches):
        for row in clutches.itertuples(index=False):
            sid = str(row.steam_id)
            outcome = str(row.outcome)
            earned = (max(1, int(row.vs_n or 1)) if outcome == "won"
                      else CLUTCH_POINTS.get(outcome, 0.0))
            totals[sid] = totals.get(sid, 0.0) + earned
    out = {}
    for sid, rounds in rounds_by_player.items():
        out[sid] = round(totals.get(sid, 0.0) / rounds, 2) if rounds else None
    return pd.Series(out, dtype="float64")


def opening_rating(row: dict) -> float | None:
    """± per round: an opening kill +1, an opening death −1, a traded opening death −0.5.

    A missing column is missing data (None), never "lost every duel" (review R189): the counts
    come from the pipeline's own columns, and a stored match can be reconstructed from the
    percentage *with its denominator* (`backfill` passes the matching attempts/losses).
    """
    rounds = _num(row.get("rounds")) or 0
    attempts = _num(row.get("opening_attempts"))
    if attempts is None:
        return None
    wins = _num(row.get("opening_wins"))
    if wins is None and attempts == 0:
        wins = 0.0                       # no duel: nothing to win (review R220)
    if wins is None:
        success = _num(row.get("opening_success_pct"))
        if success is None:
            return None
        wins = attempts * success
    if rounds < 1:
        return None
    losses = max(0.0, attempts - wins)
    traded = _num(row.get("opening_deaths_traded"))
    if traded is None and losses == 0:
        traded = 0.0                     # no opening death: nothing to trade (review R220)
    if traded is None:
        traded_pct = _num(row.get("opening_traded_pct"))
        if traded_pct is None:
            return None
        traded = losses * traded_pct
    traded = min(losses, max(0.0, traded))
    untraded = max(0.0, losses - traded)
    return round((wins - untraded * 1.0 - traded * 0.5) / rounds, 2)


def rating_scores(metrics: pd.DataFrame, clutches: pd.DataFrame) -> pd.DataFrame:
    """-> the four rating columns for every player of `metrics` (index = steam_id)."""
    rounds = {str(sid): int(value or 0) for sid, value in metrics["rounds"].items()}
    rows = metrics.to_dict("index")
    out = pd.DataFrame(index=metrics.index)
    out["utility_score"] = pd.Series(
        {sid: utility_score(row) for sid, row in rows.items()}, dtype="float64")
    out["positioning_score"] = pd.Series(
        {sid: positioning_score(row) for sid, row in rows.items()}, dtype="float64")
    out["clutch_rating"] = clutch_rating(clutches, rounds).reindex(out.index).astype("float64")
    out["opening_rating"] = pd.Series(
        {sid: opening_rating(row) for sid, row in rows.items()}, dtype="float64")
    # a player with no clutch at all has no clutching contribution: 0, never a dash
    out["clutch_rating"] = out["clutch_rating"].fillna(0.0)
    return out


def backfill(matches_jsonb: dict, rounds: int | None = None) -> dict[str, float | None]:
    """Missing 0–100 / ± scores for a match stored before they existed (read-only backfill).

    The metric jsonb of an old match has every input of Utility / Positioning / Opening Duels, so
    those three are computed on the way out with the same functions the pipeline uses — the
    Matches table and the profile card never show "–" just because the row predates the metric.
    `rounds` is the player's rounds played (the rating's divisor); the opening counts are rebuilt
    from the metric's **own denominator**, not from it, because `opening_attempt_pct` divides by
    the match's rounds (review R190). Clutching needs the per-clutch `vs_n` (only the `clutches`
    table has it), so it is not guessed: it comes back from a recompute of that match.
    """
    values: dict[str, float | None] = {}
    nums: dict[str, float] = {}
    dens: dict[str, float] = {}
    for metric_id, triple in (matches_jsonb or {}).items():
        value = triple[0] if isinstance(triple, (list, tuple)) and triple else triple
        values[metric_id] = float(value) if isinstance(value, (int, float)) else None
        if isinstance(triple, (list, tuple)) and len(triple) == 3:
            if isinstance(triple[1], (int, float)):
                nums[metric_id] = float(triple[1])
            if isinstance(triple[2], (int, float)):
                dens[metric_id] = float(triple[2])
    if values.get("rounds") is None and rounds:
        values["rounds"] = float(rounds)
    # rebuild the opening counts: the pct's numerator IS the count, also when its denominator is 0
    # (no duel / no opening death stores [null, 0, 0] - review R220); old rows without num fall
    # back to value x den
    for count, pct in (("opening_attempts", "opening_attempt_pct"),
                       ("opening_wins", "opening_success_pct"),
                       ("opening_deaths_traded", "opening_traded_pct")):
        if values.get(count) is not None:
            continue
        if pct in nums:
            values[count] = nums[pct]
        elif values.get(pct) is not None and dens.get(pct):
            values[count] = values[pct] * dens[pct]
    out: dict[str, float | None] = {}
    if values.get("utility_score") is None:
        out["utility_score"] = utility_score(values)
    if values.get("positioning_score") is None:
        out["positioning_score"] = positioning_score(values)
    if values.get("opening_rating") is None:
        out["opening_rating"] = opening_rating(values)
    return out
