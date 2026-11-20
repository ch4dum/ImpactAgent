"""3.4 criterion: bundle upload / download / manifest sha and DuckDB reading rating_events from R2.

Every object goes under `test/pytest-…/` in the dev bucket and the fixture deletes that prefix
afterwards (owner rule: tests only write under `test/`, never the real prefixes).
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

import httpx
import pandas as pd
import pytest

from iaserver.core.parquet import ParquetError, ParquetReader
from iaserver.core.r2 import (
    InvalidUpload,
    ManifestMismatch,
    R2Error,
    R2Store,
    check_magic,
    extension_of,
    sha256_file,
)
from tests.server.conftest import r2_test_target

pytestmark = [pytest.mark.integration, pytest.mark.r2]


@pytest.fixture()
def store(settings):
    ok, why = r2_test_target(settings)
    if not ok:
        pytest.skip(f"R2 not available: {why}")
    prefix = f"test/pytest-{uuid.uuid4().hex[:12]}"
    st = R2Store(settings=settings.model_copy(update={"r2_key_prefix": prefix}))
    yield st
    st.delete_prefix(prefix + "/")


def test_extension_and_magic_bytes(tmp_path):
    assert extension_of("a.dem") == ".dem"
    assert extension_of("A.DEM.BZ2") == ".dem.bz2"
    with pytest.raises(InvalidUpload):
        extension_of("a.zip")
    good = tmp_path / "good.dem"
    good.write_bytes(b"PBDEMS2" + b"x" * 32)
    check_magic(good, ".dem")
    bad = tmp_path / "bad.dem"
    bad.write_bytes(b"not a demo")
    with pytest.raises(InvalidUpload):
        check_magic(bad, ".dem")


def test_read_replay_matches_the_local_bundle(store, bundle_dir, settings):
    """R141: the API's replay path (glob + filename over httpfs) returns the bundle's frames."""
    from iaserver.pipeline.replay import read_replay

    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    layer = manifest["layers"].get("replay")
    if not layer:
        pytest.skip("bundle has no replay layer")
    sha = manifest["dem_sha256"]
    store.upload_bundle(bundle_dir, sha)
    reader = ParquetReader(store, settings)
    try:
        remote = reader.read_replay(sha, layer["prefix"])
    finally:
        reader.close()
    local = read_replay(bundle_dir)
    assert set(remote["rounds"]) == set(local["rounds"])
    assert remote["meta"]["scale_xyz"] == local["meta"]["scale_xyz"]
    for rn, frame in local["rounds"].items():
        got = remote["rounds"][rn]
        assert "filename" not in got.columns           # the glob helper column is dropped
        assert list(got.columns) == list(frame.columns)
        assert got["tick"].tolist() == frame["tick"].tolist()
        assert got["player"].tolist() == frame["player"].tolist()
        assert got["x"].tolist() == frame["x"].tolist()


def test_read_replay_validates_the_path_and_wraps_errors(store, settings):
    reader = ParquetReader(store, settings)
    try:
        with pytest.raises(ValueError):
            reader.read_replay("not-a-sha", "replay/r2")
        with pytest.raises(ValueError):
            reader.read_replay("a" * 64, "events/p2")
        with pytest.raises(ParquetError):          # missing objects become ParquetError
            reader.read_replay("b" * 64, "replay/r2")
    finally:
        reader.close()


def test_upload_and_download_bundle_roundtrip(store, bundle_dir, tmp_path):
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    dem_sha = manifest["dem_sha256"]

    summary = store.upload_bundle(bundle_dir, dem_sha)
    assert summary["files"] == sum(len(info["files"]) for info in manifest["layers"].values())
    stored = store.list_bundle(dem_sha)
    assert len(stored) == summary["files"] + 1  # + manifest.json
    remote_manifest = store.bundle_manifest(dem_sha)
    assert remote_manifest["pipeline_version"] == manifest["pipeline_version"]

    dest = tmp_path / "downloaded"
    got = store.download_bundle(dem_sha, dest)
    assert got["dem_sha256"] == dem_sha
    for info in manifest["layers"].values():
        for name, expected in info["files"].items():
            local = bundle_dir / info["prefix"] / name
            copy = dest / info["prefix"] / name
            assert copy.is_file()
            assert copy.stat().st_size == expected["bytes"]
            assert sha256_file(copy) == expected["sha256"] == sha256_file(local)


def test_upload_rejects_a_file_that_does_not_match_the_manifest(store, bundle_dir, tmp_path):
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    copy = tmp_path / "bundle"
    shutil.copytree(bundle_dir, copy)
    victim = copy / manifest["layers"]["events"]["prefix"] / "kills.parquet"
    victim.write_bytes(victim.read_bytes() + b"tampered")
    with pytest.raises(ManifestMismatch):
        store.upload_bundle(copy, manifest["dem_sha256"])


def test_download_detects_remote_corruption(store, bundle_dir, tmp_path):
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    dem_sha = manifest["dem_sha256"]
    store.upload_bundle(bundle_dir, dem_sha)
    key = f"{store.bundle_prefix(dem_sha)}/{manifest['layers']['events']['prefix']}/kills.parquet"
    store.put_bytes(key, b"corrupted")

    with pytest.raises(ManifestMismatch):
        store.download_bundle(dem_sha, tmp_path / "corrupt")


def test_upload_rejects_a_manifest_for_another_match(store, bundle_dir):
    with pytest.raises(ManifestMismatch):
        store.upload_bundle(bundle_dir, "0" * 64)


def test_presigned_put_accepts_exactly_the_declared_size(store):
    key = store.key("incoming", "pytest-presign", "upload.bin")
    body = b"hello world"
    url = store.presign_put(key, len(body), content_type="application/octet-stream")
    assert "X-Amz-Signature" in url

    ok = httpx.put(url, content=body, headers={"content-type": "application/octet-stream"},
                   timeout=60)
    assert ok.status_code in (200, 204), ok.text

    stored = store.head(key)
    assert stored is not None and stored.bytes == len(body)

    too_long = store.presign_put(store.key("incoming", "pytest-presign", "upload2.bin"),
                                 len(body))
    bad = httpx.put(too_long, content=body + b"!", timeout=60)
    assert bad.status_code == 403, bad.text
    store.delete(key)


def test_duckdb_reads_rating_events_from_r2(store, bundle_dir):
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    dem_sha = manifest["dem_sha256"]
    pv = manifest["pipeline_version"]
    store.upload_bundle(bundle_dir, dem_sha)

    reader = ParquetReader(store, store.settings)
    try:
        try:
            n = reader.count(dem_sha, f"derived/{pv}", "rating_events")
        except ParquetError as exc:
            pytest.skip(f"duckdb cannot reach R2 here: {exc}")
        local = pd.read_parquet(bundle_dir / "derived" / pv / "rating_events.parquet")
        assert n == len(local)
        df = reader.read(dem_sha, f"derived/{pv}", "rating_events")
        assert len(df) == len(local)
        assert df["delta"].sum() == pytest.approx(local["delta"].sum(), abs=1e-9)
        # second read comes from the LRU cache and is still equal
        assert reader.read(dem_sha, f"derived/{pv}", "rating_events")["delta"].sum() == \
            pytest.approx(df["delta"].sum(), abs=1e-12)
    finally:
        reader.close()


def test_incoming_move_to_failed_and_restore(store):
    job_id = str(uuid.uuid4())
    store.put_bytes(store.incoming_key(job_id, ".dem"), b"PBDEMS2" + b"x" * 16)
    assert store.has_incoming(job_id, ".dem")

    failed_key = store.move_to_failed(job_id, ".dem", {"code": "invariant", "stage": "computing"})
    assert not store.has_incoming(job_id, ".dem")
    assert store.head(failed_key) is not None
    error = store.get_json(store.key("failed", job_id, "error.json"))
    assert error["code"] == "invariant"

    # idempotent: a retried move (worker died after the copy) does not blow up
    assert store.move_to_failed(job_id, ".dem", {"code": "invariant", "stage": "computing"}) \
        == failed_key

    restored = store.restore_failed(job_id)
    assert restored == store.incoming_key(job_id, ".dem")
    assert store.has_incoming(job_id, ".dem")
    assert store.head(failed_key) is None

    # idempotent: a retried admin retry finds the file already back in incoming/
    assert store.restore_failed(job_id) == restored

    store.delete_incoming(job_id)
    store.delete_prefix(store.key("failed", job_id) + "/")


def test_failed_helpers_reject_unknown_or_missing_uploads(store):
    job_id = str(uuid.uuid4())
    with pytest.raises(R2Error):
        store.move_to_failed(job_id, ".dem", {"code": "x"})

    store.put_bytes(store.failed_key(job_id, ".zip"), b"not a demo")
    with pytest.raises(R2Error):
        store.restore_failed(job_id)
    assert store.restore_failed(str(uuid.uuid4())) is None
    store.delete_prefix(store.key("failed", job_id) + "/")


def test_parquet_reader_is_thread_safe(store, bundle_dir):
    """The API calls the reader from FastAPI's threadpool (review R27)."""
    import threading

    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    dem_sha, pv = manifest["dem_sha256"], manifest["pipeline_version"]
    store.upload_bundle(bundle_dir, dem_sha)
    reader = ParquetReader(store, store.settings)
    try:
        warm = reader.read(dem_sha, f"derived/{pv}", "rating_events")
        results: list[int] = []
        errors: list[BaseException] = []

        def work():
            try:
                for _ in range(3):
                    results.append(len(reader.read(dem_sha, f"derived/{pv}", "rating_events")))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=work) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert results and set(results) == {len(warm)}
    finally:
        reader.close()


