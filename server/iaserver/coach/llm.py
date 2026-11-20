"""Provider-switchable LLM layer (coach.md §2).

Every provider turns (system, messages, tools) into a stream of `LLMEvent`s. The chat loop in
`service.py` only sees these types, so switching provider is a settings change
(`COACH_PROVIDER`, `COACH_MODEL`). `FakeProvider` replays a script for the tests.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from iaserver.core.settings import Settings


# ------------------------------------------------------------------ messages / tools
@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    # Gemini 3.x requires the thought signature of a function-call part to be sent back with it
    thought_signature: bytes | None = None


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str            # JSON text


@dataclass
class Message:
    role: str               # "user" | "assistant" | "tool"
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]   # JSON schema (type: object)


# ------------------------------------------------------------------ events
@dataclass
class TextDelta:
    text: str


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class Finish:
    reason: str = "stop"


LLMEvent = TextDelta | ToolCall | Usage | Finish


class ProviderError(RuntimeError):
    """Provider failed. `code` is safe to show the user; the message is for logs only."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


class LLMProvider(Protocol):
    name: str
    model: str

    def generate(self, *, system: str, messages: list[Message], tools: list[ToolSpec],
                 max_output_tokens: int, thinking_budget: int = 0,
                 timeout: float) -> Iterator[LLMEvent]: ...


# ------------------------------------------------------------------ fake (tests)
@dataclass
class FakeTurn:
    """One provider call: text chunks and/or tool calls, then usage."""
    text: list[str] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 10
    output_tokens: int = 5
    error: str | None = None     # raise ProviderError(error) instead


class FakeProvider:
    """Replays `turns` in order and records every request (system, messages, tools)."""

    name = "fake"

    def __init__(self, turns: list[FakeTurn] | None = None, model: str = "fake-1"):
        self.turns = list(turns or [FakeTurn(text=["ok"])])
        self.model = model
        self.requests: list[dict[str, Any]] = []

    def generate(self, *, system, messages, tools, max_output_tokens, thinking_budget=0, timeout):
        self.requests.append({"system": system, "messages": [_copy_msg(m) for m in messages],
                              "tools": [t.name for t in tools],
                              "max_output_tokens": max_output_tokens,
                              "thinking_budget": thinking_budget, "timeout": timeout})
        turn = self.turns.pop(0) if self.turns else FakeTurn(text=["(no more turns)"])
        if turn.error:
            raise ProviderError(turn.error, f"fake provider error {turn.error}")
        for chunk in turn.text:
            yield TextDelta(chunk)
        for call in turn.tool_calls:
            yield ToolCall(name=call.name, args=dict(call.args), id=call.id)
        yield Usage(turn.input_tokens, turn.output_tokens)
        yield Finish("tool_calls" if turn.tool_calls else "stop")

    def seen_text(self) -> str:
        """Everything the provider was sent (system + messages + tool results) as one string."""
        parts = []
        for req in self.requests:
            parts.append(req["system"])
            for m in req["messages"]:
                parts.append(m.text)
                parts.extend(json.dumps(c.args, ensure_ascii=False) for c in m.tool_calls)
                parts.extend(r.content for r in m.tool_results)
        return "\n".join(parts)


def _copy_msg(m: Message) -> Message:
    return Message(m.role, m.text, list(m.tool_calls), list(m.tool_results))


