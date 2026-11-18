"""Parquet access from R2 (backend.md §7: "Parquet อ่านด้วย pyarrow/DuckDB จาก R2 + LRU cache").

The event / derived tables of a match live in `matches/{dem_sha256}/` in the bucket; the API
reads them through DuckDB's httpfs S3 client, so filters run next to the storage instead of
downloading whole tables. A bounded LRU keeps the last few results for the pages.

Paths are validated here, not only quoted: DuckDB expands globs in `read_parquet`, so a value
coming from a URL (`dem_sha256=*`) could otherwise read every match's table (§9 privacy).
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict

import duckdb
import pandas as pd

from iaserver.core.r2 import R2Store
from iaserver.core.settings import Settings, get_settings

CACHE_MAX = 32
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
LAYER_RE = re.compile(r"^(events|snapshot|replay)/[A-Za-z0-9._-]+$|^derived/[A-Za-z0-9._-]+$")
# Table names a bundle can contain (backend.md §3, §2.2). Anything else is rejected.
KNOWN_TABLES = frozenset({
    "blinds", "bomb", "damages", "death_inventory", "detonations", "engagements", "grenades",
    "kills", "player_rounds_side", "player_zones", "players", "rounds", "shots", "smokes",
    "trade_windows", "state_ticks", "defuse_starts", "cvars", "wp_states", "rating_events",
    "player_round_ratings", "player_rounds", "clutches", "metrics", "metric_values",
})


class ParquetError(RuntimeError):
    """DuckDB could not read from R2 (missing httpfs extension, credentials, …)."""


def _lit(value: str) -> str:
    """Quote a string for a DuckDB SET / read_parquet path (no bind parameters there)."""
    return "'" + str(value).replace("'", "''") + "'"


class ParquetReader:
    def __init__(self, store: R2Store, settings: Settings | None = None,
                 cache_size: int = CACHE_MAX):
        self.store = store
        self.settings = settings or get_settings()
        self.cache_size = cache_size
        self._con: duckdb.DuckDBPyConnection | None = None
        self._lock = threading.Lock()
        self._cache: OrderedDict[tuple, pd.DataFrame] = OrderedDict()

    # ------------------------------------------------------------------ connection
    def _connect(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect()
        try:
            con.execute("install httpfs; load httpfs;")
        except duckdb.Error as exc:
            raise ParquetError(f"duckdb httpfs: {exc}") from exc
        s = self.settings
        for name, value in (
            ("s3_endpoint", s.r2_endpoint_host),
            ("s3_region", s.r2_region),
            ("s3_url_style", s.r2_url_style),
            ("s3_use_ssl", "true" if s.r2_use_ssl else "false"),
            ("s3_access_key_id", s.r2_access_key_id.get_secret_value()),
            ("s3_secret_access_key", s.r2_secret_access_key.get_secret_value()),
        ):
            con.execute(f"set {name} = {_lit(value)}")
        return con

    def _run(self, sql: str, *, fetch: str = "df"):
        """Run one statement on the shared connection.

        DuckDB settings live on the connection object and `con.cursor()` starts a fresh one
        without the S3 credentials, so queries are serialised behind the lock instead of using
        cursors (review R27). Inside the lock the statement is executed *and* fetched."""
        with self._lock:
            if self._con is None:
                self._con = self._connect()
            cur = self._con.execute(sql)
            return cur.fetch_df() if fetch == "df" else cur.fetchone()[0]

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
        """The whole table as a DataFrame; cached (bounded LRU, copies on the way out)."""
        url = self.url(dem_sha256, prefix, table)
        cache_key = (dem_sha256, prefix, table)
        with self._lock:  # the cache check is cheap; the query runs under the same lock
            if cache_key in self._cache:
                self._cache.move_to_end(cache_key)
                return self._cache[cache_key].copy()
        try:
            df = self._run(f"select * from read_parquet({_lit(url)})")
        except duckdb.Error as exc:
            raise ParquetError(f"read {url}: {exc}") from exc
        with self._lock:
            self._cache[cache_key] = df
            self._cache.move_to_end(cache_key)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return df.copy()

    def count(self, dem_sha256: str, prefix: str, table: str) -> int:
        url = self.url(dem_sha256, prefix, table)
        try:
            return int(self._run(f"select count(*) from read_parquet({_lit(url)})", fetch="one"))
        except duckdb.Error as exc:
            raise ParquetError(f"count {url}: {exc}") from exc
