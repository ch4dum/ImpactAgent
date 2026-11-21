"""Chat loop, quota and usage (coach.md §1, §6).

`chat_events` is a plain generator of (event, data) pairs so it can be tested without HTTP;
the route turns it into Server-Sent Events.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

from iaserver.coach import persona, tools
from iaserver.coach.data import MatchData, clean_name
from iaserver.coach.llm import (Finish, LLMProvider, Message, ProviderError, TextDelta, ToolCall,
                                ToolResult, Usage)

MAX_MESSAGE_CHARS = 2000
MAX_HISTORY_CHARS = 4000

FINAL_NUDGE = (
    "The tool budget is used. Answer now from the data you already have, in the user's language. "
    "Lead with the one or two problems, ordered by win-probability impact. If something is still "
    "missing, add one short sentence saying what you could not check. Do not call tools."
)
CAP_FALLBACK = (
    "I used my analysis budget on this question before I could finish it. Ask about one round, "
    "one death or one buy and I can answer that directly."
)


@dataclass
class ChatLimits:
    max_output_tokens: int = 1024
    thinking_budget: int = 0
    timeout: float = 45.0
    max_tool_rounds: int = 4
    max_history: int = 12


@dataclass
class ChatOutcome:
    status: str = "running"          # done | failed | timeout
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    tool_rounds: int = 0             # provider turns with at least one tool call
    error_code: str | None = None


def history_messages(history: list[dict] | None, max_history: int) -> list[Message]:
    """Client-sent history: plain text only, user / assistant roles, newest `max_history`."""
    out = []
    for item in (history or [])[-max_history:]:
        role = item.get("role")
        text = str(item.get("text") or "")[:MAX_HISTORY_CHARS]
        if role in ("user", "assistant") and text.strip():
            out.append(Message(role=role, text=text))
    return out


def chat_events(data: MatchData, provider: LLMProvider, message: str,
                history: list[dict] | None, *, coach_name: str, limits: ChatLimits,
                outcome: ChatOutcome) -> Iterator[tuple[str, dict[str, Any]]]:
    """Run one user message to completion. Fills `outcome` as it goes (for coach_usage)."""
    name = clean_name(coach_name) or "Agent"
    system = persona.system_prompt(data, name, message=str(message)[:MAX_MESSAGE_CHARS])
    messages = history_messages(history, limits.max_history)
    messages.append(Message(role="user",
                            text=persona.with_language_hint(str(message)[:MAX_MESSAGE_CHARS])))
    specs = tools.specs()
    deadline = time.monotonic() + limits.timeout
    yield "meta", {"coach": name, "model": provider.model, "you": data.you}
    try:
        for round_no in range(max(0, limits.max_tool_rounds) + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderError("provider_timeout", "deadline passed")
            last_round = round_no >= limits.max_tool_rounds
            if last_round:
                # cap reached: no more tools, the model has to answer from what it has
                messages.append(Message(role="user", text=FINAL_NUDGE))
            text_parts: list[str] = []
            calls: list[ToolCall] = []
            for ev in provider.generate(system=system, messages=messages,
                                        tools=[] if last_round else specs,
                                        max_output_tokens=limits.max_output_tokens,
                                        thinking_budget=limits.thinking_budget,
                                        timeout=remaining):
                if time.monotonic() > deadline:
                    raise ProviderError("provider_timeout", "deadline passed while streaming")
                if isinstance(ev, TextDelta) and ev.text:
                    text_parts.append(ev.text)
                    yield "delta", {"text": ev.text}
                elif isinstance(ev, ToolCall):
                    calls.append(ev)
                elif isinstance(ev, Usage):
                    outcome.input_tokens += ev.input_tokens
                    outcome.output_tokens += ev.output_tokens
                elif isinstance(ev, Finish):
                    pass
            if calls and not last_round:
                outcome.tool_rounds += 1
                messages.append(Message(role="assistant", text="".join(text_parts),
                                        tool_calls=calls))
                results = []
                for call in calls:
                    outcome.tool_calls += 1
                    yield "tool", {"name": call.name}
                    results.append(ToolResult(call.id, call.name,
                                              tools.run_tool(data, call.name, call.args)))
                messages.append(Message(role="tool", tool_results=results))
                continue
            if not text_parts:
                # an empty final turn still ends with a human sentence, never a stream error
                yield "delta", {"text": CAP_FALLBACK if last_round else
                                "I could not answer that from this match. Try asking about a "
                                "round, a death or a buy."}
            outcome.status = "done"
            yield "done", {"usage": {"input_tokens": outcome.input_tokens,
                                     "output_tokens": outcome.output_tokens,
                                     "tool_calls": outcome.tool_calls}}
            return
        # unreachable: the loop always returns on its last iteration
        outcome.status = "done"
        yield "done", {"usage": {"input_tokens": outcome.input_tokens,
                                 "output_tokens": outcome.output_tokens,
                                 "tool_calls": outcome.tool_calls}}
    except ProviderError as exc:
        outcome.status = "timeout" if exc.code == "provider_timeout" else "failed"
        outcome.error_code = exc.code
        yield "error", {"code": exc.code, "message": ERROR_TEXT.get(exc.code, "coach error")}


ERROR_TEXT = {
    "provider_unavailable": "The coach is not available right now. Try again in a few minutes.",
    "provider_quota": "The coach is busy right now. Try again in a minute.",
    "provider_quota_daily": "The coach has reached its daily limit. Try again tomorrow.",
    "provider_timeout": "The coach took too long to answer. Ask a narrower question.",
    "provider_error": "The coach could not answer this time. Try again.",
    "too_many_tool_rounds": "The coach needed too many steps. Ask about one round at a time.",
}


# ------------------------------------------------------------------ quota / usage (coach_usage)
class QuotaExceeded(RuntimeError):
    def __init__(self, used: int, limit: int, resets_at: datetime | None):
        super().__init__("coach quota exceeded")
        self.used, self.limit, self.resets_at = used, limit, resets_at


def usage_today(db: psycopg.Connection, user_id, limit: int) -> dict:
    row = db.execute(
        "select count(*) as n, min(created_at) as first from coach_usage "
        "where user_id = %s and created_at > now() - interval '24 hours'", (user_id,)).fetchone()
    first = row["first"]
    resets = (first + timedelta(hours=24)) if first and row["n"] >= limit else None
    return {"used": int(row["n"]), "limit": limit,
            "resets_at": resets.isoformat() if resets else None}


def reserve(db: psycopg.Connection, user_id, match_id, *, limit: int, provider: str,
            model: str) -> int:
    """Count + insert in one transaction under a per-user advisory lock (no race past the
    limit). -> coach_usage.id. Raises QuotaExceeded."""
    with db.transaction():
        db.execute("select pg_advisory_xact_lock(hashtext('coach:' || %s::text))", (str(user_id),))
        used = usage_today(db, user_id, limit)
        if used["used"] >= limit:
            first = db.execute(
                "select min(created_at) as first from coach_usage where user_id = %s "
                "and created_at > now() - interval '24 hours'", (user_id,)).fetchone()["first"]
            raise QuotaExceeded(used["used"], limit,
                                (first + timedelta(hours=24)) if first else None)
        row = db.execute(
            "insert into coach_usage (user_id, match_id, provider, model, status) "
            "values (%s, %s, %s, %s, 'running') returning id",
            (user_id, match_id, provider, model)).fetchone()
    return int(row["id"])


def finish(db: psycopg.Connection, usage_id: int, outcome: ChatOutcome, latency_ms: int) -> None:
    status = outcome.status if outcome.status in ("done", "failed", "timeout") else "failed"
    with db.transaction():
        db.execute(
            "update coach_usage set status = %s, input_tokens = %s, output_tokens = %s, "
            "tool_calls = %s, error_code = %s, latency_ms = %s, finished_at = now() "
            "where id = %s",
            (status, outcome.input_tokens, outcome.output_tokens, outcome.tool_calls,
             outcome.error_code or (None if status == "done" else "aborted"), latency_ms,
             usage_id))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
