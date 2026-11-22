"""Coach endpoints (coach.md §7): chat (SSE), export, usage."""

from __future__ import annotations

import json
import logging
import time
from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from iaserver.api.deps import current_user, get_db, get_reader, optional_session_user, parse_uuid
from iaserver.api.ratelimit import client_ip, rate_key
from iaserver.api.routes.matches import _match_or_404
from iaserver.coach import export, service
from iaserver.coach.data import MatchData
from iaserver.coach.llm import ProviderError, get_provider

router = APIRouter(tags=["coach"])
logger = logging.getLogger(__name__)


class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=service.MAX_HISTORY_CHARS)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=service.MAX_MESSAGE_CHARS)
    history: list[HistoryItem] = Field(default_factory=list, max_length=40)


def _can_chat(db: psycopg.Connection, user: dict, match_id) -> bool:
    """Linked to the match, or played in it (and not redacted), or admin (coach.md §0)."""
    if user.get("is_admin"):
        return True
    row = db.execute(
        """select exists(select 1 from user_matches where user_id = %s and match_id = %s)
               or exists(select 1 from match_players where match_id = %s and steam_id = %s
                         and not redacted) as ok""",
        (user["user_id"], match_id, match_id, user.get("steam_id"))).fetchone()
    return bool(row["ok"])


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _provider(request: Request):
    factory = getattr(request.app.state, "coach_provider_factory", None)
    return factory() if factory else get_provider(request.app.state.settings)


def _is_sample_match(match_id, settings) -> bool:
    """The configured public sample (next-phase §A) — the only match anonymous chat may read."""
    wanted = (settings.sample_match_id or "").strip()
    return bool(wanted) and str(match_id) == str(wanted)


@router.post("/matches/{match_id}/chat")
def chat(match_id: str, body: ChatIn, request: Request,
         user: dict | None = Depends(optional_session_user)):
    s = request.app.state.settings
    pool = request.app.state.pool
    mid = parse_uuid(match_id, "match_id")
    anonymous = user is None
    with pool.connection() as db:
        match = _match_or_404(db, mid)
        try:
            provider = _provider(request)
        except ProviderError as exc:
            return JSONResponse({"detail": service.ERROR_TEXT.get(exc.code, "coach error"),
                                 "code": exc.code}, status_code=503)
        if anonymous:
            # The landing's sample match is readable without an account; every other match needs
            # a signed-in player / uploader. The budget leaves no `coach_usage` row.
            if not _is_sample_match(match["match_id"], s):
                raise HTTPException(status_code=401, detail="not logged in")
            # Check every budget BEFORE recording any hit: a request rejected by the per-IP limit
            # must not drain the global ceiling (review R174). The two `check`s use separate
            # locks, so a concurrent burst can let one or two messages past a budget; the
            # ceilings are a cost cap, not exact accounting.
            key = rate_key(client_ip(request, s))
            per_ok, used = request.app.state.sample_coach_limiter.check(key)
            if not per_ok:
                return JSONResponse(
                    {"detail": "daily sample coach limit reached", "code": "quota_exceeded",
                     "used": used, "limit": s.sample_coach_messages_per_day},
                    status_code=429)
            total_ok, _total = request.app.state.sample_coach_total.check("total")
            if not total_ok:
                return JSONResponse(
                    {"detail": "the sample coach is busy today", "code": "quota_exceeded",
                     "used": s.sample_coach_messages_per_day_total,
                     "limit": s.sample_coach_messages_per_day_total},
                    status_code=429)
            request.app.state.sample_coach_limiter.record(key)
            request.app.state.sample_coach_total.record("total")
            usage_id: int | None = None
        else:
            if not _can_chat(db, user, match["match_id"]):
                raise HTTPException(status_code=403,
                                    detail="chat is for players of this match or its uploader")
            try:
                usage_id = service.reserve(db, user["user_id"], match["match_id"],
                                           limit=s.coach_messages_per_day, provider=provider.name,
                                           model=provider.model)
            except service.QuotaExceeded as exc:
                return JSONResponse(
                    {"detail": "daily coach limit reached", "code": "quota_exceeded",
                     "used": exc.used, "limit": exc.limit,
                     "resets_at": exc.resets_at.isoformat() if exc.resets_at else None},
                    status_code=429)
            db.commit()
        try:
            data = MatchData.load(db, request.app.state.reader, match,
                                  you_steam_id=user.get("steam_id") if user else None)
        except Exception:  # noqa: BLE001 - the quota row must not stay `running` for 24 h
            logger.exception("coach: MatchData.load failed after reserving usage %s", usage_id)
            # A failed query leaves the connection's transaction aborted, and `finish` opens a
            # savepoint: roll back first or the update below raises InFailedSqlTransaction
            # (review R139).
            db.rollback()
            if usage_id is not None:
                service.finish(db, usage_id,
                               service.ChatOutcome(status="failed", error_code="internal_error"), 0)
                db.commit()
            raise HTTPException(status_code=500, detail="coach error") from None
    limits = service.ChatLimits(max_output_tokens=s.coach_max_output_tokens,
                                thinking_budget=s.coach_thinking_budget,
                                timeout=s.coach_timeout_seconds,
                                max_tool_rounds=s.coach_max_tool_rounds,
                                max_history=s.coach_max_history)
    history = [h.model_dump() for h in body.history]

    def stream():
        outcome = service.ChatOutcome()
        started = time.monotonic()
        try:
            for event, payload in service.chat_events(data, provider, body.message, history,
                                                      coach_name=s.coach_name, limits=limits,
                                                      outcome=outcome):
                yield _sse(event, payload)
        except Exception:  # noqa: BLE001 - never leak internals to the client
            logger.exception("coach: stream failed for usage %s", usage_id)
            outcome.status, outcome.error_code = "failed", "internal_error"
            yield _sse("error", {"code": "internal_error", "message": "coach error"})
        finally:
            if outcome.status == "running":       # client went away mid-stream
                outcome.status, outcome.error_code = "failed", "aborted"
            if usage_id is not None:
                with pool.connection() as db2:
                    service.finish(db2, usage_id, outcome,
                                   int((time.monotonic() - started) * 1000))

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/me/coach/usage")
def coach_usage(request: Request, user: dict = Depends(current_user), db=Depends(get_db)) -> dict:
    return service.usage_today(db, user["user_id"],
                               request.app.state.settings.coach_messages_per_day)


@router.get("/matches/{match_id}/export")
def export_match(match_id: str, request: Request, db=Depends(get_db),
                 reader=Depends(get_reader),
                 format: Literal["json", "md"] = Query(default="json")):
    """Unlisted like GET /matches/{id}: same redacted data the coach sees, no steam ids."""
    match = _match_or_404(db, parse_uuid(match_id, "match_id"))
    data = MatchData.load(db, reader, match)
    product = request.app.state.settings.product_name
    name = f"match-{str(match['match_id'])[:8]}"
    if format == "md":
        return PlainTextResponse(export.export_markdown(data, product),
                                 media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
    return PlainTextResponse(export.dumps(data, product), media_type="application/json",
                             headers={"Content-Disposition": f'attachment; filename="{name}.json"'})
