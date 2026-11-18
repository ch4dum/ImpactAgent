"""Parquet access from R2 (backend.md §7: "Parquet อ่านด้วย pyarrow/DuckDB จาก R2 + LRU cache").

The event / derived tables of a match live in `matches/{dem_sha256}/` in the bucket; the API
reads them through DuckDB's httpfs S3 client, so filters run next to the storage instead of
downloading whole tables. A small LRU keeps the last few results for the pages.
"""

from __future__ import annotations

from collections import OrderedDict

import duckdb
import pandas as pd

from iaserver.core.r2 import R2Store
from iaserver.core.settings import Settings, get_settings

CACHE_MAX = 32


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
        self._cache: OrderedDict[tuple, pd.DataFrame] = OrderedDict()

    @property
    def con(self) -> duckdb.DuckDBPyConnection:
        if self._con is None:
            con = duckdb.connect()
            try:
                con.execute("install httpfs; load httpfs;")
            except duckdb.Error as exc:
                raise ParquetError(f"duckdb httpfs: {exc}") from exc
            s = self.settings
            endpoint = s.r2_endpoint_url.removeprefix("https://").removeprefix("http://")
            for name, value in (
                ("s3_endpoint", endpoint),
                ("s3_region", "auto"),
                ("s3_url_style", "path"),
                ("s3_use_ssl", "true"),
                ("s3_access_key_id", s.r2_access_key_id.get_secret_value()),
                ("s3_secret_access_key", s.r2_secret_access_key.get_secret_value()),
            ):
                con.execute(f"set {name} = {_lit(value)}")
            self._con = con
        return self._con

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None
        self._cache.clear()

    def url(self, dem_sha256: str, prefix: str, table: str) -> str:
        key = f"{self.store.bundle_prefix(dem_sha256)}/{prefix.strip('/')}/{table}.parquet"
        return self.store.url(key)

    def read(self, dem_sha256: str, prefix: str, table: str) -> pd.DataFrame:
        """The whole table as a DataFrame; cached (bounded LRU, copies on the way out)."""
        cache_key = (dem_sha256, prefix, table)
        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            return self._cache[cache_key].copy()
        url = self.url(dem_sha256, prefix, table)
        try:
            df = self.con.execute(f"select * from read_parquet({_lit(url)})").fetch_df()
        except duckdb.Error as exc:
            raise ParquetError(f"read {url}: {exc}") from exc
        self._cache[cache_key] = df
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return df.copy()

    def count(self, dem_sha256: str, prefix: str, table: str) -> int:
        url = self.url(dem_sha256, prefix, table)
        try:
            return int(self.con.execute(
                f"select count(*) from read_parquet({_lit(url)})").fetchone()[0])
        except duckdb.Error as exc:
            raise ParquetError(f"count {url}: {exc}") from exc

    def query(self, sql: str) -> pd.DataFrame:
        """Run a DuckDB query (the table path comes from `url`); used by the admin tooling."""
        try:
            return self.con.execute(sql).fetch_df()
        except duckdb.Error as exc:
            raise ParquetError(f"{exc}") from exc
