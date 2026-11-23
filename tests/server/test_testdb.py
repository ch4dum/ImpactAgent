"""The suite runs in its own database, never the dev one (tests/testdb.py)."""

from __future__ import annotations

import pytest

from tests import testdb


def test_connected_to_the_fresh_test_database(pg):
    db = pg.execute("select current_database() as db").fetchone()["db"]
    assert db.startswith("ia_test")
    assert pg.execute("select count(*) as n from public.ia_test_marker").fetchone()["n"] == 1
    # one marker row = this database was created by this session's activate(), so nothing a
    # killed earlier run left behind can be in it
    assert testdb.STATE.get("name") == db


def test_guard_refuses_another_database(pg):
    class Fake:
        def execute(self, *_a, **_k):
            class Row:
                def fetchone(self):
                    return {"db": "postgres", "t": None}
            return Row()

    with pytest.raises(RuntimeError, match="not the test database"):
        testdb.assert_test_db(Fake())


def test_bad_name_is_rejected(monkeypatch):
    monkeypatch.setenv("IA_TEST_DB_NAME", "postgres")
    with pytest.raises(ValueError):
        testdb.test_db_name()