def test_lifecycle_rules_match_the_documented_windows(settings):
    """Offline: no bucket needed, the rules are pure (review R29)."""
    store = R2Store(settings=settings.model_copy(update={"r2_key_prefix": "test/x"}),
                    client=object())
    rules = store.lifecycle_rules()
    by_id = {r["ID"]: r for r in rules}
    assert by_id["ia-incoming-expire"]["Filter"]["Prefix"] == "test/x/incoming/"
    assert by_id["ia-incoming-expire"]["Expiration"]["Days"] == 2
    assert by_id["ia-failed-expire"]["Filter"]["Prefix"] == "test/x/failed/"
    assert by_id["ia-failed-expire"]["Expiration"]["Days"] == 7
    assert all(r["Status"] == "Enabled" for r in rules)


def test_bundle_layer_only_upload_needs_the_other_layers(store, bundle_dir):
    """recompute uploads only derived/ but writes the whole manifest (review R35)."""
    manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    dem_sha = manifest["dem_sha256"]
    with pytest.raises(ManifestMismatch):
        store.upload_bundle(bundle_dir, dem_sha, layers=("derived",))

    store.upload_bundle(bundle_dir, dem_sha)
    summary = store.upload_bundle(bundle_dir, dem_sha, layers=("derived",))
    assert summary["files"] == len(manifest["layers"]["derived"]["files"])
    remote = store.bundle_manifest(dem_sha)
    assert set(remote["layers"]) == set(manifest["layers"])


