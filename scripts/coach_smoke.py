"""Phase 4 smoke test: one real Gemini turn through the coach loop (NOT part of pytest).

Run by hand, because it needs a real `GEMINI_API_KEY` and spends free-tier quota (coach.md §9):

    python scripts/coach_smoke.py                          # model check + one chat turn
    python scripts/coach_smoke.py --list-models             # only check the model name
    python scripts/coach_smoke.py --model gemini-2.0-flash  # try another model id
    python scripts/coach_smoke.py --bundle data/bundles/<stem> --question "..."

It checks two things the mock tests cannot:
 1. `COACH_MODEL` is a model id this key may use on the free tier (`models.get`)
 2. a full turn works end to end: system prompt + the provider's tool calls + our tools +
    the streamed answer, over `MatchData.from_bundle` (no DB, no R2)
The API key is never printed, and provider error text is scrubbed of it before printing.

Exit codes: 0 ok, 1 provider / model problem, 2 setup problem (no key, no bundle).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

DEFAULT_QUESTION = ("Which player had the highest ADR in this match, and how does it compare "
                    "with the team average? Use numbers from the data.")


def _scrub(text: str, secret: str) -> str:
    return text.replace(secret, "<GEMINI_API_KEY>") if secret else text


def _default_bundle() -> Path | None:
    base = ROOT / "data" / "bundles"
    if not base.is_dir():
        return None
    found = sorted(p for p in base.iterdir() if (p / "manifest.json").is_file())
    return found[0] if found else None


def check_model(client, model: str, secret: str) -> bool:
    """`models.get` — the cheapest way to prove the id exists for this key / tier."""
    try:
        info = client.models.get(model=model)
    except Exception as exc:  # noqa: BLE001 - any failure means "not usable here"
        print(f"model {model!r}: FAILED ({type(exc).__name__}: {_scrub(str(exc), secret)})")
        try:
            names = [m.name for m in client.models.list()][:40]
        except Exception as exc2:  # noqa: BLE001
            print(f"  model list also failed: {type(exc2).__name__}: "
                  f"{_scrub(str(exc2), secret)}")
            return False
        print("  models this key can see (first 40):", ", ".join(names) or "(none)")
        return False
    print(f"model {model!r}: ok — display {info.display_name!r}, input limit "
          f"{getattr(info, 'input_token_limit', None)}, output limit "
          f"{getattr(info, 'output_token_limit', None)}")
    return True


def run_turn(settings, model: str, bundle: Path, question: str) -> int:
    from iaserver.coach import service
    from iaserver.coach.data import MatchData
    from iaserver.coach.llm import GeminiProvider, ProviderError

    key = settings.gemini_api_key.get_secret_value()
    provider = GeminiProvider(key, model)
    data = MatchData.from_bundle(bundle)
    limits = service.ChatLimits(max_output_tokens=settings.coach_max_output_tokens,
                                timeout=settings.coach_timeout_seconds,
                                max_tool_rounds=settings.coach_max_tool_rounds,
                                max_history=settings.coach_max_history)
    outcome = service.ChatOutcome()
    started = time.monotonic()
    print(f"\nbundle {bundle.name}: {data.match.get('map')} "
          f"{data.match.get('score_a')}:{data.match.get('score_b')}, "
          f"{len(data.players)} players, kills={data.kills is not None}")
    print(f"question: {question}\n--- answer ---")
    tools_used: list[str] = []
    try:
        for event, payload in service.chat_events(data, provider, question, None,
                                                  coach_name=settings.coach_name,
                                                  limits=limits, outcome=outcome):
            if event == "meta":
                print(f"[meta] coach={payload['coach']} model={payload['model']} "
                      f"you={payload['you']}")
            elif event == "tool":
                tools_used.append(payload["name"])
                print(f"[tool] {payload['name']}")
            elif event == "delta":
                print(payload["text"], end="", flush=True)
            elif event == "error":
                print(f"\n[error] {payload['code']}: {payload['message']}")
    except ProviderError as exc:
        print(f"\n[provider error] {exc.code}: {_scrub(str(exc), key)}")
        return 1
    seconds = time.monotonic() - started
    print(f"\n--- end ({seconds:.1f}s) ---")
    print(f"status={outcome.status} tools={tools_used or '[]'} "
          f"tokens in/out={outcome.input_tokens}/{outcome.output_tokens}")
    return 0 if outcome.status == "done" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=None, help="default: COACH_MODEL from settings")
    parser.add_argument("--bundle", default=None, help="bundle folder (default: first in "
                                                       "data/bundles)")
    parser.add_argument("--question", default=DEFAULT_QUESTION)
    parser.add_argument("--list-models", action="store_true",
                        help="only check the model id, do not generate")
    args = parser.parse_args(argv)

    from iaserver.core.settings import get_settings

    settings = get_settings()
    key = settings.gemini_api_key.get_secret_value()
    if not key:
        print("GEMINI_API_KEY is not set (in .env) — nothing to smoke test")
        return 2
    # `get_settings` loads `.env`: this only prints whether a key exists, never its value
    print(f"GEMINI_API_KEY: set ({len(key)} chars)")
    model = args.model or settings.coach_model
    print(f"COACH_PROVIDER={settings.coach_provider} COACH_MODEL={model}")

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        print("google-genai is not installed: `pip install -e .[api]`")
        return 2

    client = genai.Client(api_key=key,
                          http_options=types.HttpOptions(
                              timeout=int(settings.coach_timeout_seconds * 1000)))
    if not check_model(client, model, key):
        return 1
    if args.list_models:
        return 0

    bundle = Path(args.bundle) if args.bundle else _default_bundle()
    if bundle is None or not (bundle / "manifest.json").is_file():
        print("no bundle: build one with `python -m iaserver bundle <demo>`")
        return 2
    try:
        return run_turn(settings, model, bundle, args.question)
    except ProviderError as exc:  # defensive: run_turn handles its own
        print(f"provider error {exc.code}: {_scrub(str(exc), key)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
