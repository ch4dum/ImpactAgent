<div align="center">

<h1>ImpactAgent</h1>

<p><strong>Match analytics for CS2 demos — with a coach that cites the round.</strong></p>

<p>Upload one <code>.dem</code> and get the full picture of a match: who won each duel,<br>
where the rounds were lost, how utility was used, and why the win probability moved.<br>
Then ask about it and get an answer that points at a round and a second, not a stat dump.</p>

<p>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white" alt="Python 3.10+"></a>
  <a href="https://fastapi.tiangolo.com/"><img src="https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white" alt="FastAPI"></a>
  <a href="https://nextjs.org/"><img src="https://img.shields.io/badge/Next.js-16-000000?logo=next.js&logoColor=white" alt="Next.js 16"></a>
  <a href="https://supabase.com/"><img src="https://img.shields.io/badge/Postgres-Supabase-4169E1?logo=postgresql&logoColor=white" alt="Postgres / Supabase"></a>
  <img src="https://img.shields.io/badge/status-beta-8b5cf6" alt="Status: beta">
</p>

</div>

![ImpactAgent landing page](assets/screens/landing.png)

## What it does

- **Demo in, report out.** Upload a demo from Matchmaking or FACEIT and the pipeline
  parses it in under half a minute: kills, damage, shots, utility, trades, clutches,
  visibility and an 8 Hz position track. Raw ticks are never stored — what is kept is a
  small, event-based bundle plus a replay layer.
- **Our own metric engine, checked against reference data.** 60+ metrics in one registry
  (general, aim, utility, trades, opening duels, clutches) with the same definitions used
  by the validator, the API and the UI. Every finished metric has an `aggregation` rule
  and a `cross_match` rule, so career stats aggregate numerators and denominators instead
  of averaging percentages.
- **Ratings that explain themselves.** A win-probability model trained on 600+ rounds,
  Impact credit per round, RWS, and five per-match ratings (Aim, Utility, Positioning,
  Clutching, Opening Duels) with a breakdown of where the number came from.
- **A match page worth reading.** Eight tabs: Your Match, Overview, Match Details,
  Head to Head, Rating Breakdown, Map Zones, 2D Replay, Team & Coach.
- **A 2D replay built on the real maps.** Valve's overhead radar textures, utility
  trajectories, bomb events, player HUD, speed and round controls, deep links to
  `?tab=replay&round=N&t=SS`, and fullscreen mode.
- **A coach with read-only tools.** It can read the scoreboard, rounds, kills, death
  context, zone control and team patterns for *that one match* — never your other games,
  never the internet. Chat history is not stored; answers stream over SSE.
- **A real backend.** FastAPI, Postgres with row-level security, object storage for
  bundles, a pull worker with retries and a reaper, Steam OpenID login, redaction and
  data removal, and recompute-from-bundle without the original demo.

## Screenshots

![Match report](assets/screens/match.png)

*The match report: the five stats that decided your game, with the round links behind them.*

![2D replay](assets/screens/replay.png)

*The 2D replay: real radar, round controls, utility and the win-probability track.*

## How it works

```mermaid
flowchart LR
    B[Browser] -- presigned PUT --> R2[(Object storage)]
    B -- REST / SSE --> API[FastAPI API]

    API -- enqueue --> DB[(Postgres)]
    API -- session, quota, RLS --> DB
    API -- read bundles --> R2
    API -- DuckDB / Parquet --> R2

    W[Parse worker] -- claim job --> DB
    W -- download demo --> R2
    W -- parse + build bundle --> W
    W -- upload bundle --> R2
    W -- stats + finish --> DB

    API -- tool calls --> Coach[LLM provider]
    Coach -- read-only tools --> API
```

The worker owns everything heavy: download, hash, parse, build the bundle, upload it and
write the rows. The API only reads bundles and serves JSON, so a slow match never blocks a
page. Every metric is computed once per match by the library, and the server calls the
library's public functions instead of re-implementing formulas.

## Metric engine

`impactagent/metrics/registry.yaml` is the single source of truth. It records each
metric's meaning, unit, direction, aggregation and status (`exact`, `calibrating`,
`custom`). `python -m impactagent validate-all` checks the registry itself and compares our
values with reference values from real matches.