# ------------------------------------------------------------------ Gemini
def build_config(types, *, system: str, tools: list[ToolSpec], max_output_tokens: int,
                 thinking_budget: int = 0):
    """GenerateContentConfig with the answer budget and the thinking budget kept apart.

    The Gemini API counts thinking tokens inside `max_output_tokens`, so when a thinking budget
    is set the request asks for `answer + thinking` and the answer still gets its full budget
    (coach.md §2; without this, a thinking model truncates the reply — eval E08, 2026-11-21).
    """
    thinking = max(0, int(thinking_budget or 0))
    options = dict(
        system_instruction=system,
        max_output_tokens=max_output_tokens + thinking,
        temperature=0.4,
        tools=[types.Tool(function_declarations=[
            types.FunctionDeclaration(name=t.name, description=t.description,
                                      parameters_json_schema=t.parameters)
            for t in tools])] if tools else None,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    if thinking:
        options["thinking_config"] = types.ThinkingConfig(thinking_budget=thinking)
    return types.GenerateContentConfig(**options)


class GeminiProvider:
    """Google Gemini through `google-genai` (free tier during the beta, backend.md §0)."""

    name = "gemini"

    def __init__(self, api_key: str, model: str):
        if not api_key:
            raise ProviderError("provider_unavailable", "GEMINI_API_KEY is not set")
        try:
            from google import genai  # noqa: F401
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise ProviderError("provider_unavailable", "google-genai is not installed") from exc
        self._api_key = api_key
        self.model = model

    def _contents(self, messages: list[Message]):
        from google.genai import types

        contents = []
        for m in messages:
            if m.role == "user":
                contents.append(types.Content(role="user", parts=[types.Part(text=m.text)]))
            elif m.role == "assistant":
                parts = [types.Part(text=m.text)] if m.text else []
                parts += [types.Part(function_call=types.FunctionCall(name=c.name, args=c.args),
                                     thought_signature=c.thought_signature)
                          for c in m.tool_calls]
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
            elif m.role == "tool":
                parts = [types.Part(function_response=types.FunctionResponse(
                    name=r.name, response={"result": json.loads(r.content)}))
                    for r in m.tool_results]
                contents.append(types.Content(role="user", parts=parts))
        return contents

    def generate(self, *, system, messages, tools, max_output_tokens, thinking_budget=0, timeout):
        from google import genai
        from google.genai import errors, types

        client = genai.Client(api_key=self._api_key,
                              http_options=types.HttpOptions(
                                  # google-genai defaults to v1, which rejects
                                  # `system_instruction` / function declarations with
                                  # "Developer instruction is not enabled for api version v1"
                                  # (smoke test 2026-11-21). v1beta is the documented surface for
                                  # both, on the free tier too.
                                  api_version="v1beta",
                                  timeout=int(timeout * 1000)))
        config = build_config(types, system=system, tools=tools,
                              max_output_tokens=max_output_tokens,
                              thinking_budget=thinking_budget)
        usage = Usage()
        calls = 0
        try:
            stream = client.models.generate_content_stream(
                model=self.model, contents=self._contents(messages), config=config)
            for chunk in stream:
                meta = getattr(chunk, "usage_metadata", None)
                if meta is not None:
                    usage = Usage(int(meta.prompt_token_count or 0),
                                  int((meta.candidates_token_count or 0)
                                      + (getattr(meta, "thoughts_token_count", 0) or 0)))
                for cand in chunk.candidates or []:
                    content = cand.content
                    for part in (content.parts if content and content.parts else []):
                        if getattr(part, "thought", False):
                            continue
                        if part.function_call is not None:
                            calls += 1
                            yield ToolCall(name=part.function_call.name,
                                           args=dict(part.function_call.args or {}),
                                           thought_signature=getattr(part, "thought_signature",
                                                                     None))
                        elif part.text:
                            yield TextDelta(part.text)
        except errors.APIError as exc:
            code = getattr(exc, "code", 0) or 0
            if code == 429:
                # a daily quota must stop an eval run instead of being retried (free tier)
                text = str(exc).lower()
                daily = any(key in text for key in ("per day", "perday", "daily"))
                raise ProviderError("provider_quota_daily" if daily else "provider_quota",
                                    str(exc)) from exc
            if code in (401, 403):
                raise ProviderError("provider_unavailable", str(exc)) from exc
            raise ProviderError("provider_error", str(exc)) from exc
        except TimeoutError as exc:
            raise ProviderError("provider_timeout", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - network errors from httpx etc.
            name = type(exc).__name__.lower()
            if "timeout" in name:
                raise ProviderError("provider_timeout", str(exc)) from exc
            raise ProviderError("provider_error", f"{type(exc).__name__}: {exc}") from exc
        yield usage
        yield Finish("tool_calls" if calls else "stop")


def get_provider(settings: Settings) -> LLMProvider:
    name = (settings.coach_provider or "gemini").lower()
    if name == "fake":
        return FakeProvider()
    if name == "gemini":
        return GeminiProvider(settings.gemini_api_key.get_secret_value(), settings.coach_model)
    raise ProviderError("provider_unavailable", f"unknown COACH_PROVIDER {name!r}")
