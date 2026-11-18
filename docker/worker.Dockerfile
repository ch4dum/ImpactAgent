# Worker image (backend.md §10, §11): needs awpy for the raycast visibility backend and for the
# round-start C4 entity read of the replay layer. The awpy mesh cache is baked into the image so
# a fresh container never has to download map geometry while holding a job.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    AWPY_DATA_DIR=/root/.awpy

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY impactagent ./impactagent
COPY server ./server

RUN pip install --upgrade pip && pip install -e ".[worker,visibility]"

# Warm the mesh cache for the client builds the pipeline has seen (de_dust2 / de_mirage /
# de_inferno). Other maps / builds download on first use and stay in the awpy-cache volume.
RUN python - <<'PY'
import awpy.data as d

for version in (2000934, 2000935, 2000940):
    for name in ("de_dust2", "de_mirage", "de_inferno", "de_ancient", "de_cache"):
        try:
            print("mesh", version, name, d.mesh_path(name, version))
        except Exception as exc:  # noqa: BLE001 - the map may not exist in that build
            print("skip", version, name, exc)
PY

CMD ["python", "-m", "iaserver", "worker"]
