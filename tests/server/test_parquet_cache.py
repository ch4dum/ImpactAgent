"""ParquetReader cache: entries expire so a rewritten prefix is read again (review R203)."""

from __future__ import annotations

import pandas as pd

from iaserver.core import parquet
from iaserver.core.parquet import LAYER_RE, ParquetReader

SHA = "a" * 64
PREFIX = "analysis/a1-p3-m27912842-wp2-c0ba4dc37-is1"


class _Store:
    def bundle_prefix(self, sha):
        return f"matches/{sha}"

    def url(self, key):
        return f"s3://bucket/{key}"


class _Cursor:
    def __init__(self, calls):
        self.calls = calls

    def execute(self, _sql):
        self.calls.append(1)
        return self

    def fetch_df(self):
        return pd.DataFrame({"v": [len(self.calls)]})


def test_the_versioned_analysis_prefix_is_a_valid_layer():
    assert LAYER_RE.match(PREFIX)
    assert not LAYER_RE.match("analysis/../derived")


def test_read_recompute_read(monkeypatch, settings):
    calls: list[int] = []
    reader = ParquetReader(_Store(), settings, cache_ttl_s=60.0)
    monkeypatch.setattr(reader, "_cursor", lambda: _Cursor(calls))
    clock = [1000.0]
    monkeypatch.setattr(parquet.time, "monotonic", lambda: clock[0])
    table = next(iter(parquet.KNOWN_TABLES))
    first = reader.read(SHA, PREFIX, table)
    assert reader.read(SHA, PREFIX, table)["v"][0] == first["v"][0] == 1    # cached
    clock[0] += 61                                                            # a recompute later
    assert reader.read(SHA, PREFIX, table)["v"][0] == 2                       # read again
    assert len(calls) == 2
