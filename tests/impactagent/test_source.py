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


def test_full_headers_of_every_local_bundle():
    """R195: the real header (demo_version_name = valve_demo_2 everywhere) -> the right source."""
    import glob
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "data" / "bundles"
    headers = sorted(glob.glob(str(root / "*" / "snapshot" / "*" / "header.json")))
    if not headers:
        import pytest

        pytest.skip("no local bundle")
    seen = set()
    for path in headers:
        body = json.loads(Path(path).read_text(encoding="utf-8"))
        header = body.get("header", body)
        assert header.get("demo_version_name", "valve_demo_2").startswith("valve")
        name = str(header.get("server_name") or "")
        want = "faceit" if "FACEIT" in name else "mm" if name.startswith("Valve") else "upload"
        assert detect_source(header) == want, (path, name)
        seen.add(want)
    # a self-hosted server whose header also says valve_demo_2 is an upload, not matchmaking
    assert detect_source({**header, "server_name": "My Server 5v5"}) == "upload"
    assert seen
