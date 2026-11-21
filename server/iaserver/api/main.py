"""FastAPI application: CORS / CSRF / Origin / rate limit middleware and the routers (§7, §8)."""

from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool

from iaserver.api.ratelimit import DailyLimiter, RateLimiter, client_ip
from iaserver.api.routes import (admin, auth, coach, maps, matches, meta, players, privacy,
                                 uploads)
from iaserver.core.db import api_pool
from iaserver.core.parquet import ParquetReader
from iaserver.core.r2 import R2Store
from iaserver.core.settings import Settings, get_settings
from iaserver.pipeline.versions import components, pipeline_version

MUTATING = ("POST", "PUT", "PATCH", "DELETE")


def create_app(settings: Settings | None = None, *, pool: ConnectionPool | None = None,
               store: R2Store | None = None, reader: ParquetReader | None = None,
               coach_provider_factory=None,
               steam_transport: httpx.BaseTransport | None = None) -> FastAPI:
    s = settings or get_settings()
    # Refuse to start with a weak / missing signing key (review R63).
    s.require_session_secret()
    limiter = RateLimiter(s.rate_limit_per_minute)
    upload_limiter = RateLimiter(s.rate_limit_uploads_per_minute)
    # Anonymous coach on the public sample match: per-IP per-day plus a global daily ceiling.
    sample_coach_limiter = DailyLimiter(s.sample_coach_messages_per_day)
    sample_coach_total = DailyLimiter(s.sample_coach_messages_per_day_total)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        own_pool = app.state.pool is None
        own_reader = app.state.reader is None
        if app.state.pool is None:
            app.state.pool = api_pool(s)
        if app.state.store is None:
            app.state.store = R2Store(s)
        if app.state.reader is None:
            app.state.reader = ParquetReader(app.state.store, s)
        try:
            yield
        finally:
            if own_reader:
                app.state.reader.close()
            if own_pool:
                app.state.pool.close()

    app = FastAPI(title="ImpactAgent API", version=pipeline_version(components()),
                  lifespan=lifespan)
    app.state.settings = s
    app.state.pool = pool
    app.state.store = store
    app.state.reader = reader
    # tests inject a FakeProvider factory; None = get_provider(settings) per request
    app.state.coach_provider_factory = coach_provider_factory
    # tests inject a MockTransport so the real Steam verification code runs without the network
    app.state.steam_transport = steam_transport
    app.state.limiter = limiter
    app.state.upload_limiter = upload_limiter
    app.state.sample_coach_limiter = sample_coach_limiter
    app.state.sample_coach_total = sample_coach_total

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # §7: per-IP limit; only POST /uploads gets the small upload budget (polling
        # GET /uploads/{id} must not eat it — review R83).
        ip = client_ip(request, s)
        is_upload = request.method == "POST" and request.url.path.rstrip("/") == "/uploads"
        limited = (not upload_limiter.allow(ip)) if is_upload else (not limiter.allow(ip))
        if limited:
            return JSONResponse({"detail": "rate limit exceeded"}, status_code=429,
                                headers={"Retry-After": "60"})
        if request.method in MUTATING:
            # §8: the CSRF header forces a preflight and the Origin must be allow-listed.
            if request.headers.get("x-ia-csrf") != "1":
                return JSONResponse({"detail": "missing X-IA-CSRF header"}, status_code=403)
            origin = (request.headers.get("origin") or "").rstrip("/")
            if origin not in s.frontend_origin_list:
                return JSONResponse({"detail": "origin not allowed"}, status_code=403)
        return await call_next(request)

    # Registered last so CORS is the outermost layer: 429/403 from `guard` still get the CORS
    # headers a browser needs to read them (review R83). GZip is inside CORS: replay payloads are
    # tens of KB of numbers and compress ~5x (inside, so the CORS headers stay readable).
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.frontend_origin_list,
        allow_credentials=True,   # cookie session: never "*" (backend.md §8)
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-IA-CSRF"],
        max_age=600,
    )

    for module in (meta, auth, uploads, matches, maps, coach, players, privacy, admin):
        app.include_router(module.router)
    return app


def main() -> FastAPI:
    """`uvicorn iaserver.api.main:main --factory`."""
    return create_app()
