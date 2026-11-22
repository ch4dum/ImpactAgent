"""`matches.source`: the demo header is the only evidence (upload / Valve matchmaking / FACEIT)."""

from __future__ import annotations

from iaserver.pipeline.source import SOURCES, detect_source


def test_valve_server_is_matchmaking():
    header = {"server_name": "Valve Counter-Strike 2 asia Server (srcds4003-sgp2.154.111)",
              "client_name": "SourceTV Demo", "demo_version_name": "valve_demo_2"}
    assert detect_source(header) == "mm"


def test_faceit_server_is_faceit():
    header = {"server_name": "FACEIT.com register to play here"}
    assert detect_source(header) == "faceit"


def test_anything_else_is_an_upload():
    # a self-hosted server still has demo_version_name=valve_demo_2: only server_name counts
    assert detect_source({"server_name": "my own server",
                          "demo_version_name": "valve_demo_2"}) == "upload"
    assert detect_source({}) == "upload"
    assert detect_source(None) == "upload"


def test_every_value_is_in_the_enum():
    assert set(SOURCES) == {"upload", "mm", "faceit"}
    # the migration's check constraint lists exactly these values
    from pathlib import Path

    sql = Path("supabase/migrations/0006_match_source.sql").read_text(encoding="utf-8")
    for source in SOURCES:
        assert f"'{source}'" in sql
