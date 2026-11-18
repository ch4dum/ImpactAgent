"""FastAPI application: CORS / CSRF middleware and the routers (backend.md §7, §8)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool

from iaserver.api.routes import admin, auth, matches, meta, players, privacy, uploads
from iaserver.core.db import api_pool
from iaserver.core.parquet import ParquetReader
from iaserver.core.r2 import R2Store
from iaserver.core.settings import Settings, get_settings
from iaserver.pipeline.versions import components, pipeline_version


def create_app(settings: Settings | None = None, *, pool: ConnectionPool | None = None,
               store: R2Store | None = None, reader: ParquetReader | None = None) -> FastAPI:
    s = settings or get_settings()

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

    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.frontend_origin_list,
        allow_credentials=True,   # cookie session: never "*" (backend.md §8)
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-IA-CSRF"],
        max_age=600,
    )

    @app.middleware("http")
    async def csrf_and_origin(request: Request, call_next):
        # Mutating requests need the header (forces a preflight) and a known Origin (§8).
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get("x-ia-csrf") != "1":
                return JSONResponse({"detail": "missing X-IA-CSRF header"}, status_code=403)
            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") not in s.frontend_origin_list:
                return JSONResponse({"detail": "origin not allowed"}, status_code=403)
        return await call_next(request)

    for module in (meta, auth, uploads, matches, players, privacy, admin):
        app.include_router(module.router)
    return app


def main() -> FastAPI:
    """`uvicorn iaserver.api.main:main --factory`."""
    return create_app()
