"""Eval runner (coach.md §10): ask each question, check the answer with plain rules.

    python -m tests.coach_eval.run --provider fake      # plumbing only (checks usually fail)
    python -m tests.coach_eval.run --provider gemini    # real answers, needs GEMINI_API_KEY
    python -m tests.coach_eval.run --only dust2-adr-top
    python -m tests.coach_eval.run --bundle data/bundles/<stem>   # one bundle for all questions

No DB and no R2: `MatchData.from_bundle` builds the same redacted object the API uses, so a
bundle under `data/bundles/` is enough. A report is written to `data/coach_eval/<time>.json`
(gitignored). Rules are deliberately crude — substring lists, the metric numbers the answer must
cite, and the language of the answer. They are a scaffold for the owner's real questions.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

THAI = re.compile(r"[\u0E00-\u0E7F]")


@dataclass
class Result:
    id: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    answer: str = ""
    tools: list[str] = field(default_factory=list)
    status: str = ""
    seconds: float = 0.0


def _number_forms(value: object) -> list[str]:
    """Ways a model may print one metric value (also as a percentage: 0.7 -> 70)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return []
    forms = {f"{value:.4f}", f"{value:.3f}", f"{value:.2f}", f"{value:.1f}",
             f"{value:.0f}", f"{value * 100:.1f}", f"{value * 100:.0f}"}
    out = set()
    for form in forms:
        out.add(form.rstrip("0").rstrip(".") if "." in form else form)
    return sorted(x for x in out if x)


def check_answer(expect, answer: str, numbers: dict[str, object], lang: str = "en") -> list[str]:
    """-> list of failed rules (empty = pass). `numbers` maps metric id -> expected value."""
    failures = []
    low = answer.lower()
    for phrase in expect.must_mention:
        if phrase.lower() not in low:
            failures.append(f"missing {phrase!r}")
    for phrase in expect.must_not:
        if phrase.lower() in low:
            failures.append(f"forbidden {phrase!r}")
    for metric_id in expect.numbers_from:
        value = numbers.get(metric_id)
        if value is None:
            failures.append(f"no value for metric {metric_id!r} in the match data")
        elif not any(form in answer for form in _number_forms(value)):
            failures.append(f"metric {metric_id!r} value {value!r} not cited")
    has_thai = bool(THAI.search(answer))
    if lang == "th" and not has_thai:
        failures.append("answer is not in Thai")
    if lang == "en" and has_thai:
        failures.append("answer is not in English")
    return failures


def run_question(data, provider, question, *, coach_name: str, limits) -> Result:
    """One question through the real chat loop; collects the answer and checks the rules."""
    from iaserver.coach import service

    started = time.monotonic()
    outcome = service.ChatOutcome()
    tools_used: list[str] = []
    parts: list[str] = []
    for event, payload in service.chat_events(data, provider, question.question, None,
                                              coach_name=coach_name, limits=limits,
                                              outcome=outcome):
        if event == "tool":
            tools_used.append(payload["name"])
        elif event == "delta":
            parts.append(payload["text"])
        elif event == "error":
            parts.append(f"\n[error {payload['code']}]")
    answer = "".join(parts).strip()
    numbers = {}
    if question.player:
        player = data.player(question.player)
        if player is not None:
            numbers = {mid: data.metric_value(player, mid) for mid in question.expect.numbers_from}
    failures = check_answer(question.expect, answer, numbers, question.lang)
    if outcome.status != "done":
        failures.insert(0, f"coach status {outcome.status}"
                           + (f" ({outcome.error_code})" if outcome.error_code else ""))
    return Result(id=question.id, passed=not failures, failures=failures, answer=answer,
                  tools=tools_used, status=outcome.status,
                  seconds=round(time.monotonic() - started, 1))


def _provider(name: str, settings):
    from iaserver.coach.llm import FakeProvider, get_provider

    if name == "fake":
        return FakeProvider()
    return get_provider(settings.model_copy(update={"coach_provider": name}))


def _match_data(question, bundle: Path | None):
    from iaserver.coach.data import MatchData

    folder = bundle if bundle is not None else ROOT / "data" / "bundles" / question.match
    if not (folder / "manifest.json").is_file():
        return None
    return MatchData.from_bundle(folder)


def main(argv: list[str] | None = None) -> int:
    from iaserver.coach.service import ChatLimits
    from iaserver.core.settings import get_settings

    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", default="fake", choices=["fake", "gemini"])
    parser.add_argument("--questions", default=None,
                        help="question file or folder (default: tests/coach_eval/questions)")
    parser.add_argument("--bundle", default=None, help="use this bundle for every question")
    parser.add_argument("--only", action="append", default=[], help="question id (repeatable)")
    parser.add_argument("--out", default=None, help="report path (default: data/coach_eval/)")
    args = parser.parse_args(argv)

    from .loader import QuestionError, load_questions

    settings = get_settings()
    try:
        questions = load_questions(args.questions)
    except QuestionError as exc:
        print(f"question file error: {exc}")
        return 2
    if args.only:
        questions = [q for q in questions if q.id in set(args.only)]
        if not questions:
            print(f"no question matched --only {args.only}")
            return 2
    limits = ChatLimits(max_output_tokens=settings.coach_max_output_tokens,
                        timeout=settings.coach_timeout_seconds,
                        max_tool_rounds=settings.coach_max_tool_rounds,
                        max_history=settings.coach_max_history)
    bundle = Path(args.bundle) if args.bundle else None
    results: list[Result] = []
    for question in questions:
        data = _match_data(question, bundle)
        if data is None:
            result = Result(id=question.id, passed=False,
                            failures=[f"bundle not found for match {question.match!r}"])
            print(f"SKIP {question.id}: no bundle for {question.match!r}")
            results.append(result)
            continue
        result = run_question(data, _provider(args.provider, settings), question,
                              coach_name=settings.coach_name, limits=limits)
        results.append(result)
        print(f"{'PASS' if result.passed else 'FAIL'} {result.id} "
              f"({result.seconds:g}s, tools={result.tools})")
        for failure in result.failures:
            print(f"  - {failure}")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else ROOT / "data" / "coach_eval" / f"{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"provider": args.provider, "model": settings.coach_model,
                               "generated_at": stamp,
                               "results": [r.__dict__ for r in results]},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    passed = sum(r.passed for r in results)
    shown = out.relative_to(ROOT) if out.is_relative_to(ROOT) else out
    print(f"\n{passed}/{len(results)} passed -> {shown}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
