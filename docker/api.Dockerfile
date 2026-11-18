# API image (backend.md §10, §11). Same code as the worker, no awpy: the API only reads
# Postgres + Parquet (DuckDB), it never parses a demo.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# libpq for psycopg (binary wheel covers most of it, keep the tiny client lib anyway)
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY impactagent ./impactagent
COPY server ./server

RUN pip install --upgrade pip && pip install -e ".[api]"

EXPOSE 8000

# --proxy-headers: trust X-Forwarded-* only from cloudflared in this compose (backend.md §7).
CMD ["uvicorn", "iaserver.api.main:main", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
