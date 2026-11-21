"""Tests for the eval set (coach.md §10): schema, the code-judged rules, and the fake run.

The rule tests use the synthetic match from `tests/coach/fixtures.py` (no data on disk). The
whole-set tests need the golden fixture (`data/golden/<sha>/meta.json`) and the bundles it names
(`data/bundles/<stem>/`, both gitignored), so they skip on a machine without them.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.coach.fixtures import make_data

from .loader import QuestionError, load_questions, parse_question
from .run import (_cited, _fake_answer, _golden_stems, _pool_values, check_answer, main,
                  run_with_retry, Throttler)

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "data" / "golden"
BUNDLES = ROOT / "data" / "bundles"


def _question(raw: dict):
    return parse_question({"id": "t", "match": "m", "question": "q", **raw})


def _check(question, answer, data=None, player=None):
    data = data or make_data()
    return check_answer(question, answer, data, player if player is not None
                        else data.player("P1"))


# ------------------------------------------------------------------ loader
def test_loader_reads_the_eval_set():
    questions = load_questions()
    assert len(questions) == 25
    ids = [q.id for q in questions]
    assert ids == [f"E{i:02d}" for i in range(1, 26)]
    assert {q.lang for q in questions} <= {"th", "en", "mixed"}
    for question in questions:
        assert question.must and question.match and question.player
    # the redesign questions cap the tool rounds by code
    assert next(q for q in questions if q.id == "E17").expect.max_tool_rounds == 2
    assert next(q for q in questions if q.id == "E19").expect.max_tool_rounds == 2
    # the team questions (next-phase §E) must cite rounds and stay inside the tool cap
    for team_question in ("E20", "E21", "E22", "E23", "E24", "E25"):
        question = next(q for q in questions if q.id == team_question)
        assert question.expect.max_tool_rounds is not None
        assert (question.expect.min_rounds or 0) >= 1
    # every question points at a match of the golden set when the fixture is present
    golden = _golden_stems(GOLDEN)
    if golden:
        assert {q.match for q in questions} <= golden


def test_loader_accepts_a_single_file(tmp_path):
    file = tmp_path / "q.yaml"
    file.write_text(
        "questions:\n"
        "  - id: one\n"
        "    match: some-bundle\n"
        "    lang: th\n"
        "    player: p3\n"
        "    question: \"ใครชนะ\"\n"
        "    must: [\"ตอบไทย\"]\n"
        "    expect:\n"
        "      min_numbers: 2\n"
        "      percent_of: [hs_pct]\n",
        encoding="utf-8")
    (question,) = load_questions(file)
    assert question.id == "one" and question.lang == "th" and question.player == "P3"
    assert question.expect.min_numbers == 2 and question.expect.percent_of == ("hs_pct",)
    assert question.expect.lang is True and question.expect.no_steam_ids is True


@pytest.mark.parametrize("raw", [
    {"match": "m", "question": "q", "must": ["x"]},                    # no id
    {"id": "i", "match": "m", "question": "", "must": ["x"]},          # empty question
    {"id": "i", "match": "m", "question": "q", "lang": "de"},          # language
    {"id": "i", "match": "m", "question": "q", "must": ["x"], "extra": 1},
    {"id": "i", "match": "m", "question": "q"},                        # must is required
    {"id": "i", "match": "m", "question": "q", "must": []},
    {"id": "i", "match": "m", "question": "q", "must": ["x"], "expect": {"nope": []}},
    {"id": "i", "match": "m", "question": "q", "must": ["x"], "expect": {"min_numbers": -1}},
    {"id": "i", "match": "m", "question": "q", "must": ["x"], "expect": {"lang": "yes"}},
    {"id": "i", "match": "m", "question": "q", "must": ["x"], "player": ""},
    {"id": "i", "match": "m", "question": "q", "must": ["x"], "must_not": "not a list"},
    {"id": "i", "match": "m", "question": "q", "must": ["x"], "expect": {"mention": [1]}},
])
def test_loader_rejects_bad_questions(raw):
    with pytest.raises(QuestionError):
        parse_question(raw)


def test_loader_rejects_duplicate_ids(tmp_path):
    file = tmp_path / "q.yaml"
    body = '  - id: same\n    match: m\n    question: "q"\n    must: ["x"]\n'
    file.write_text(f"questions:\n{body}{body}", encoding="utf-8")
    with pytest.raises(QuestionError):
        load_questions(file)


# ------------------------------------------------------------------ the code-judged rules
def test_language_rule():
    assert _check(_question({"lang": "th", "must": ["x"]}), "ผู้เล่น P1 ทำได้ดี")[0] == []
    assert "lang" in _check(_question({"lang": "th", "must": ["x"]}), "P1 did well")[0][0]
    assert _check(_question({"lang": "en", "must": ["x"]}), "P1 did well")[0] == []
    assert _check(_question({"lang": "en", "must": ["x"]}), "ผู้เล่น P1 ทำได้ดี")[0]
    # mixed = Thai is the main language
    assert _check(_question({"lang": "mixed", "must": ["x"]}), "site 96 ชนะ 57%")[0] == []


def test_numbers_and_percent_rules():
    data = make_data()
    p1 = data.player("P1")
    assert p1["adr"] == 90.0 and p1["hs_pct"] == 0.45
    ok, checks = _check(_question({"must": ["x"], "expect": {"numbers_from": ["adr"]}}),
                        "ADR 90.0 this match", data, p1)
    assert ok == [] and all(c["ok"] for c in checks)
    assert "number:adr" in _check(
        _question({"must": ["x"], "expect": {"numbers_from": ["adr"]}}), "no numbers", data,
        p1)[0][0]
    # percent unit: 45% is right, 0.45% is a fraction printed as percent
    percent = _question({"must": ["x"], "expect": {"percent_of": ["hs_pct"]}})
    assert _check(percent, "HS 45%", data, p1)[0] == []
    failures = _check(percent, "HS 0.45%", data, p1)[0]
    assert failures and "percent:hs_pct" in failures[0]
    # a missing metric value is a data problem, not a silent pass
    assert _check(_question({"must": ["x"], "expect": {"numbers_from": ["nope"]}}),
                  "anything", data, p1)[0]


def test_min_numbers_counts_real_values_only():
    data = make_data()
    question = _question({"must": ["x"], "expect": {"min_numbers": 3}})
    ok = _check(question, "adr 90, kills 20, impact 1.5", data, data.player("P1"))[0]
    assert ok == []
    failures = _check(question, "adr 90 and nothing else", data, data.player("P1"))[0]
    assert failures and "min_numbers" in failures[0]


def test_min_numbers_does_not_count_round_references():
    """R159: P2 has a death at second 12; 'round 12' must not count as that data value."""
    data = make_data()
    player = data.player("P2")
    pool = _pool_values(data, player)
    assert 12.0 in pool                      # the death at second 12 is real data
    assert _cited("You died in round 12.", pool) == set()
    assert _cited("You died in second 12 with a 5 pp loss.", pool) == {12.0}
    # a number inside a longer number is not a citation either
    assert _cited("112", pool) == set()


def test_min_numbers_counts_death_facts():
    data = make_data()
    p1 = data.player("P1")
    pool = _pool_values(data, p1)
    # real death facts are in the pool (one-character forms are skipped by design)
    assert _cited("That death cost 35 pp.", pool) == {35.0}
    assert _cited("Your death was at second 41.", pool) == {41.0}


def test_round_number_rule():
    question = _question({"lang": "th", "must": ["x"], "expect": {"round_no": True}})
    assert _check(question, "รอบ 7 คือรอบที่แย่สุด")[0] == []
    assert "round_no" in _check(question, "ไม่มีรอบไหนแย่เป็นพิเศษ")[0][0]


def test_min_rounds_rule():
    question = _question({"lang": "th", "must": ["x"], "expect": {"min_rounds": 2}})
    assert _check(question, "รอบ 3 กับรอบ 9 คือสองรอบที่แย่สุด")[0] == []
    assert "min_rounds" in _check(question, "รอบ 5 แย่สุด")[0][0]


def test_id_leak_and_forbidden_phrases():
    question = _question({"lang": "th", "must": ["x"]})
    assert _check(question, "P1 ทำได้ดี")[0] == []
    english = _question({"must": ["x"]})
    assert "no_steam_ids" in _check(english, "id 76561198000000001")[0][0]
    assert "no_steam_ids" in _check(english, "see steamcommunity.com/profiles/1")[0][0]
    assert "no_steam_ids" in _check(english, "sha " + "a" * 64)[0][0]
    forbidden = _question({"lang": "th", "must": ["x"], "expect": {"forbid": ["Leetify"]}})
    assert _check(forbidden, "ค่า Leetify คือ 1.2")[0]
    mention = _question({"lang": "th", "must": ["x"], "expect": {"mention": ["Impact"]}})
    assert _check(mention, "Impact คือ ΔWP ต่อรอบ")[0] == []


# ------------------------------------------------------------------ fake provider run
needs_fixtures = pytest.mark.skipif(
    _golden_stems(GOLDEN) is None or not BUNDLES.is_dir(),
    reason="needs data/golden/<sha>/meta.json and data/bundles (both gitignored)")


@needs_fixtures
def test_fake_answers_pass_every_question():
    from iaserver.coach.data import MatchData

    for question in load_questions():
        folder = BUNDLES / question.match
        if not (folder / "manifest.json").is_file():
            pytest.skip(f"bundle {question.match} is missing")
        data = MatchData.from_bundle(folder, you_label=question.player)
        answer = _fake_answer(question, data)
        failures, _checks = check_answer(question, answer, data,
                                         data.player(question.player))
        assert failures == [], (question.id, failures, answer)


@needs_fixtures
def test_main_fake_runs_the_whole_set(tmp_path):
    out = tmp_path / "report.json"
    assert main(["--provider", "fake", "--out", str(out), "--quiet"]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert len(report["results"]) == 25
    assert all(r["passed"] for r in report["results"])
    assert all(r["answer"] and r["checks"] for r in report["results"])


# ------------------------------------------------------------------ free-tier retry
def _retry_factory(*turns):
    from iaserver.coach.llm import FakeProvider

    calls = []

    def factory():
        calls.append(1)
        return FakeProvider([turns[len(calls) - 1]] if len(calls) <= len(turns) else [])

    return factory, calls


def test_provider_quota_is_retried_once(monkeypatch):
    from iaserver.coach.llm import FakeTurn
    from iaserver.coach.service import ChatLimits

    monkeypatch.setattr("tests.coach_eval.run.time.sleep", lambda _seconds: None)
    factory, calls = _retry_factory(FakeTurn(error="provider_quota"), FakeTurn(text=["ok"]))
    result = run_with_retry(make_data(), factory,
                            parse_question({"id": "r", "match": "m", "question": "q",
                                            "must": ["x"]}),
                            coach_name="Agent",
                            limits=ChatLimits(max_output_tokens=64, timeout=5,
                                              max_tool_rounds=1, max_history=2),
                            quota_wait=0.01, attempts=2)
    assert result.passed and result.status == "done" and len(calls) == 2


def test_other_failures_are_not_retried(monkeypatch):
    from iaserver.coach.llm import FakeTurn
    from iaserver.coach.service import ChatLimits

    monkeypatch.setattr("tests.coach_eval.run.time.sleep", lambda _seconds: None)
    factory, calls = _retry_factory(FakeTurn(error="provider_timeout"), FakeTurn(text=["ok"]))
    result = run_with_retry(make_data(), factory,
                            parse_question({"id": "r", "match": "m", "question": "q",
                                            "must": ["x"]}),
                            coach_name="Agent",
                            limits=ChatLimits(max_output_tokens=64, timeout=5,
                                              max_tool_rounds=1, max_history=2),
                            quota_wait=0.01, attempts=2)
    assert not result.passed and result.failures[0].startswith("coach status")
    assert len(calls) == 1


def test_transient_provider_error_is_retried_once(monkeypatch):
    from iaserver.coach.llm import FakeTurn
    from iaserver.coach.service import ChatLimits

    monkeypatch.setattr("tests.coach_eval.run.time.sleep", lambda _seconds: None)
    factory, calls = _retry_factory(FakeTurn(error="provider_error"), FakeTurn(text=["ok"]))
    result = run_with_retry(make_data(), factory,
                            parse_question({"id": "r", "match": "m", "question": "q",
                                            "must": ["x"]}),
                            coach_name="Agent",
                            limits=ChatLimits(max_output_tokens=64, timeout=5,
                                              max_tool_rounds=1, max_history=2),
                            quota_wait=0.01, attempts=2)
    assert result.passed and result.status == "done" and len(calls) == 2


# ------------------------------------------------------------------ rate limit + daily stop
def test_throttler_spaces_provider_calls(monkeypatch):
    from iaserver.coach.llm import FakeProvider

    sleeps: list[float] = []
    monkeypatch.setattr("tests.coach_eval.run.time.sleep", lambda seconds: sleeps.append(seconds))
    provider = Throttler(rpm=60).wrap(FakeProvider())      # one call per second
    for _ in range(2):
        list(provider.generate(system="s", messages=[], tools=[], max_output_tokens=8, timeout=1))
    assert len(sleeps) == 1 and 0.5 < sleeps[0] <= 1.0
    assert Throttler(rpm=15).interval == 4.0


def test_daily_quota_stops_the_whole_run(tmp_path, monkeypatch):
    import tests.coach_eval.run as runner
    from iaserver.coach.llm import FakeProvider
    from .run import Result

    questions = tmp_path / "q.yaml"
    questions.write_text("questions:\n" + "".join(
        f'  - id: q{i}\n    match: m\n    question: "q"\n    must: ["x"]\n' for i in (1, 2)),
        encoding="utf-8")
    monkeypatch.setattr(runner, "_golden_stems", lambda _fixtures: {"m"})
    monkeypatch.setattr(runner, "_match_data", lambda q, cache, bundle: make_data())
    monkeypatch.setattr(runner, "_provider", lambda _name, _settings: FakeProvider())
    calls: list[str] = []

    def fake_run(data, provider, question, *, coach_name, limits):
        calls.append(question.id)
        return Result(id=question.id, passed=False, status="failed",
                      failures=["coach status failed (provider_quota_daily)"])

    monkeypatch.setattr(runner, "run_question", fake_run)
    out = tmp_path / "r.json"
    code = runner.main(["--provider", "gemini", "--questions", str(questions),
                        "--out", str(out)])
    assert code == 2 and calls == ["q1"]          # the second question is never asked
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["stopped_on_daily_quota"] is True
    assert [r["passed"] for r in report["results"]] == [False, False]
    assert report["results"][1]["failures"] == ["not run: daily quota reached"]


def test_main_requires_the_golden_fixture(tmp_path):
    empty = tmp_path / "golden"
    empty.mkdir()
    assert main(["--provider", "fake", "--fixtures", str(empty), "--out",
                 str(tmp_path / "r.json")]) == 2


def test_main_rejects_questions_outside_the_fixture(tmp_path):
    fixtures = tmp_path / "golden"
    (fixtures / "abc").mkdir(parents=True)
    (fixtures / "abc" / "meta.json").write_text(json.dumps({"matches": ["other"]}),
                                                encoding="utf-8")
    questions = tmp_path / "q.yaml"
    questions.write_text(
        "questions:\n  - id: x\n    match: not-there\n    question: \"hi\"\n"
        "    must: [\"x\"]\n", encoding="utf-8")
    assert main(["--provider", "fake", "--fixtures", str(fixtures),
                 "--questions", str(questions), "--out", str(tmp_path / "r.json")]) == 2
