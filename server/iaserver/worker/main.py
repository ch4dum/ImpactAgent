"""Pull worker (backend.md §5): claim_job -> download -> verify -> parse -> bundle -> R2 -> finish.

The worker is the only component that touches the demo itself. It speaks to Postgres through
`worker_role` (only the job functions, backend.md §2.3) and to R2 through `R2Store`. Failures
are classified into the three fault classes of §5.4 so the job gets retried (infra) or closed
(input / ours) with a user-facing message.
"""

from __future__ import annotations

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


class InfraFailure(JobFailure):
    fault = "infra"
    code = "infra"


def classify(exc: BaseException) -> tuple[str, str, str]:
    """-> (fault, code, message) for fail_job (§5.4)."""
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


class Heartbeat:
    """Calls heartbeat_job every `interval` seconds while a job is running (§5.2)."""

    def __init__(self, beat: Callable[[str], None], interval: float):
        self._beat = beat
        self.interval = max(1.0, float(interval))
        self.stage = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "Heartbeat":
        self._thread = threading.Thread(target=self._loop, name="ia-heartbeat", daemon=True)
        self._thread.start()
        return self

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self._beat(self.stage)
            except Exception:  # noqa: BLE001 - a missed heartbeat must not kill the job
                pass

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

    def heartbeat(self, job_id: str, stage: str | None = None) -> None:
        with self.conn() as conn:
            rpc(conn, "heartbeat_job", job_id, self.worker_id, stage,
                Jsonb({"stage": stage}) if stage else None)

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

        def beat(stage: str) -> None:
            self.heartbeat(job_id, stage)

        try:
            with Heartbeat(beat, self.settings.worker_heartbeat_seconds) as hb:
                self._hb = hb
                with tempfile.TemporaryDirectory(prefix="ia-worker-") as tmp:
                    if kind == "ingest":
                        return self._ingest(job, Path(tmp), hb)
                    if kind == "recompute":
                        return self._recompute(job, Path(tmp), hb)
                    raise JobFailure(f"unknown job kind {kind}")
        except Exception as exc:  # noqa: BLE001 - every failure becomes a job state (§5.4)
            return self._fail(job, exc)
        finally:
            self._hb = None

    # ------------------------------------------------------------------ stages
    def _stage(self, hb: Heartbeat, stage: str) -> None:
        hb.stage = stage
        self.log(f"  stage {stage}")

    def _ingest(self, job: dict, tmp: Path, hb: Heartbeat) -> str:
        job_id = str(job["job_id"])
        ext = job.get("ext") or ".dem"
        self._stage(hb, "downloading")
        local = self.store.download_incoming(job_id, ext, tmp / f"upload{ext}")

        self._stage(hb, "verifying")
        if not local.is_file():
            raise InputFailure("uploaded file is missing")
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
                # §5.3 match layer: the .dem is already in the library, so no parse is needed.
                self._stage(hb, "storing")
                result = self._finish(job, {
                    "status": "duplicate",
                    "dem_sha256": dem_sha,
                    "versions": rows.versions_payload(components(), pipeline_version()),
                })
                self.store.delete_incoming(job_id)
                return result["status"]

            self._stage(hb, "parsing")
            bundle = self.run_match_fn(plain)

        self._stage(hb, "computing")
        bundle_dir = tmp / "bundle"
        manifest = write_bundle(bundle, bundle_dir)

        self._stage(hb, "storing")
        self.store.upload_bundle(bundle_dir, bundle.sha256)
        payload = rows.bundle_payload(manifest, bundle.events, bundle.derived,
                                      versions=bundle.versions)
        result = self._finish(job, payload)
        self.store.delete_incoming(job_id)
        return result["status"]

    def _recompute(self, job: dict, tmp: Path, hb: Heartbeat) -> str:
        job_id = str(job["job_id"])
        progress = job.get("progress") or {}
        targets = progress.get("targets") or []
        if not targets:
            raise JobFailure("recompute job has no targets in progress")

        version = None
        artifacts: list[dict] = []
        match_ids: list[str] = []
        parse_version = targets[0].get("parse_version")
        for target in targets:
            dem_sha = target["dem_sha256"]
            match_ids.append(target["match_id"])
            self._stage(hb, f"downloading {dem_sha[:8]}")
            bundle_dir = tmp / dem_sha
            self.store.download_bundle(dem_sha, bundle_dir, layers=("events", "snapshot"))
            self._stage(hb, f"computing {dem_sha[:8]}")
            manifest = recompute(bundle_dir)
            version = manifest["pipeline_version"]
            self._stage(hb, f"storing {dem_sha[:8]}")
            uploaded = self.store.upload_bundle(bundle_dir, dem_sha, layers=("derived",))
            artifacts = rows.artifact_rows(
                {"layers": {"derived": uploaded["manifest"]["layers"]["derived"]}})

        return self._finish(job, {
            "match_ids": match_ids,
            "version": version,
            "artifacts": artifacts,
            "versions": rows.versions_payload(components(parse_version=parse_version), version),
        })["status"]

    # ------------------------------------------------------------------ helpers
    def _match_for(self, dem_sha256: str) -> dict | None:
        with self.conn() as conn:
            return rpc(conn, "match_by_dem", dem_sha256)

    def _finish(self, job: dict, payload: dict) -> dict:
        with self.conn() as conn:
            return rpc(conn, "finish_job", str(job["job_id"]), self.worker_id, Jsonb(payload))

    def _record_error(self, job: dict, fault: str, code: str, message: str,
                      trace: str) -> None:
        try:
            with self.conn() as conn:
                conn.execute(
                    """insert into job_errors (job_id, attempt, stage, worker_id,
                                               pipeline_version, error_code, message, traceback)
                       values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (job["job_id"], job.get("attempts"), job.get("stage"), self.worker_id,
                     self.version, code, message[:2000], trace[-8000:]),
                )
        except Exception as exc:  # noqa: BLE001 - never let logging hide the real failure
            self.log(f"  cannot record job_errors: {type(exc).__name__}: {exc}")

    def _fail(self, job: dict, exc: BaseException) -> str:
        fault, code, message = classify(exc)
        self.log(f"  FAILED ({fault}/{code}): {message}")
        self._record_error(job, fault, code, message, traceback.format_exc())
        if job["kind"] == "ingest" and fault != "infra":
            ext = job.get("ext") or ".dem"
            try:
                self.store.move_to_failed(str(job["job_id"]), ext, {
                    "code": code, "fault": fault, "message": message[:2000],
                    "stage": job.get("stage"), "pipeline_version": self.version,
                })
            except R2Error as move_exc:
                self.log(f"  cannot move the demo to failed/: {move_exc}")
        with self.conn() as conn:
            result = rpc(conn, "fail_job", str(job["job_id"]), self.worker_id, fault, code,
                         message[:2000])
        return result.get("status", "failed")


def main(once: bool = False) -> int:
    worker = Worker()
    if once:
        status = worker.run_once()
        print(status or "no job")
        return 0
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        worker.stop()
    return 0
