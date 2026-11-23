"""Suite-wide setup: every test that touches Postgres uses its own fresh database (tests/testdb.py)."""

from __future__ import annotations


def pytest_configure(config):
    from tests import testdb

    config._ia_testdb_status = testdb.activate()


def pytest_report_header(config):
    return getattr(config, "_ia_testdb_status", None)