def test_parquet_paths_are_validated(settings):
    """Globs or unknown tables in a URL must not reach DuckDB (review R28, R37)."""
    store = R2Store(settings=settings, client=object())
    reader = ParquetReader(store, settings)
    sha = "a" * 64
    assert reader.url(sha, "derived/p2-m36c70e68-wp2-c0ba4dc37-is1", "rating_events").endswith(
        "/derived/p2-m36c70e68-wp2-c0ba4dc37-is1/rating_events.parquet")
    for bad in [("*", "events/p2", "kills"), (sha, "events/*", "kills"),
                (sha, "events/..", "kills"), (sha, "derived/p2", "secrets"),
                (sha, "derived/p2-m123-wp2-c0ba4dc37-is1", "rating_events"),
                (sha, "events/p2", "../../etc/passwd"), (sha, "replay/r2", "round_01")]:
        with pytest.raises(ValueError):
            reader.url(*bad)


def test_endpoint_override_and_ssl_flag(settings):
    """A MinIO endpoint can replace R2 for local tests (backend.md §11, review R29)."""
    http = settings.model_copy(update={"r2_endpoint": "http://localhost:9000"})
    assert http.r2_endpoint_url == "http://localhost:9000"
    assert http.r2_endpoint_host == "localhost:9000"
    assert http.r2_use_ssl is False
    https = settings.model_copy(update={"r2_endpoint": "https://minio.example.com/"})
    assert https.r2_endpoint_url == "https://minio.example.com"
    assert https.r2_use_ssl is True


def test_url_style_maps_to_the_same_option_in_both_libraries(settings):
    """DuckDB says vhost, boto3 says virtual; one setting must reach both (review R40)."""
    for style, duck, boto in [("path", "path", "path"), ("vhost", "vhost", "virtual")]:
        s = settings.model_copy(update={"r2_url_style": style})
        reader = ParquetReader(R2Store(settings=s, client=object()), s)
        con = reader._connect()
        try:
            value = con.execute(
                "select secret_string from duckdb_secrets() where name = 'ia_r2'").fetchone()
        finally:
            con.close()
        assert value is not None
        assert s.r2_url_style == duck
        assert s.r2_addressing_style == boto

