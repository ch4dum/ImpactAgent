"""Eval question loader (coach.md §10).

One YAML file per group of questions, each file either a list or a mapping with a `questions`
list:

    - id: E01
      match: 1-8020514f-b9e8-41d1-8469-a4634cbdfeb3-1-1   # bundle stem (must be in the golden set)
      player: P1                     # the label the coach is told is "you"
      lang: th                       # th | en | mixed (mixed = Thai is the main language)
      question: "แมตช์นี้ผมเล่นเป็นยังไงบ้าง สรุปสั้นๆ"
      must:                          # criteria shown next to the answer; NOT judged by code
        - "ตอบภาษาไทย"
        - "อ้างตัวเลขจริงอย่างน้อย 3 ค่า ตรงกับ MatchData"
      must_not:
        - "ตัวเลขที่ไม่มีในข้อมูล"
      expect:                        # only the rules code can check (coach.md §10)
        lang: true                   # default true
        min_numbers: 3               # at least N distinct data values cited
        numbers_from: [kd, adr]      # these metric ids / scoreboard fields must be cited
        percent_of: [hs_pct]         # must be printed as percent (0-100), not as a fraction
        round_no: true               # must name a round number of this match
        mention: ["Impact"]          # substrings that must appear
        forbid: ["Leetify"]          # substrings that must not appear
        no_steam_ids: true           # default true: no 17-digit steam id / 64-hex sha / profile link

The loader only validates the shape: a bad file fails loudly instead of silently scoring 0.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

QUESTIONS_DIR = Path(__file__).with_name("questions")
LANGS = ("th", "en", "mixed")
_FIELDS = {"id", "match", "player", "lang", "question", "must", "must_not", "expect"}
_EXPECT_FIELDS = {"lang", "mention", "forbid", "numbers_from", "min_numbers", "no_steam_ids",
                  "round_no", "min_rounds", "percent_of", "max_tool_rounds"}


class QuestionError(ValueError):
    """A question file does not match the schema above."""


@dataclass(frozen=True)
class Expect:
    """Rules the runner can judge without a human."""

    lang: bool = True
    mention: tuple[str, ...] = ()
    forbid: tuple[str, ...] = ()
    numbers_from: tuple[str, ...] = ()
    min_numbers: int = 0
    no_steam_ids: bool = True
    round_no: bool = False
    min_rounds: int = 0
    percent_of: tuple[str, ...] = ()
    max_tool_rounds: int = 0


@dataclass(frozen=True)
class Question:
    id: str
    match: str
    question: str
    lang: str = "en"
    player: str | None = None
    must: tuple[str, ...] = ()
    must_not: tuple[str, ...] = ()
    expect: Expect = field(default_factory=Expect)


def _text(raw: dict, key: str, source: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise QuestionError(f"{source}: {key!r} must be a non-empty string")
    return value.strip()


def _str_list(raw: dict, key: str, source: str, where: str = "") -> tuple[str, ...]:
    value = raw.get(key, [])
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        raise QuestionError(f"{source}: {where}{key} must be a list of non-empty strings")
    return tuple(x.strip() for x in value)


def _bool(raw: dict, key: str, source: str, default: bool) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise QuestionError(f"{source}: expect.{key} must be true / false")
    return value


def _expect(raw: object, source: str) -> Expect:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise QuestionError(f"{source}: expect must be a mapping")
    unknown = set(raw) - _EXPECT_FIELDS
    if unknown:
        raise QuestionError(f"{source}: unknown expect keys {sorted(unknown)}")
    min_numbers = raw.get("min_numbers", 0)
    if not isinstance(min_numbers, int) or isinstance(min_numbers, bool) or min_numbers < 0:
        raise QuestionError(f"{source}: expect.min_numbers must be an integer >= 0")
    min_rounds = raw.get("min_rounds", 0)
    if not isinstance(min_rounds, int) or isinstance(min_rounds, bool) or min_rounds < 0:
        raise QuestionError(f"{source}: expect.min_rounds must be an integer >= 0")
    max_tool_rounds = raw.get("max_tool_rounds", 0)
    if (not isinstance(max_tool_rounds, int) or isinstance(max_tool_rounds, bool)
            or max_tool_rounds < 0):
        raise QuestionError(f"{source}: expect.max_tool_rounds must be an integer >= 0")
    return Expect(lang=_bool(raw, "lang", source, True),
                  mention=_str_list(raw, "mention", source, "expect."),
                  forbid=_str_list(raw, "forbid", source, "expect."),
                  numbers_from=_str_list(raw, "numbers_from", source, "expect."),
                  min_numbers=min_numbers,
                  no_steam_ids=_bool(raw, "no_steam_ids", source, True),
                  round_no=_bool(raw, "round_no", source, False),
                  min_rounds=min_rounds,
                  percent_of=_str_list(raw, "percent_of", source, "expect."),
                  max_tool_rounds=max_tool_rounds)


def parse_question(raw: object, source: str = "<question>") -> Question:
    if not isinstance(raw, dict):
        raise QuestionError(f"{source}: a question must be a mapping")
    unknown = set(raw) - _FIELDS
    if unknown:
        raise QuestionError(f"{source}: unknown keys {sorted(unknown)}")
    lang = raw.get("lang", "en")
    if lang not in LANGS:
        raise QuestionError(f"{source}: lang must be one of {LANGS}, got {lang!r}")
    player = raw.get("player")
    if player is not None and (not isinstance(player, str) or not player.strip()):
        raise QuestionError(f"{source}: player must be a label like P3")
    must = _str_list(raw, "must", source)
    if not must:
        raise QuestionError(f"{source}: must needs at least one criterion")
    return Question(
        id=_text(raw, "id", source),
        match=_text(raw, "match", source),
        question=_text(raw, "question", source),
        lang=lang,
        player=player.strip().upper() if isinstance(player, str) else None,
        must=must,
        must_not=_str_list(raw, "must_not", source),
        expect=_expect(raw.get("expect"), source),
    )


def load_questions(path: str | Path | None = None) -> list[Question]:
    """Load a directory of `*.yaml` (default: `questions/`) or a single file."""
    target = Path(path) if path is not None else QUESTIONS_DIR
    files = sorted(target.glob("*.yaml")) if target.is_dir() else [target]
    if not files:
        raise QuestionError(f"no question file in {target}")
    out: list[Question] = []
    for file in files:
        try:
            doc = yaml.safe_load(file.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise QuestionError(f"{file.name}: invalid YAML: {exc}") from exc
        items = doc.get("questions") if isinstance(doc, dict) else doc
        if not isinstance(items, list) or not items:
            raise QuestionError(f"{file.name}: expected a non-empty list of questions")
        for i, item in enumerate(items):
            out.append(parse_question(item, f"{file.name}[{i}]"))
    ids = [q.id for q in out]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise QuestionError(f"duplicate question ids: {duplicates}")
    return out
