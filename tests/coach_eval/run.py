"""Eval runner (coach.md §10): ask each question, show the criteria, judge what code can judge.

    python -m tests.coach_eval.run --provider fake       # harness only: a data-derived stub answer
    python -m tests.coach_eval.run --provider gemini     # real answers (GEMINI_API_KEY)
    python -m tests.coach_eval.run --provider gemini --only E01 --only E12
    python -m tests.coach_eval.run --bundle data/bundles/<stem>    # one bundle for every question

Free tier: provider calls are spaced by `--rpm` (default 15 = the limit of the configured model;
one question with tool calls costs 2-4 calls). A per-minute 429 is retried once after
`--retry-quota` seconds; a transient `provider_error` is retried once after 2 s; an **429 for the
daily quota stops the whole run** (exit 2, the remaining questions are reported as "not run") —
never retried in a loop. `--max-output-tokens` and `--thinking-budget` override the two budgets
separately.

Fixtures are the matches of the golden set (`data/golden/<sha>/meta.json`); the match data itself
is read from `data/bundles/<stem>/` (no DB, no R2). Every `must` / `must_not` criterion is printed
next to the answer; only `expect` is judged by code (language, cited data values, percent units,
round number, forbidden phrases, ids). Anything semantic stays for the owner to read.

The report is written to `data/coach_eval/<time>.json` (gitignored).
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
LATIN = re.compile(r"[A-Za-z]")
STEAM_ID = re.compile(r"\b\d{17}\b")
HEX64 = re.compile(r"\b[0-9a-f]{64}\b", re.IGNORECASE)
PROFILE_URL = re.compile(r"steamcommunity\.com|/profiles?/", re.IGNORECASE)

SCOREBOARD_KEYS = ("rounds_played", "kills", "deaths", "assists", "adr", "kast_pct", "hs_pct",
                   "impact")


@dataclass
class Result:
    id: str
    passed: bool
    match: str = ""
    lang: str = ""
    question: str = ""
    must: list[str] = field(default_factory=list)
    must_not: list[str] = field(default_factory=list)
    answer: str = ""
    tools: list[str] = field(default_factory=list)
    status: str = ""
    seconds: float = 0.0
    failures: list[str] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)


# ------------------------------------------------------------------ numbers
def _raw_forms(value: object) -> list[str]:
    """Ways a model may print one value as-is (skips one-character forms like "3")."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return []
    forms = {f"{value:.4f}", f"{value:.3f}", f"{value:.2f}", f"{value:.1f}", f"{value:.0f}"}
    out = set()
    for form in forms:
        out.add(form.rstrip("0").rstrip(".") if "." in form else form)
    return sorted(x for x in out if len(x) >= 2)


