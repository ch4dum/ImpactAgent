"""Pull worker (backend.md §5): claim_job -> download -> verify -> parse -> bundle -> R2 -> finish.

The worker is the only component that touches the demo itself. It speaks to Postgres through
`worker_role` (only the job functions, backend.md §2.3) and to R2 through `R2Store`. Failures
are classified into the three fault classes of §5.4 so the job gets retried (infra) or closed
(input / ours) with a user-facing message.

Lost jobs: if a heartbeat returns false the job was reaped and claimed by another worker, so
this worker stops touching R2 / `job_errors` and lets `finish_job` / `fail_job` report `stale`
(review R42).
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import psycopg
from psycopg.types.json import Jsonb

from impactagent.constants import MAX_DEMO_BYTES
from impactagent.parse.demo import DemoTooLargeError, ParseTimeoutError, demo_file

from iaserver.core.db import rpc, worker_pool
from iaserver.core.r2 import InvalidUpload, R2Error, R2Store, check_magic, sha256_file
from iaserver.core.settings import Settings, get_settings
from iaserver.pipeline import rows
from iaserver.pipeline.bundle import recompute, write_bundle
from iaserver.pipeline.run import InvariantError, MatchBundle, run_match
from iaserver.pipeline.versions import components, pipeline_version


# ---------------------------------------------------------------------- job errors (§5.4)
class JobFailure(Exception):
    """A failure with a fixed fault class and code."""
    fault = "ours"
    code = "error"


class InputFailure(JobFailure):
    fault = "input"
    code = "bad_input"


class UploadMissing(InputFailure):
    """The object the job points at is not in incoming/ anymore."""

    code = "upload_missing"


class StaleJob(JobFailure):
    """Another worker owns this job now: touch nothing (§5.2)."""


def classify(exc: BaseException) -> tuple[str, str, str]:
    """-> (fault, code, message) for fail_job (§5.4)."""
    if isinstance(exc, StaleJob):
        return "infra", "stale", str(exc)
    if isinstance(exc, JobFailure):
        return exc.fault, exc.code, str(exc)
    if isinstance(exc, InvalidUpload):
        return "input", "bad_input", str(exc)
    if isinstance(exc, DemoTooLargeError):
        return "input", "demo_too_large", str(exc)
    if isinstance(exc, ParseTimeoutError):
        return "infra", "parse_timeout", str(exc)
    if isinstance(exc, InvariantError):
        return "ours", "invariant", str(exc)
    if isinstance(exc, R2Error):
        return "infra", "r2", str(exc)
    if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError, ConnectionError,
                        TimeoutError)):
        return "infra", "dependency", str(exc)
    # Anything else comes from the parser / metrics: a bug on our side (§5.4 `ours`).
    return "ours", type(exc).__name__, str(exc)


def is_stale(exc: BaseException) -> bool:
    if isinstance(exc, StaleJob):
        return True
    return isinstance(exc, psycopg.errors.RaiseException) and "not running under worker" in str(exc)


class Heartbeat:
    """Calls heartbeat_job every `interval` seconds while a job is running (§5.2).

    `lost` flips when the job no longer belongs to this worker; the stage stays in the `stage`
    column only, so the recompute `progress` (the target list) is never overwritten (R43)."""

    def __init__(self, beat: Callable[[str], bool], interval: float):
        self._beat = beat
        self.interval = max(0.5, float(interval))
        self.stage = "downloading"
        self.lost = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "Heartbeat":
        self._thread = threading.Thread(target=self._loop, name="ia-heartbeat", daemon=True)
        self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                if not self._beat(self.stage):
                    self.lost.set()
                    return
            except Exception:  # noqa: BLE001 - a missed heartbeat must not kill the job
                pass

    def set_stage(self, stage: str) -> None:
        self.stage = stage

    def check(self) -> None:
        if self.lost.is_set():
            raise StaleJob("job was reaped and claimed by another worker")

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def __enter__(self) -> "Heartbeat":
        return self.start()

    def __exit__(self, *exc_info) -> None:
        self.stop()


class Worker:
    def __init__(self, settings: Settings | None = None, store: R2Store | None = None,
                 worker_id: str | None = None, pool: Any = None,
                 run_match_fn: Callable[..., MatchBundle] = run_match):
        self.settings = settings or get_settings()
        self.worker_id = (worker_id or self.settings.worker_id
                          or f"{socket.gethostname()}-{os.getpid()}")
        self.store = store if store is not None else R2Store(self.settings)
        self._pool = pool
        self.run_match_fn = run_match_fn
        self._stop = threading.Event()
        self.version = pipeline_version(components())

    # ------------------------------------------------------------------ plumbing
    @property
    def pool(self):
        if self._pool is None:
            self._pool = worker_pool(self.settings)
        return self._pool

    @contextmanager
    def conn(self) -> Iterator[psycopg.Connection]:
        with self.pool.connection() as conn:
            yield conn

    def log(self, message: str) -> None:
        print(f"[worker {self.worker_id}] {message}", flush=True)

    def register(self) -> None:
        with self.conn() as conn:
            rpc(conn, "register_worker", self.worker_id, socket.gethostname(), self.version)

    def claim(self) -> dict | None:
        with self.conn() as conn:
            job = rpc(conn, "claim_job", self.worker_id)
        return job if job and job.get("job_id") else None

    def heartbeat(self, job_id: str, stage: str | None = None) -> bool:
        """-> False when this worker no longer holds the job."""
        with self.conn() as conn:
            return bool(rpc(conn, "heartbeat_job", job_id, self.worker_id, stage))

    # ------------------------------------------------------------------ loop
    def run_once(self) -> str | None:
        """Claim one job and process it. -> final status, or None when the queue is empty."""
        job = self.claim()
        if job is None:
            return None
        return self.process(job)

    def run_forever(self) -> None:
        self.register()
        self.log(f"polling (version {self.version})")
        while not self._stop.is_set():
            try:
                status = self.run_once()
            except Exception as exc:  # noqa: BLE001 - keep polling; the job was failed already
                self.log(f"loop error: {type(exc).__name__}: {exc}")
                status = None
            if status is None:
                self._stop.wait(max(0.5, float(self.settings.worker_poll_seconds)))

    def stop(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------------ one job
    def process(self, job: dict) -> str:
        job_id = str(job["job_id"])
        kind = job["kind"]
        self.log(f"job {job_id} kind={kind} attempt={job.get('attempts')}")
        hb = Heartbeat(lambda stage: self.heartbeat(job_id, stage),
                       self.settings.worker_heartbeat_seconds)
        try:
            with hb:
                with tempfile.TemporaryDirectory(prefix="ia-worker-") as tmp:
                    if kind == "ingest":
                        return self._ingest(job, Path(tmp), hb)
                    if kind == "recompute":
                        return self._recompute(job, Path(tmp), hb)
                    if kind == "redact":
                        return self._redact(job, Path(tmp), hb)
                    raise JobFailure(f"unknown job kind {kind}")
        except Exception as exc:  # noqa: BLE001 - every failure becomes a job state (§5.4)
            if is_stale(exc):
                self.log("  stale: another worker owns this job now")
                return "stale"
            return self._fail(job, exc, hb)

    # ------------------------------------------------------------------ stages
    def _stage(self, hb: Heartbeat, stage: str) -> None:
        hb.set_stage(stage)
        hb.check()
        self.log(f"  stage {stage}")

    def _ingest(self, job: dict, tmp: Path, hb: Heartbeat) -> str:
        job_id = str(job["job_id"])
        ext = job.get("ext") or ".dem"
        self._stage(hb, "downloading")
        if not self.store.has_incoming(job_id, ext):
            raise UploadMissing("the uploaded file is not in storage")
        local = self.store.download_incoming(job_id, ext, tmp / f"upload{ext}")

        self._stage(hb, "verifying")
        if not local.is_file():
            raise UploadMissing("the uploaded file is missing")
        size = local.stat().st_size
        if job.get("declared_size") and size != int(job["declared_size"]):
            raise InputFailure(f"uploaded {size} bytes, declared {job['declared_size']}")
        check_magic(local, ext)
        upload_sha = sha256_file(local)
        if job.get("declared_sha256") and upload_sha != job["declared_sha256"]:
            self.log(f"  declared sha256 differs from the file ({upload_sha[:12]}); using the file")

        with demo_file(local, MAX_DEMO_BYTES) as (plain, dem_sha):
            existing = self._match_for(dem_sha)
            if existing is not None:
                # §5.3 match layer: the .dem is already in the library, no parse needed.
                self._stage(hb, "storing")
                result = self._finish(job, {
                    "status": "duplicate",
                    "dem_sha256": dem_sha,
                    "upload_sha256": upload_sha,
                    "versions": rows.versions_payload(components(), pipeline_version()),
                })
                self.store.delete_incoming(job_id)
                return result["status"]

            self._stage(hb, "parsing")
            bundle = self.run_match_fn(plain)

        self._stage(hb, "computing")
        bundle_dir = tmp / "bundle"
        manifest = write_bundle(bundle, bundle_dir)

        # A player who asked for redaction before this ingest must not reach R2 unredacted (§9).
        player_ids = [str(s) for s in bundle.events["players"]["steam_id"]]
        hidden = self._redacted_ids(player_ids)
        if hidden:
            from iaserver.pipeline.redact import redact_bundle

            salt = self.settings.require_redaction_salt()
            names = {str(s): str(n) for s, n in zip(bundle.events["players"]["steam_id"],
                                                    bundle.events["players"]["name"])}
            redact_bundle(bundle_dir, hidden, salt, names)
            self._register_pseudonyms(hidden, salt)
            # the manifest on disk now describes the redacted files (review R89)
            manifest = json.loads((bundle_dir / "manifest.json").read_text(encoding="utf-8"))

        self._stage(hb, "storing")
        self.store.upload_bundle(bundle_dir, bundle.sha256)
        payload = rows.bundle_payload(manifest, bundle.events, bundle.derived,
                                      versions=bundle.versions)
        payload["upload_sha256"] = upload_sha
        payload["dem_sha256"] = bundle.sha256
        payload["redacted_steam_ids"] = hidden
        result = self._finish(job, payload)
        self._record_source(bundle.sha256, payload["match"].get("source"))
        self.store.delete_incoming(job_id)
        return result["status"]

    def _record_source(self, dem_sha256: str, source: str | None) -> None:
        """Stamp `matches.source` (upload / mm / faceit). `finish_job` keeps its own column list,
        so this is one extra RPC after it; a failure only loses the icon, never the match."""
        if not source:
            return
        try:
            with self.conn() as conn:
                rpc(conn, "register_match_source", dem_sha256, source)
        except Exception as exc:  # noqa: BLE001 - the match is already stored
            self.log(f"  WARN: match source not recorded: {type(exc).__name__}: {exc}")

    def _recompute(self, job: dict, tmp: Path, hb: Heartbeat) -> str:
        job_id = str(job["job_id"])
        progress = job.get("progress") or {}
        targets = progress.get("targets") or []
        if not targets:
            raise JobFailure("recompute job has no targets in progress")
        parse_versions = {t.get("parse_version") for t in targets}
        if len(parse_versions) > 1:
            raise JobFailure(f"recompute targets mix parse versions: {sorted(parse_versions)}")

        done_targets: list[dict] = []
        for target in targets:
            dem_sha = target["dem_sha256"]
            if target.get("rollback_to"):
                # §3: rollback only repoints PG at a derived prefix that is still in R2.
                done_targets.append({
                    "match_id": target["match_id"],
                    "version": target["rollback_to"],
                    "artifacts": [self._remote_artifact(target["match_id"], dem_sha,
                                                       target["rollback_to"])],
                })
                continue
            self._stage(hb, f"downloading {dem_sha[:8]}")
            bundle_dir = tmp / dem_sha
            # replay: the precomputed analysis rebuilds the zone overlay / team patterns from it
            self.store.download_bundle(dem_sha, bundle_dir,
                                       layers=("events", "snapshot", "replay"))
            self._stage(hb, f"computing {dem_sha[:8]}")
            manifest = recompute(bundle_dir)
            target_version = manifest["pipeline_version"]
            self._stage(hb, f"storing {dem_sha[:8]}")
            uploaded = self.store.upload_bundle(bundle_dir, dem_sha, layers=("derived", "analysis"))
            layers = {name: uploaded["manifest"]["layers"][name]
                      for name in ("derived", "analysis")
                      if name in uploaded["manifest"]["layers"]}
            done_targets.append({
                "match_id": target["match_id"],
                "version": target_version,
                "artifacts": rows.artifact_rows({"layers": layers}),
                # every target registers its own version before matches.pipeline_version moves
                "versions": rows.versions_payload(
                    components(parse_version=target.get("parse_version")), target_version),
            })

        return self._finish(job, {
            "targets": done_targets,
            "version": done_targets[-1]["version"],
            # a rollback only repoints PG; it must not move the global is_current flag (R76)
            "set_current": not any(t.get("rollback_to") for t in targets),
        })["status"]

    def _remote_artifact(self, match_id: str, dem_sha: str, version: str) -> dict:
        """match_artifacts row for a derived prefix that already exists in R2 (rollback).

        The files are downloaded to hash them and count their rows, so the row is complete
        (review R76)."""
        import hashlib
        import io

        import pandas as pd

        prefix = f"{self.store.bundle_prefix(dem_sha)}/derived/{version}"
        objects = self.store.list(prefix + "/")
        if not objects:
            raise JobFailure(f"rollback target derived/{version} is not in storage")
        required = self._artifact_files(match_id, version)
        if required is None:
            raise JobFailure(f"rollback target derived/{version} has no artifact row")
        missing = set(required) - {Path(o.key).name for o in objects}
        if missing:
            raise JobFailure(f"rollback target derived/{version} misses {sorted(missing)[:3]}")
        files: dict[str, dict] = {}
        total = 0
        for o in objects:
            data = self.store.get_bytes(o.key)
            total += len(data)
            entry: dict = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            if o.key.endswith(".parquet"):
                try:
                    entry["rows"] = int(len(pd.read_parquet(io.BytesIO(data))))
                except Exception:  # noqa: BLE001 - rows are informational
                    entry["rows"] = None
            files[Path(o.key).name] = entry
        return {"layer": "derived", "version": version,
                "r2_prefix": f"derived/{version}", "bytes": total, "files": files}

    # ------------------------------------------------------------------ helpers
    def _redact(self, job: dict, tmp: Path, hb: Heartbeat) -> str:
        """§9: rewrite the Parquet / meta.json files of every match of the requester."""
        from iaserver.pipeline.redact import redact_bundle

        progress = job.get("progress") or {}
        steam_ids = [str(s) for s in (progress.get("steam_ids") or [])]
        targets = progress.get("targets") or []
        if not steam_ids:
            raise JobFailure("redact job has no steam_ids in progress")
        if not targets:
            # nothing stored for this player: nothing to rewrite
            return self._finish(job, {"steam_ids": steam_ids, "match_ids": []})["status"]
        salt = self.settings.require_redaction_salt()
        match_ids: list[str] = []
        redacted_targets: list[dict] = []
        for target in targets:
            dem_sha = target["dem_sha256"]
            match_ids.append(target["match_id"])
            self._stage(hb, f"downloading {dem_sha[:8]}")
            bundle_dir = tmp / dem_sha
            manifest = self.store.download_bundle(dem_sha, bundle_dir)
            # Old derived prefixes would resurrect unredacted rows through a rollback: drop them
            # (the current prefix is re-written below) and clear the history.
            dropped: list[str] = []
            for old in manifest.get("derived_history", []):
                self.store.delete_prefix(
                    f"{self.store.bundle_prefix(dem_sha)}/{old['prefix']}/")
                dropped.append(old["prefix"].rsplit("/", 1)[-1])
            if manifest.get("derived_history"):
                manifest["derived_history"] = []
                (bundle_dir / "manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
            self._stage(hb, f"redacting {dem_sha[:8]}")
            names = dict(target.get("names") or {})
            if not names and target.get("name") and steam_ids:
                names = {steam_ids[0]: target["name"]}
            redact_bundle(bundle_dir, steam_ids, salt, names)
            self._stage(hb, f"storing {dem_sha[:8]}")
            uploaded = self.store.upload_bundle(bundle_dir, dem_sha)
            redacted_targets.append({
                "match_id": target["match_id"],
                "artifacts": rows.artifact_rows(uploaded["manifest"]["layers"]),
                "dropped_derived_versions": sorted(set(dropped)),
            })
        self._register_pseudonyms(steam_ids, salt)      # one round trip for every target
        return self._finish(job, {
            "steam_ids": steam_ids, "match_ids": match_ids, "targets": redacted_targets,
        })["status"]

    def _match_for(self, dem_sha256: str) -> dict | None:
        with self.conn() as conn:
            return rpc(conn, "match_by_dem", dem_sha256)

    def _artifact_files(self, match_id: str, version: str) -> dict | None:
        with self.conn() as conn:
            return rpc(conn, "derived_artifact_files", match_id, version)

    def _redacted_ids(self, steam_ids: list[str]) -> list[str]:
        if not steam_ids:
            return []
        with self.conn() as conn:
            hidden = rpc(conn, "redacted_ids", steam_ids)
        return [str(s) for s in (hidden or [])]

    def _register_pseudonyms(self, steam_ids: list[str], salt: str) -> None:
        """Record the id -> hash mapping the API needs to label a hidden player (review R161).

        The API never holds `REDACTION_SALT`; it only reads these hashes from
        `redacted_pseudonyms`. Idempotent: the pseudonym is a pure hash of (salt, id).
        """
        from iaserver.pipeline.redact import pseudonym

        pairs = {str(sid): pseudonym(str(sid), salt) for sid in steam_ids if sid}
        if not pairs:
            return
        with self.conn() as conn:
            rpc(conn, "register_redacted_pseudonyms", Jsonb(pairs))

    def _finish(self, job: dict, payload: dict) -> dict:
        with self.conn() as conn:
            # Take the same per-steam-id advisory locks that redact_current_user takes, so the
            # two transactions serialise before the match rows are written; finish_job also
            # locks internally, this is the outer, earlier acquisition (review R96/R102).
            ids = sorted({str(p.get("steam_id")) for p in payload.get("players", [])
                          if p.get("steam_id")})
            for sid in ids:
                conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (sid,))
            return rpc(conn, "finish_job", str(job["job_id"]), self.worker_id, Jsonb(payload))

    def _record_error(self, job: dict, stage: str | None, fault: str, code: str,
                      message: str, trace: str) -> None:
        try:
            with self.conn() as conn:
                conn.execute(
                    """insert into job_errors (job_id, attempt, stage, worker_id,
                                               pipeline_version, error_code, message, traceback)
                       values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (job["job_id"], job.get("attempts"), stage, self.worker_id,
                     self.version, code, message[:2000], trace[-8000:]),
                )
        except Exception as exc:  # noqa: BLE001 - never let logging hide the real failure
            self.log(f"  cannot record job_errors: {type(exc).__name__}: {exc}")

    def _fail(self, job: dict, exc: BaseException, hb: Heartbeat) -> str:
        fault, code, message = classify(exc)
        self.log(f"  FAILED ({fault}/{code}) at {hb.stage}: {message}")

        # §5.4: a parse timeout gets exactly one retry; everything else follows fail_job's rule
        # (input faults never retry, infra retries while attempts are left).
        retry = not (code == "parse_timeout" and int(job.get("attempts") or 0) >= 2)

        with self.conn() as conn:
            result = rpc(conn, "fail_job", str(job["job_id"]), self.worker_id, fault, code,
                         message[:2000], retry)
        status = result.get("status")
        if status == "stale":
            self.log("  stale: fail ignored")
            return "stale"

        self._record_error(job, hb.stage, fault, code, message, traceback.format_exc())
        if status == "failed" and job["kind"] == "ingest":
            # §5.5: only a permanently failed job keeps its demo, in failed/{job}/.
            ext = job.get("ext") or ".dem"
            try:
                if not self.store.has_incoming(str(job["job_id"]), ext):
                    self.log("  nothing to move to failed/ (the upload was never there)")
                else:
                    self.store.move_to_failed(str(job["job_id"]), ext, {
                        "code": code, "fault": fault, "message": message[:2000],
                        "stage": hb.stage, "pipeline_version": self.version,
                    })
            except R2Error as move_exc:
                self.log(f"  cannot move the demo to failed/: {move_exc}")
        return status or "failed"
