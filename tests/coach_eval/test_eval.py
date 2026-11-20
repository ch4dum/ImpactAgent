"""Scaffold tests for the eval set (coach.md §10): loader + rules + one fake-provider run.

No bundle and no API key here: `tests/coach/fixtures.py` supplies the synthetic match, and the
real questions/bundles are exercised by `python -m tests.coach_eval.run` on the owner's machine.
"""

from __future__ import annotations

import json

import pytest

from iaserver.coach.llm import FakeProvider, FakeTurn, ToolCall
from iaserver.coach.service import ChatLimits
from tests.coach.fixtures import make_data

from .loader import Expect, QuestionError, load_questions, parse_question
from .run import check_answer, main, run_question

LIMITS = ChatLimits(max_output_tokens=256, timeout=10, max_tool_rounds=2, max_history=4)


def test_loader_reads_the_examples():
    questions = load_questions()
    assert len(questions) >= 3
    ids = [q.id for q in questions]
    assert len(ids) == len(set(ids))
    first = questions[0]
    assert first.match and first.question and first.lang in ("th", "en")
    assert first.expect.must_mention or first.expect.numbers_from


def test_loader_accepts_a_single_file(tmp_path):
    file = tmp_path / "q.yaml"
    file.write_text(
        "questions:\n"
        "  - id: one\n"
        "    match: some-bundle\n"
        "    lang: th\n"
        "    question: \"ใครชนะ\"\n"
        "    expect:\n"
        "      numbers_from: [adr]\n",
        encoding="utf-8")
    (question,) = load_questions(file)
    assert question.id == "one" and question.lang == "th" and question.player is None
    assert question.expect.numbers_from == ("adr",)


@pytest.mark.parametrize("raw", [
    {"match": "m", "question": "q"},                                  # no id
    {"id": "i", "match": "m", "question": "", "lang": "en"},          # empty question
    {"id": "i", "match": "m", "question": "q", "lang": "de"},         # language
    {"id": "i", "match": "m", "question": "q", "extra": 1},           # unknown key
    {"id": "i", "match": "m", "question": "q", "expect": {"nope": []}},
    {"id": "i", "match": "m", "question": "q", "player": ""},         # empty label
    {"id": "i", "match": "m", "question": "q", "expect": {"must_mention": "ADR"}},
])
def test_loader_rejects_bad_questions(raw):
    with pytest.raises(QuestionError):
        parse_question(raw)


def test_loader_rejects_duplicate_ids(tmp_path):
    file = tmp_path / "q.yaml"
    body = '  - id: same\n    match: m\n    question: "q"\n'
    file.write_text(f"questions:\n{body}{body}", encoding="utf-8")
    with pytest.raises(QuestionError):
        load_questions(file)


def test_check_answer_rules():
    expect = Expect(must_mention=("ADR",), must_not=("Leetify",), numbers_from=("adr",))
    assert check_answer(expect, "P1 leads with an ADR of 124.65.", {"adr": 124.65}, "en") == []
    # a percentage value may be printed as a percentage
    assert check_answer(Expect(numbers_from=("kast",)), "KAST 70%", {"kast": 0.7}, "en") == []
    failures = check_answer(expect, "He was good.", {"adr": 124.65}, "en")
    assert any("missing" in f for f in failures)
    assert any("not cited" in f for f in failures)
    assert check_answer(expect, "ADR 124.65, unlike Leetify.", {"adr": 124.65}, "en")
    assert "answer is not in Thai" in check_answer(Expect(), "ADR 124.65", {}, "th")[0]
    assert "answer is not in English" in check_answer(Expect(), "ADR 124.65 ดี", {}, "en")[0]


def test_run_question_with_fake_provider():
    data = make_data()
    value = data.metric_value(data.player("P1"), "adr")
    provider = FakeProvider([FakeTurn(text=[f"P1 has the best ADR: {value}."])])
    result = run_question(data, provider, parse_question({
        "id": "fake", "match": "m", "player": "P1", "lang": "en", "question": "Best ADR?",
        "expect": {"must_mention": ["ADR"], "numbers_from": ["adr"]}}),
        coach_name="Agent", limits=LIMITS)
    assert result.passed and result.status == "done" and result.tools == []
    assert provider.requests and provider.requests[0]["max_output_tokens"] == 256


def test_run_question_records_tools_and_failures():
    data = make_data()
    provider = FakeProvider([FakeTurn(tool_calls=[ToolCall("scoreboard", {})]),
                             FakeTurn(text=["No idea."])])
    result = run_question(data, provider, parse_question({
        "id": "fake-tool", "match": "m", "player": "P1", "lang": "en", "question": "Best ADR?",
        "expect": {"must_mention": ["ADR"], "numbers_from": ["adr"]}}),
        coach_name="Agent", limits=LIMITS)
    assert result.tools == ["scoreboard"] and not result.passed
    assert any("ADR" in f for f in result.failures)


def test_main_reports_a_missing_bundle(tmp_path):
    questions = tmp_path / "q.yaml"
    questions.write_text(
        "questions:\n  - id: no-bundle\n    match: does-not-exist\n    question: \"hi\"\n",
        encoding="utf-8")
    out = tmp_path / "report.json"
    assert main(["--provider", "fake", "--questions", str(questions), "--out", str(out)]) == 1
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["results"][0]["passed"] is False
    assert "bundle not found" in report["results"][0]["failures"][0]