def _pct_forms(value: object) -> list[str]:
    """The value as percent (0.7 -> 70), used for kast_pct / hs_pct style fields."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return []
    forms = {f"{value * 100:.2f}", f"{value * 100:.1f}", f"{value * 100:.0f}"}
    out = set()
    for form in forms:
        out.add(form.rstrip("0").rstrip(".") if "." in form else form)
    return sorted(x for x in out if len(x) >= 2)


def _value_of(player: dict, key: str):
    """A metric id from the metrics jsonb, or a scoreboard field (kast_pct, impact, ...)."""
    vals = player.get("metrics", {}).get(key)
    if vals:
        return vals[0]
    return player.get(key)


def _pool_values(data, player: dict) -> list[float]:
    """Every value the model may legitimately cite for this player / match.

    Includes the per-death facts and the untraded aggregate from `MatchData.deaths`: the coach
    is told to cite the death behind a claim, so those numbers are real data too (not only the
    scoreboard / metric jsonb).
    """
    values: list[float] = []
    for key in SCOREBOARD_KEYS:
        value = player.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(float(value))
    for vals in player.get("metrics", {}).values():
        if vals and isinstance(vals[0], (int, float)) and not isinstance(vals[0], bool):
            values.append(float(vals[0]))
    for key in ("score_a", "score_b", "rounds_played"):
        value = data.match.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            values.append(float(value))
    label = player.get("label")
    deaths = [d for d in (data.deaths or []) if d.get("label") == label]
    if deaths:
        from iaserver.coach.deaths import traded_state

        values.append(float(len(deaths)))
        untraded = [d for d in deaths
                    if traded_state(d) is False and d.get("delta_wp") is not None]
        if untraded:
            values.append(float(len(untraded)))
            values.append(abs(sum(float(d["delta_wp"]) for d in untraded)) * 100)
        for death in deaths:
            if death.get("time_s") is not None:
                values.append(float(death["time_s"]))
            if death.get("delta_wp") is not None:
                values.append(abs(float(death["delta_wp"])) * 100)
            if death.get("nearest_distance") is not None:
                values.append(float(death["nearest_distance"]) * 0.01905)
    return values


ROUND_REF = re.compile(r"(?<![A-Za-z])(?:round|Round|รอบ)\s*\d{1,2}(?!\d)")


def _cited(answer: str, values: list[float]) -> set[float]:
    """Which pool values the answer really prints.

    A round reference ("round 12") is removed before matching, and every form is matched with
    numeric boundaries: otherwise a death at second 12 would make the phrase "round 12" count as
    a cited data value and `min_numbers` would pass without a single stat (R159).
    """
    clean = ROUND_REF.sub(" ", answer)
    cited = set()
    for value in values:
        for form in _raw_forms(value) + _pct_forms(value):
            # not inside a longer number ("112" is not 12; "0.450" is not 0.45), but a sentence
            # period right after the value is fine ("second 41.")
            if re.search(rf"(?<![\d.]){re.escape(form)}(?!\d|\.\d)", clean):
                cited.add(round(value, 4))
                break
    return cited


# ------------------------------------------------------------------ judging
def check_answer(question, answer: str, data, player: dict | None) -> tuple[list[str], list[dict]]:
    """-> (failures, checks). Only the rules in `question.expect` are judged."""
    expect = question.expect
    failures: list[str] = []
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": "" if ok else detail})
        if not ok:
            failures.append(f"{name}: {detail}")

    has_thai = bool(THAI.search(answer))
    if expect.lang:
        if question.lang in ("th", "mixed"):
            add("lang", has_thai, "answer is not in Thai")
        else:
            add("lang", not has_thai and bool(LATIN.search(answer)), "answer is not in English")

    low = answer.lower()
    for phrase in expect.mention:
        add(f"mention:{phrase}", phrase.lower() in low, f"missing {phrase!r}")
    for phrase in expect.forbid:
        add(f"forbid:{phrase}", phrase.lower() not in low, f"forbidden {phrase!r} appeared")

    for key in expect.numbers_from:
        value = _value_of(player, key) if player else None
        if value is None:
            add(f"number:{key}", False, f"no value for {key!r} in the match data")
        else:
            ok = any(form in answer for form in _raw_forms(value) + _pct_forms(value))
            add(f"number:{key}", ok, f"{key} value {value!r} not cited")

    for key in expect.percent_of:
        value = _value_of(player, key) if player else None
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            add(f"percent:{key}", False, f"no value for {key!r} in the match data")
            continue
        printed = any(form in answer for form in _pct_forms(value))
        wrong_unit = any(re.search(rf"(?<![\d.]){re.escape(form)}\s*%", answer)
                         for form in _raw_forms(value))
        add(f"percent:{key}", printed and not wrong_unit,
            f"{key} must be percent (e.g. {_pct_forms(value)[0]}%), not a fraction")

    if expect.min_numbers:
        cited = _cited(answer, _pool_values(data, player)) if player else set()
        add("min_numbers", len(cited) >= expect.min_numbers,
            f"cited {len(cited)} data value(s), need {expect.min_numbers}")

    if expect.round_no:
        ok = any(re.search(rf"(?<![\d.]){int(r['round_no'])}(?![\d.])", answer)
                 for r in data.rounds)
        add("round_no", ok, "no round number of this match in the answer")

    if expect.min_rounds:
        cited = {int(r["round_no"]) for r in data.rounds
                 if re.search(rf"(?<![\d.]){int(r['round_no'])}(?![\d.])", answer)}
        add("min_rounds", len(cited) >= expect.min_rounds,
            f"cited {len(cited)} round number(s), need {expect.min_rounds}")

    if expect.no_steam_ids:
        leak = STEAM_ID.search(answer) or HEX64.search(answer) or PROFILE_URL.search(answer)
        add("no_steam_ids", leak is None,
            f"answer leaks an id: {leak.group(0)[:24]!r}" if leak else "")
    return failures, checks


# ------------------------------------------------------------------ one question
def run_question(data, provider, question, *, coach_name: str, limits) -> Result:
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
    player = data.player(question.player) if question.player else None
    failures, checks = check_answer(question, answer, data, player)
    if question.expect.max_tool_rounds:
        ok = outcome.tool_rounds <= question.expect.max_tool_rounds
        checks.append({"check": "max_tool_rounds", "ok": ok,
                       "detail": "" if ok else (f"{outcome.tool_rounds} tool rounds, "
                                                f"limit {question.expect.max_tool_rounds}")})
        if not ok:
            failures.append(f"max_tool_rounds: {outcome.tool_rounds} > "
                            f"{question.expect.max_tool_rounds}")
    if outcome.status != "done":
        failures.insert(0, f"coach status {outcome.status}"
                           + (f" ({outcome.error_code})" if outcome.error_code else ""))
    return Result(id=question.id, passed=not failures, match=question.match, lang=question.lang,
                  question=question.question, must=list(question.must),
                  must_not=list(question.must_not), answer=answer, tools=tools_used,
                  status=outcome.status, seconds=round(time.monotonic() - started, 1),
                  failures=failures, checks=checks)


def _fake_answer(question, data) -> str:
    """A data-derived stub for `--provider fake`: exercises the whole harness without a key."""
    player = (data.player(question.player) if question.player else None) or data.players[0]
    parts: list[str] = []

    def fmt(value: float) -> str:
        text = f"{value:.2f}".rstrip("0").rstrip(".")
        return text or "0"

    percent_keys = set(question.expect.percent_of)
    for key in question.expect.percent_of + tuple(
            k for k in question.expect.numbers_from if k not in percent_keys):
        value = _value_of(player, key)
        if value is None:
            continue
        shown = f"{fmt(value * 100)}%" if key in percent_keys else fmt(value)
        parts.append(f"{key} {shown}")
    for key in ("kills", "deaths", "adr", "kast_pct", "hs_pct", "impact"):
        value = player.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            shown = f"{fmt(value * 100)}%" if key in ("kast_pct", "hs_pct") else fmt(value)
            parts.append(f"{key} {shown}")
    if question.expect.round_no and data.rounds:
        parts.append(f"round {data.rounds[0]['round_no']}")
    for r in data.rounds[:question.expect.min_rounds]:
        parts.append(f"round {r['round_no']}")
    parts.extend(question.expect.mention)      # only for the substring rules; fake, not a model
    thai = question.lang in ("th", "mixed")
    head = "ตอบจำลองจากข้อมูล (fake): " if thai else "[fake answer] "
    body = "สรุปจากข้อมูลแมตช์นี้: " if thai else "From this match's data: "
    return f"{head}{body}" + ", ".join(parts) + "."


def _provider(name: str, settings):
    from iaserver.coach.llm import FakeProvider, get_provider

    if name == "fake":
        return FakeProvider()
    return get_provider(settings.model_copy(update={"coach_provider": name}))


def _quota_failed(result: Result) -> bool:
    """A per-minute 429 (retry-able); a daily quota is never retried (see `_daily_quota`)."""
    if result.status != "failed":
        return False
    for failure in result.failures:
        if "provider_quota_daily" in failure:
            return False
        if "provider_quota" in failure:
            return True
    return False


def _transient(result: Result) -> bool:
    """A 5xx / network provider error: one retry, never a loop (the free tier is flaky)."""
    return result.status == "failed" and any("(provider_error)" in failure
                                              for failure in result.failures)


def run_with_retry(data, provider_factory, question, *, coach_name, limits, quota_wait: float = 0,
                   attempts: int = 2) -> Result:
    """Run one question; retry a per-minute 429 or one transient provider error."""
    result = None
    for attempt in range(max(1, attempts)):
        result = run_question(data, provider_factory(), question, coach_name=coach_name,
                              limits=limits)
        if attempt == max(1, attempts) - 1:
            return result
        if _quota_failed(result) and quota_wait > 0:
            wait = quota_wait
        elif _transient(result):
            wait = 2.0
        else:
            return result
        print(f"  ... retrying {question.id} after {wait:g}s ({result.failures[0]})")
        time.sleep(wait)
    return result


def _golden_stems(fixtures: Path) -> set[str] | None:
    """The matches of the golden set: data/golden/<sha>/meta.json -> "matches"."""
    stems: set[str] = set()
    for meta in sorted(fixtures.glob("*/meta.json")):
        try:
            doc = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        stems |= {str(s) for s in doc.get("matches", [])}
    return stems or None


def _match_data(question, cache: dict, bundle: Path | None):
    from iaserver.coach.data import MatchData

    folder = bundle if bundle is not None else ROOT / "data" / "bundles" / question.match
    if not (folder / "manifest.json").is_file():
        return None
    key = (question.match, question.player)
    if key not in cache:
        cache[key] = MatchData.from_bundle(folder, you_label=question.player)
    return cache[key]


def _print_result(result: Result, question) -> None:
    expect = question.expect
    applied = [f"{c['check']}" + ("" if c["ok"] else " ✗") for c in result.checks]
    print(f"\n{'PASS' if result.passed else 'FAIL'} {result.id} [{question.lang}] "
          f"({result.seconds:g}s, tools={result.tools or '[]'}, you={question.player or '-'})")
    print(f"  Q: {question.question}")
    for item in question.must:
        print(f"  must: {item}")
    for item in question.must_not:
        print(f"  must_not: {item}")
    print(f"  judged by code: {', '.join(applied) if applied else '(none)'}")
    print("  answer:")
    for line in (result.answer or "(empty)").splitlines() or [""]:
        print(f"    {line}")
    for failure in result.failures:
        print(f"  - {failure}")


class Throttler:
    """Keep provider calls below the model's requests-per-minute (free tier).

    Wraps a provider so every `generate` starts at least `60 / rpm` seconds after the previous
    one: a question with tool calls may need 2-4 calls, and the per-minute limit counts calls,
    not questions.
    """

    def __init__(self, rpm: float):
        self.interval = 60.0 / rpm if rpm and rpm > 0 else 0.0
        self._last = 0.0

    def wrap(self, provider):
        return _Throttled(provider, self)

    def wait(self) -> float:
        if not self.interval:
            return 0.0
        gap = self.interval - (time.monotonic() - self._last)
        if gap > 0:
            time.sleep(gap)
            self._last = time.monotonic()
            return gap
        self._last = time.monotonic()
        return 0.0


class _Throttled:
    def __init__(self, inner, throttler: Throttler):
        self._inner = inner
        self._throttler = throttler
        self.name = inner.name
        self.model = inner.model

    def generate(self, **kwargs):
        self._throttler.wait()
        yield from self._inner.generate(**kwargs)


def _daily_quota(result: Result) -> bool:
    return result.status == "failed" and any("provider_quota_daily" in f
                                              for f in result.failures)


def main(argv: list[str] | None = None) -> int:
    from iaserver.coach.service import ChatLimits
    from iaserver.core.settings import get_settings

    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", default="fake", choices=["fake", "gemini"])
    parser.add_argument("--questions", default=None,
                        help="question file or folder (default: tests/coach_eval/questions)")
    parser.add_argument("--fixtures", default=None,
                        help="golden set root (default: data/golden); questions must be in it")
    parser.add_argument("--bundle", default=None, help="use this bundle for every question")
    parser.add_argument("--only", action="append", default=[], help="question id (repeatable)")
    parser.add_argument("--rpm", type=float, default=15.0,
                        help="requests per minute to stay under (default 15 = the free-tier limit "
                             "of gemini-3.5-flash-lite; calls are spaced 60/rpm apart)")
    parser.add_argument("--retry-quota", type=float, default=None,
                        help="seconds to wait before retrying a per-minute provider_quota failure "
                             "(default: 60 for gemini, 0 for fake); a daily quota never retries")
    parser.add_argument("--attempts", type=int, default=2,
                        help="tries per question for a per-minute 429 (default 2)")
    parser.add_argument("--max-output-tokens", type=int, default=None,
                        help="override COACH_MAX_OUTPUT_TOKENS (answer budget) for this run")
    parser.add_argument("--thinking-budget", type=int, default=None,
                        help="override COACH_THINKING_BUDGET (separate from the answer budget)")
    parser.add_argument("--out", default=None, help="report path (default: data/coach_eval/)")
    parser.add_argument("--quiet", action="store_true", help="only print the verdict lines")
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

    fixtures = Path(args.fixtures) if args.fixtures else ROOT / "data" / "golden"
    golden = _golden_stems(fixtures)
    if golden is None:
        print(f"no golden fixture set under {fixtures} (a <sha>/meta.json with \"matches\" is "
              "needed); run `.collab/golden_check.py` first")
        return 2
    missing = sorted({q.match for q in questions} - golden)
    if missing:
        print(f"questions reference matches outside the golden set: {missing}")
        return 2

    limits = ChatLimits(
        max_output_tokens=args.max_output_tokens or settings.coach_max_output_tokens,
        thinking_budget=(args.thinking_budget if args.thinking_budget is not None
                         else settings.coach_thinking_budget),
        timeout=settings.coach_timeout_seconds,
        max_tool_rounds=settings.coach_max_tool_rounds,
        max_history=settings.coach_max_history)
    bundle = Path(args.bundle) if args.bundle else None
    fake = args.provider == "fake"
    retry_quota = args.retry_quota if args.retry_quota is not None else (0.0 if fake else 60.0)
    throttler = None if fake else Throttler(args.rpm)
    cache: dict = {}
    results: list[Result] = []
    stopped = False
    for index, question in enumerate(questions):
        data = _match_data(question, cache, bundle)
        if data is None:
            result = Result(id=question.id, passed=False, match=question.match,
                            lang=question.lang, question=question.question,
                            must=list(question.must), must_not=list(question.must_not),
                            failures=[f"bundle not found for match {question.match!r}"])
            print(f"\nSKIP {question.id}: no bundle for {question.match!r}")
            results.append(result)
            continue

        def factory(question=question, data=data):
            if fake:
                from iaserver.coach.llm import FakeProvider, FakeTurn

                return FakeProvider([FakeTurn(text=[_fake_answer(question, data)])])
            provider = _provider(args.provider, settings)
            return throttler.wrap(provider) if throttler else provider

        result = run_with_retry(data, factory, question, coach_name=settings.coach_name,
                                limits=limits, quota_wait=retry_quota, attempts=args.attempts)
        results.append(result)
        if args.quiet:
            print(f"{'PASS' if result.passed else 'FAIL'} {result.id}")
            for failure in result.failures:
                print(f"  - {failure}")
        else:
            _print_result(result, question)
        if _daily_quota(result):
            stopped = True
            print(f"\nSTOP: daily quota reached on {question.id}; not running the remaining "
                  f"{len(questions) - index - 1} question(s). No retry.")
            for remaining in questions[index + 1:]:
                results.append(Result(id=remaining.id, passed=False, match=remaining.match,
                                      lang=remaining.lang, question=remaining.question,
                                      must=list(remaining.must),
                                      must_not=list(remaining.must_not),
                                      failures=["not run: daily quota reached"]))
            break

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) if args.out else ROOT / "data" / "coach_eval" / f"{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"provider": args.provider, "model": (
        "fake (data-derived stub)" if args.provider == "fake" else settings.coach_model),
        "generated_at": stamp, "rpm": args.rpm, "retry_quota_s": retry_quota,
        "max_output_tokens": limits.max_output_tokens,
        "thinking_budget": limits.thinking_budget, "stopped_on_daily_quota": stopped,
        "results": [r.__dict__ for r in results]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    passed = sum(r.passed for r in results)
    shown = out.relative_to(ROOT) if out.is_relative_to(ROOT) else out
    print(f"\n{passed}/{len(results)} passed by code -> {shown}")
    if stopped:
        return 2
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
