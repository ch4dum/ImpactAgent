"""Eval question loader (coach.md §10).

One YAML file per group of questions, each file either a list or a mapping with a `questions`
list:

    - id: dust2-adr-top
      match: 003849547149096255807_0663000482      # bundle stem under data/bundles/
      player: P1                                   # optional label the question is about
      lang: th                                     # th | en
      question: "ผู้เล่นคนไหนมี ADR สูงสุด ..."
      expect:
        must_mention: ["ADR"]
        must_not: ["Leetify"]
        numbers_from: [adr]                        # metric ids the answer must cite

The loader only validates the shape: a bad file fails loudly instead of silently scoring 0.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

QUESTIONS_DIR = Path(__file__).with_name("questions")
LANGS = ("th", "en")
_FIELDS = {"id", "match", "player", "lang", "question", "expect"}
_EXPECT_FIELDS = {"must_mention", "must_not", "numbers_from"}


class QuestionError(ValueError):
    """A question file does not match the schema above."""


@dataclass(frozen=True)
class Expect:
    must_mention: tuple[str, ...] = ()
    must_not: tuple[str, ...] = ()
    numbers_from: tuple[str, ...] = ()


@dataclass(frozen=True)
class Question:
    id: str
    match: str
    question: str
    lang: str = "en"
    player: str | None = None
    expect: Expect = field(default_factory=Expect)


def _text(raw: dict, key: str, source: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise QuestionError(f"{source}: {key!r} must be a non-empty string")
    return value.strip()


def _str_list(raw: dict, key: str, source: str) -> tuple[str, ...]:
    value = raw.get(key, [])
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        raise QuestionError(f"{source}: expect.{key} must be a list of non-empty strings")
    return tuple(x.strip() for x in value)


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
    expect_raw = raw.get("expect", {})
    if not isinstance(expect_raw, dict):
        raise QuestionError(f"{source}: expect must be a mapping")
    expect_unknown = set(expect_raw) - _EXPECT_FIELDS
    if expect_unknown:
        raise QuestionError(f"{source}: unknown expect keys {sorted(expect_unknown)}")
    return Question(
        id=_text(raw, "id", source),
        match=_text(raw, "match", source),
        question=_text(raw, "question", source),
        lang=lang,
        player=player.strip().upper() if isinstance(player, str) else None,
        expect=Expect(must_mention=_str_list(expect_raw, "must_mention", source),
                      must_not=_str_list(expect_raw, "must_not", source),
                      numbers_from=_str_list(expect_raw, "numbers_from", source)),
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
