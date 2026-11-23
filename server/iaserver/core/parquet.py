"""Parquet access from R2 (backend.md §7: "Parquet อ่านด้วย pyarrow/DuckDB จาก R2 + LRU cache").

The event / derived tables of a match live in `matches/{dem_sha256}/` in the bucket; the API
reads them through DuckDB's httpfs S3 client, so filters run next to the storage instead of
downloading whole tables. A bounded LRU keeps the last few results for the pages.

* S3 credentials go into a DuckDB `SECRET`, which lives in the database and therefore applies
  to every cursor; each call gets its own cursor, so requests do not queue behind each other
  (review R34). Only the cache is behind a lock.
* Paths are validated here, not only quoted: DuckDB expands globs in `read_parquet`, so a value
  coming from a URL (`dem_sha256=*`) could otherwise read every match's table (§9 privacy).
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict

import duckdb
import pandas as pd

from iaserver.core.r2 import R2Error, R2Store
from iaserver.core.settings import Settings, get_settings

CACHE_MAX = 32
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
# backend.md §3: events/ + snapshot/ are p{N}, replay is r{N}, derived is a pipeline_version.
PIPELINE_VERSION = r"p\d+-m[0-9a-f]{8}-wp\d+-c[0-9a-f]{8}-is\d+"
LAYER_RE = re.compile(
    rf"^(?:(?:events|snapshot)/p\d+|replay/r\d+|analysis/a\d+-[0-9a-z-]+|derived/{PIPELINE_VERSION})$")
REPLAY_PREFIX_RE = re.compile(r"^replay/r\d+$")
REPLAY_ROUND_RE = re.compile(r"round_(\d+)\.parquet$")
# Table names a bundle can contain (backend.md §3, §2.2). Anything else is rejected.
KNOWN_TABLES = frozenset({
    "blinds", "bomb", "damages", "death_inventory", "detonations", "engagements", "grenades",
    "kills", "player_rounds_side", "player_zones", "players", "rounds", "shots", "smokes",
    "trade_windows", "state_ticks", "defuse_starts", "cvars", "wp_states", "rating_events",
    "player_round_ratings", "player_rounds", "clutches", "metrics", "metric_values",
    # replay-standard §7.3: real grenade flight paths and plant / defuse start ticks
    "grenade_paths", "bomb_events",
    # replay-standard §8.5: inferno_startburn -> inferno_expire per fire entity (real burn time)
    "fires",
    # precomputed analysis (pipeline/analysis.py): findings / team analysis / zone overlay / h2h
    "findings", "teams", "zones", "h2h",
})


class ParquetError(RuntimeError):
    """DuckDB could not read from R2 (missing httpfs extension, credentials, …)."""


def _lit(value: str) -> str:
    """Quote a string for a DuckDB SET / read_parquet path (no bind parameters there)."""
    return "'" + str(value).replace("'", "''") + "'"


class ParquetReader:
    def __init__(self, store: R2Store, settings: Settings | None = None,
                 cache_size: int = CACHE_MAX, cache_ttl_s: float = 60.0):
        self.store = store
        self.settings = settings or get_settings()
        self.cache_size = cache_size
        self.cache_ttl_s = cache_ttl_s
        self._con: duckdb.DuckDBPyConnection | None = None
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple, tuple[float, object]] = OrderedDict()

    # ------------------------------------------------------------------ connection
    def _connect(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect()
        try:
            con.execute("install httpfs; load httpfs;")
        except duckdb.Error as exc:
            raise ParquetError(f"duckdb httpfs: {exc}") from exc
        s = self.settings
        con.execute(
            "create or replace secret ia_r2 (type s3, "
            f"key_id {_lit(s.r2_access_key_id.get_secret_value())}, "
            f"secret {_lit(s.r2_secret_access_key.get_secret_value())}, "
            f"region {_lit(s.r2_region)}, endpoint {_lit(s.r2_endpoint_host)}, "
            f"url_style {_lit(s.r2_url_style)}, use_ssl {'true' if s.r2_use_ssl else 'false'})")
        return con

    def _cursor(self) -> duckdb.DuckDBPyConnection:
        with self._lock:
            if self._con is None:
                self._con = self._connect()
            return self._con.cursor()

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None
            self._cache.clear()

    # ------------------------------------------------------------------ paths
    def url(self, dem_sha256: str, prefix: str, table: str) -> str:
        if not SHA256_RE.match(str(dem_sha256)):
            raise ValueError(f"not a dem_sha256: {dem_sha256!r}")
        if not LAYER_RE.match(str(prefix)):
            raise ValueError(f"not a bundle layer prefix: {prefix!r}")
        if table not in KNOWN_TABLES:
            raise ValueError(f"unknown bundle table: {table!r}")
        key = f"{self.store.bundle_prefix(dem_sha256)}/{prefix}/{table}.parquet"
        return self.store.url(key)

    # ------------------------------------------------------------------ reads
    def read(self, dem_sha256: str, prefix: str, table: str) -> pd.DataFrame:
        """The whole table as a DataFrame; cached (bounded LRU, copies on the way out).

        Entries expire after `cache_ttl_s`: a recompute rewrites the same `analysis/a1-<pv>` prefix
        when only metric *code* changed, and a permanent cache would keep serving the old rows
        (review R203).
        """
        url = self.url(dem_sha256, prefix, table)
        cache_key = (dem_sha256, prefix, table)
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(cache_key)
            if hit is not None and now - hit[0] <= self.cache_ttl_s:
                self._cache.move_to_end(cache_key)
                return hit[1].copy()
            if hit is not None:
                self._cache.pop(cache_key, None)
        try:
            df = self._cursor().execute(
                f"select * from read_parquet({_lit(url)})").fetch_df()
        except duckdb.Error as exc:
            raise ParquetError(f"read {url}: {exc}") from exc
        with self._lock:
            self._cache[cache_key] = (now, df)
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return df.copy()

    def count(self, dem_sha256: str, prefix: str, table: str) -> int:
        url = self.url(dem_sha256, prefix, table)
        try:
            return int(self._cursor().execute(
                f"select count(*) from read_parquet({_lit(url)})").fetchone()[0])
        except duckdb.Error as exc:
            raise ParquetError(f"count {url}: {exc}") from exc

    # ------------------------------------------------------------------ replay
    def read_replay(self, dem_sha256: str, prefix: str) -> dict:
        """-> {"meta", "rounds": {round_no: frame}} from `replay/r{N}/` (shared, do not mutate).

        The round files are read with one glob (`round_*.parquet`, built here — never from a
        caller's string) plus DuckDB's `filename` column, so a coach request needs two reads
        instead of one per round. `meta.json` comes from the bucket as bytes.
        """
        if not SHA256_RE.match(str(dem_sha256)):
            raise ValueError(f"not a dem_sha256: {dem_sha256!r}")
        if not REPLAY_PREFIX_RE.match(str(prefix)):
            raise ValueError(f"not a replay prefix: {prefix!r}")
        cache_key = (dem_sha256, prefix, "replay")
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(cache_key)
            if hit is not None and now - hit[0] <= self.cache_ttl_s:
                self._cache.move_to_end(cache_key)
                return hit[1]
            self._cache.pop(cache_key, None)
        key = f"{self.store.bundle_prefix(dem_sha256)}/{prefix}"
        try:
            meta = json.loads(self.store.get_bytes(f"{key}/meta.json").decode("utf-8"))
            url = self.store.url(f"{key}/round_*.parquet")
            df = self._cursor().execute(
                f"select * from read_parquet({_lit(url)}, filename=true)").fetch_df()
        except (duckdb.Error, OSError, ValueError, R2Error) as exc:
            raise ParquetError(f"read replay {key}: {exc}") from exc
        if "filename" not in df.columns:
            raise ParquetError(f"read replay {key}: DuckDB returned no filename column")
        rounds: dict[int, pd.DataFrame] = {}
        for name, part in df.groupby("filename"):
            match = REPLAY_ROUND_RE.search(str(name))
            if match:
                rounds[int(match.group(1))] = part.drop(columns=["filename"])
        bomb = None
        bomb_file = meta.get("bomb_file")
        if isinstance(bomb_file, str) and bomb_file.endswith(".parquet"):
            try:                       # the site resolver needs it; the replay itself does not
                bomb = self._cursor().execute(
                    f"select * from read_parquet({_lit(self.store.url(f'{key}/{bomb_file}'))})").fetch_df()
            except (duckdb.Error, OSError, ValueError, R2Error):
                bomb = None
        result = {"meta": meta, "rounds": rounds, "bomb": bomb}
        with self._lock:
            self._cache[cache_key] = (now, result)
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return result