- **General + utility + trades + accuracy:** every player × metric cell matches on the
  calibration match and on both holdouts.
- **Opening duels and clutches:** round-by-round, including disconnect deaths.
- **Known exceptions:** a single cell that has no known cause yet is listed once, with a
  reason, and never becomes a tolerance. The validator warns if it starts matching again.
- **Regressions:** a golden bundle check compares metric values before and after a change,
  and `--require-numden` guards the numerator/denominator contract.
- **Calibrating metrics** are visible but marked in the UI; they do not gate validation.

The registry is small enough to read end to end: every metric has a status, a unit and a
direction, and the API serves the same registry the validator checks.

## Stack

| Layer | What |
|---|---|
| Analytics library | Python 3.10+, pandas / pyarrow, `demoparser2`, `awpy` for visibility raycasts |
| API | FastAPI, psycopg 3, DuckDB over Parquet, Pydantic settings |
| Data | Postgres (Supabase) with RLS and `api_role` / `worker_role`, Cloudflare R2 |
| Worker | Pull-based queue with heartbeats, fault classes, retries and a cron reaper |
| Web | Next.js 16 App Router, React 19, TypeScript 5.9, Tailwind CSS 4 |
| Coach | Provider-switchable `LLMProvider`, Gemini by default, read-only tools + DuckDB sandbox |
| Deploy | Docker Compose (api / worker / tunnel / MinIO test profile), Cloudflare Tunnel |

## Quickstart

Requirements: Python 3.10+, Node.js 20+, and a Postgres + R2 (or MinIO) instance for the
full app. The analytics library works without a database.

```bash
# 1. library + API + worker
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[api,worker,storage,visibility]"

# 2. configuration
cp .env.example .env            # Postgres, R2, SESSION_SECRET, REDACTION_SALT, ...
# local web origin for CORS (npm run dev serves on 3001):
#   FRONTEND_ORIGINS=http://localhost:3001
# apply supabase/migrations/ with the Supabase CLI

# 3. API + worker
python -m uvicorn iaserver.api.main:main --factory --host 127.0.0.1 --port 8010
python -m iaserver worker

# 4. web
cd web
npm install
cp .env.example .env.local      # NEXT_PUBLIC_API_URL=http://localhost:8010
npm run dev                     # http://localhost:3001
```

Useful commands:

```bash
python -m impactagent parse demo.dem.bz2        # events + metrics to Parquet
python -m iaserver bundle demo.dem.bz2          # the full bundle, no server needed
python -m impactagent validate-all              # registry + reference data
python -m impactagent validate demo.dem.bz2 --truth truth.json

pytest tests                                    # Python suites
cd web && npm run lint && npm run typecheck && npm test
```

No demo handy? `python scripts/seed_dev.py` runs one match through the real pipeline and
prints the URL.

## Repository map

| Path | What |
|---|---|
| `impactagent/` | Parsing, metrics, ratings, visibility, validation, CLI |
| `server/iaserver/` | Pipeline, bundle, API, worker, analysis, coach |
| `web/` | Next.js frontend (app shell, match tabs, replay, coach) |
| `supabase/migrations/` | Schema, RLS, worker functions, Steam nonces |
| `assets/` | README screenshots |
| `data/` | Radar metadata and local validation inputs |
| `scripts/` | Radar + zone builders, seed and smoke scripts, maintenance tools |
| `tests/` | Library, server, coach and eval suites |

## Status

**Beta.** The metrics engine, ratings, backend (storage, worker, upload, auth, privacy,
recompute) and the coach + frontend are working end to end. Open work: replay polish
(paint / GIF / round filters), voice-comms hooks, profile T/CT splits, and a few
calibrating aim metrics.

## Credits

The 2D replay uses Valve's own overhead map textures, extracted through
[MurkyYT/cs2-map-icons](https://github.com/MurkyYT/cs2-map-icons) at a pinned commit;
per-file hashes and rebuild steps are in [`web/public/radar/SOURCE.md`](web/public/radar/SOURCE.md).
Kill-feed weapon icons came from the steamanalyst kill-feed tool
([`web/public/killicons/SOURCE.md`](web/public/killicons/SOURCE.md)). Map art, weapon icons
and names are © Valve Corporation. This is an independent project, not affiliated with or
endorsed by Valve.
