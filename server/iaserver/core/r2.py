"""Cloudflare R2 storage (backend.md §3, §4, §5.5).

One bucket, separated by prefix:

  incoming/{job_id}/upload.<ext>      temporary, lifecycle 2 days
  failed/{job_id}/upload.<ext>        + error.json, lifecycle 7 days
  matches/{dem_sha256}/…              the bundle (§3)

Every key goes through `settings.r2_key_prefix` first (empty in dev, `test/…` in automated
tests), so a test run cannot touch production keys. boto3 talks to the S3 API of R2; the
browser gets a presigned PUT and never sees the credentials.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from iaserver.core.settings import Settings, get_settings

# Magic bytes per accepted upload extension (backend.md §4).
MAGIC = {
    ".dem": (b"PBDEMS2",),
    ".dem.bz2": (b"BZh",),
    ".dem.gz": (b"\x1f\x8b",),
    ".dem.zst": (b"\x28\xb5\x2f\xfd",),
}
EXTENSIONS = tuple(MAGIC)
LAYERS = ("events", "snapshot", "derived", "replay")
CONTENT_TYPES = {".json": "application/json", ".parquet": "application/octet-stream"}
CHUNK = 1 << 20


class R2Error(RuntimeError):
    """Storage failure: an `infra` fault for the worker unless a subclass says otherwise."""


class R2PermissionError(R2Error):
    """The token may not do this (e.g. bucket lifecycle needs an admin token)."""


class InvalidUpload(R2Error):
    """The file is not what its extension claims: an `input` fault."""


class ManifestMismatch(R2Error):
    """A bundle file does not match manifest.json: re-upload or re-parse it."""


def extension_of(filename: str) -> str:
    """`.dem` / `.dem.bz2` / `.dem.gz` / `.dem.zst` from a filename; InvalidUpload otherwise."""
    name = Path(filename).name.lower()
    for ext in EXTENSIONS:
        if name.endswith(ext):
            return ext
    raise InvalidUpload(f"unsupported file extension: {Path(filename).name}")


def check_magic(path: str | Path, ext: str) -> None:
    """Reject a file whose first bytes do not match its extension (backend.md §4)."""
    path = Path(path)
    with path.open("rb") as fh:
        head = fh.read(8)
    if not any(head.startswith(m) for m in MAGIC[ext]):
        raise InvalidUpload(f"{path.name}: content does not look like {ext}")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


@dataclass
class StoredObject:
    key: str
    bytes: int
    etag: str = ""
    last_modified: str | None = None


def r2_available(settings: Settings | None = None) -> tuple[bool, str]:
    """(usable?, reason). Tests skip instead of failing when R2 credentials are absent.
    With R2_ENDPOINT set (MinIO) the account id is not needed (review R33)."""
    s = settings or get_settings()
    if not (s.r2_access_key_id.get_secret_value() and s.r2_secret_access_key.get_secret_value()):
        return False, "R2 credentials are not set"
    if not s.r2_endpoint and not s.r2_account_id:
        return False, "neither R2_ACCOUNT_ID nor R2_ENDPOINT is set"
    try:
        R2Store(settings=s).head_bucket()
        return True, "ok"
    except Exception as exc:  # noqa: BLE001 - any failure means "skip"
        return False, f"{type(exc).__name__}: {exc}"


class R2Store:
    def __init__(self, settings: Settings | None = None, client: Any = None):
        s = settings or get_settings()
        self.settings = s
        self.bucket = s.r2_bucket
        self.prefix = s.normalized_key_prefix()
        self._client = client

    # ------------------------------------------------------------------ plumbing
    @property
    def client(self):
        if self._client is None:
            s = self.settings
            self._client = boto3.client(
                "s3",
                endpoint_url=s.r2_endpoint_url,
                aws_access_key_id=s.r2_access_key_id.get_secret_value(),
                aws_secret_access_key=s.r2_secret_access_key.get_secret_value(),
                region_name=s.r2_region,
                config=Config(signature_version="s3v4", retries={"max_attempts": 3},
                              max_pool_connections=16,
                              s3={"addressing_style": s.r2_addressing_style}),
            )
        return self._client

    def key(self, *parts: str) -> str:
        rel = "/".join(str(p).strip("/") for p in parts if str(p).strip("/"))
        return f"{self.prefix}{rel}"

    def url(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    def head_bucket(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"bucket {self.bucket}: {exc}") from exc

    # ------------------------------------------------------------------ objects
    def put_file(self, key: str, path: str | Path, content_type: str | None = None) -> StoredObject:
        path = Path(path)
        extra = {"ContentType": content_type or CONTENT_TYPES.get(path.suffix,
                                                                  "application/octet-stream")}
        try:
            self.client.upload_file(str(path), self.bucket, key, ExtraArgs=extra)
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"upload {key}: {exc}") from exc
        return StoredObject(key, path.stat().st_size)

    def put_bytes(self, key: str, data: bytes,
                  content_type: str = "application/octet-stream") -> StoredObject:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"put {key}: {exc}") from exc
        return StoredObject(key, len(data))

    def put_json(self, key: str, obj: dict) -> StoredObject:
        data = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        return self.put_bytes(key, data, "application/json")

    def get_file(self, key: str, dest: str | Path) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.client.download_file(self.bucket, key, str(dest))
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"download {key}: {exc}") from exc
        return dest

    def get_bytes(self, key: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"get {key}: {exc}") from exc

    def get_json(self, key: str) -> dict:
        return json.loads(self.get_bytes(key).decode("utf-8"))

    def head(self, key: str) -> StoredObject | None:
        try:
            r = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in ("404", "NoSuchKey", "NotFound"):
                return None
            raise R2Error(f"head {key}: {exc}") from exc
        except BotoCoreError as exc:
            raise R2Error(f"head {key}: {exc}") from exc
        return StoredObject(key, int(r.get("ContentLength", 0)), str(r.get("ETag", "")).strip('"'),
                            str(r.get("LastModified")) if r.get("LastModified") else None)

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"delete {key}: {exc}") from exc

    def list(self, prefix: str) -> list[StoredObject]:
        out: list[StoredObject] = []
        token = None
        while True:
            kw: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kw["ContinuationToken"] = token
            try:
                page = self.client.list_objects_v2(**kw)
            except (ClientError, BotoCoreError) as exc:
                raise R2Error(f"list {prefix}: {exc}") from exc
            for obj in page.get("Contents", []):
                out.append(StoredObject(obj["Key"], int(obj["Size"]),
                                        str(obj.get("ETag", "")).strip('"'),
                                        str(obj["LastModified"]) if obj.get("LastModified") else None))
            if not page.get("IsTruncated"):
                return out
            token = page.get("NextContinuationToken")

    def delete_prefix(self, prefix: str) -> int:
        keys = [o.key for o in self.list(prefix)]
        for i in range(0, len(keys), 1000):
            batch = [{"Key": k} for k in keys[i:i + 1000]]
            try:
                self.client.delete_objects(Bucket=self.bucket,
                                           Delete={"Objects": batch, "Quiet": True})
            except (ClientError, BotoCoreError) as exc:
                raise R2Error(f"delete {len(batch)} objects under {prefix}: {exc}") from exc
        return len(keys)

    def copy(self, src_key: str, dst_key: str) -> None:
        try:
            self.client.copy_object(Bucket=self.bucket, Key=dst_key,
                                    CopySource={"Bucket": self.bucket, "Key": src_key})
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"copy {src_key} -> {dst_key}: {exc}") from exc

    # ------------------------------------------------------------------ presigned PUT (§4)
    def presign_put(self, key: str, size: int, content_type: str = "application/octet-stream",
                    expires: int | None = None) -> str:
        """URL that accepts exactly `size` bytes (Content-Length is signed) for 15 minutes."""
        try:
            return self.client.generate_presigned_url(
                "put_object",
                Params={"Bucket": self.bucket, "Key": key, "ContentLength": int(size),
                        "ContentType": content_type},
                ExpiresIn=int(expires or self.settings.r2_presign_seconds),
            )
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"presign {key}: {exc}") from exc

    def presign_get(self, key: str, expires: int | None = None) -> str:
        try:
            return self.client.generate_presigned_url(
                "get_object", Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=int(expires or self.settings.r2_presign_seconds))
        except (ClientError, BotoCoreError) as exc:
            raise R2Error(f"presign get {key}: {exc}") from exc

    # ------------------------------------------------------------------ demo uploads (§5.5)
    def incoming_key(self, job_id: str, ext: str) -> str:
        return self.key("incoming", job_id, f"upload{ext}")

    def failed_key(self, job_id: str, ext: str) -> str:
        return self.key("failed", job_id, f"upload{ext}")

    def upload_incoming(self, job_id: str, path: str | Path, ext: str) -> str:
        key = self.incoming_key(job_id, ext)
        self.put_file(key, path)
        return key

    def download_incoming(self, job_id: str, ext: str, dest: str | Path) -> Path:
        return self.get_file(self.incoming_key(job_id, ext), dest)

    def has_incoming(self, job_id: str, ext: str) -> bool:
        return self.head(self.incoming_key(job_id, ext)) is not None

    def delete_incoming(self, job_id: str) -> int:
        return self.delete_prefix(self.key("incoming", job_id))

    def move_to_failed(self, job_id: str, ext: str, error: dict) -> str:
        """incoming/{job}/upload.ext -> failed/{job}/upload.ext + error.json (§5.5).

        Idempotent (§5.2): a retried call skips the copy when failed/ already has the file."""
        src = self.incoming_key(job_id, ext)
        dst = self.failed_key(job_id, ext)
        if self.head(dst) is None:
            if self.head(src) is None:
                raise R2Error(f"move_to_failed: neither {src} nor {dst} exists")
            self.copy(src, dst)
        self.put_json(self.key("failed", job_id, "error.json"), error)
        self.delete_incoming(job_id)
        return dst

    def restore_failed(self, job_id: str) -> str | None:
        """failed/{job}/upload.* -> incoming/{job}/upload.* for an admin retry (§5.6).
        Idempotent: a second call returns the incoming key that already exists. Keeps
        failed/{job}/error.json so the history stays visible."""
        uploads = [o for o in self.list(self.key("failed", job_id))
                   if Path(o.key).name.startswith("upload")]
        if len(uploads) > 1:
            raise R2Error(f"restore_failed: {len(uploads)} uploads under failed/{job_id}, "
                          f"keeping only one is ambiguous")
        if not uploads:
            for ext in EXTENSIONS:
                if self.has_incoming(job_id, ext):
                    return self.incoming_key(job_id, ext)
            return None
        src = uploads[0]
        name = Path(src.key).name
        ext = next((e for e in EXTENSIONS if name.endswith(e)), None)
        if ext is None:
            raise R2Error(f"restore_failed: {src.key} has no known demo extension")
        dst = self.incoming_key(job_id, ext)
        if self.head(dst) is None:
            self.copy(src.key, dst)
        self.delete(src.key)
        return dst

    # ------------------------------------------------------------------ bundles (§3)
    def bundle_prefix(self, dem_sha256: str) -> str:
        return self.key("matches", dem_sha256)

    def manifest_key(self, dem_sha256: str) -> str:
        return self.key("matches", dem_sha256, "manifest.json")

    def bundle_manifest(self, dem_sha256: str) -> dict:
        return self.get_json(self.manifest_key(dem_sha256))

    def upload_bundle(self, bundle_dir: str | Path, dem_sha256: str,
                      *, verify: bool = True, layers: tuple[str, ...] | None = None) -> dict:
        """Upload every file of a local bundle (or only `layers`), checking it against
        manifest.json first. manifest.json is written last, so a half-finished upload is never
        readable; when only some layers are uploaded, every skipped layer must already be on
        R2 or the manifest would point at missing files (review R35)."""
        d = Path(bundle_dir)
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("dem_sha256") != dem_sha256:
            raise ManifestMismatch(f"manifest dem_sha256 {manifest.get('dem_sha256')} != {dem_sha256}")
        prefix = self.bundle_prefix(dem_sha256)
        if layers is not None:
            remote = {o.key for o in self.list(prefix + "/")}
            expected = {f"{prefix}/{info['prefix']}/{name}"
                        for name, info in ((n, i) for n, i in manifest["layers"].items()
                                           if n not in layers)
                        for name in info["files"]}
            missing = sorted(expected - remote)
            if missing:
                raise ManifestMismatch(f"{len(missing)} files of the other layers are not on R2 "
                                       f"yet, e.g. {missing[:3]}")
        uploaded = 0
        total = 0
        for layer, info in manifest["layers"].items():
            if layers is not None and layer not in layers:
                continue
            rel_prefix = info["prefix"]
            for name, expected in info["files"].items():
                path = d / rel_prefix / name
                if not path.is_file():
                    raise ManifestMismatch(f"{rel_prefix}/{name} is missing from {d}")
                if "sha256" not in expected or "bytes" not in expected:
                    raise ManifestMismatch(f"{rel_prefix}/{name}: manifest has no sha256 / bytes")
                if verify:
                    size = path.stat().st_size
                    if int(expected["bytes"]) != size:
                        raise ManifestMismatch(f"{rel_prefix}/{name}: {size} bytes, "
                                               f"manifest says {expected['bytes']}")
                    digest = sha256_file(path)
                    if digest != expected["sha256"]:
                        raise ManifestMismatch(f"{rel_prefix}/{name}: sha256 {digest} != "
                                               f"manifest {expected['sha256']}")
                self.put_file(f"{prefix}/{rel_prefix}/{name}", path)
                uploaded += 1
                total += path.stat().st_size
        self.put_json(self.manifest_key(dem_sha256), manifest)
        return {"prefix": prefix, "files": uploaded, "bytes": total, "manifest": manifest}

    def download_bundle(self, dem_sha256: str, dest: str | Path,
                        *, layers: tuple[str, ...] | None = None, verify: bool = True) -> dict:
        """Download a bundle to `dest` and verify every file's size and sha256."""
        dest = Path(dest)
        manifest = self.bundle_manifest(dem_sha256)
        if manifest.get("dem_sha256") != dem_sha256:
            raise ManifestMismatch(f"manifest dem_sha256 {manifest.get('dem_sha256')} != {dem_sha256}")
        prefix = self.bundle_prefix(dem_sha256)
        for layer, info in manifest["layers"].items():
            if layers is not None and layer not in layers:
                continue
            rel_prefix = info["prefix"]
            for name, expected in info["files"].items():
                if "sha256" not in expected or "bytes" not in expected:
                    raise ManifestMismatch(f"{rel_prefix}/{name}: manifest has no sha256 / bytes")
                target = dest / rel_prefix / name
                self.get_file(f"{prefix}/{rel_prefix}/{name}", target)
                if verify:
                    size = target.stat().st_size
                    if int(expected["bytes"]) != size:
                        raise ManifestMismatch(f"{rel_prefix}/{name}: {size} bytes, "
                                               f"manifest says {expected['bytes']}")
                    digest = sha256_file(target)
                    if digest != expected["sha256"]:
                        raise ManifestMismatch(f"{rel_prefix}/{name}: sha256 {digest} != "
                                               f"manifest {expected['sha256']}")
        (dest / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        return manifest

    def download_bundle_file(self, dem_sha256: str, rel_path: str, dest: str | Path) -> Path:
        return self.get_file(f"{self.bundle_prefix(dem_sha256)}/{rel_path.strip('/')}", dest)

    def delete_bundle(self, dem_sha256: str) -> int:
        return self.delete_prefix(self.bundle_prefix(dem_sha256))

    def list_bundle(self, dem_sha256: str) -> list[StoredObject]:
        return self.list(f"{self.bundle_prefix(dem_sha256)}/")

    # ------------------------------------------------------------------ lifecycle (§3)
    def lifecycle_rules(self, *, incoming_days: int | None = None,
                        failed_days: int | None = None) -> list[dict]:
        s = self.settings
        return [
            {"ID": "ia-incoming-expire", "Status": "Enabled",
             "Filter": {"Prefix": self.key("incoming") + "/"},
             "Expiration": {"Days": int(incoming_days or s.r2_incoming_ttl_days)}},
            {"ID": "ia-failed-expire", "Status": "Enabled",
             "Filter": {"Prefix": self.key("failed") + "/"},
             "Expiration": {"Days": int(failed_days or s.r2_failed_ttl_days)}},
        ]

    def apply_lifecycle(self, rules: list[dict] | None = None) -> list[dict]:
        """PUT the bucket lifecycle configuration. Needs a token with admin on the bucket."""
        rules = rules or self.lifecycle_rules()
        try:
            self.client.put_bucket_lifecycle_configuration(
                Bucket=self.bucket, LifecycleConfiguration={"Rules": rules})
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("AccessDenied", "Unauthorized", "InvalidRequest", "MethodNotAllowed"):
                raise R2PermissionError(
                    "the R2 token may not change the bucket lifecycle; apply these rules in the "
                    f"Cloudflare dashboard instead: {json.dumps(rules)}") from exc
            raise R2Error(f"lifecycle: {exc}") from exc
        return rules

    def get_lifecycle(self) -> list[dict]:
        try:
            r = self.client.get_bucket_lifecycle_configuration(Bucket=self.bucket)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("NoSuchLifecycleConfiguration", "404"):
                return []
            raise R2Error(f"lifecycle: {exc}") from exc
        return r.get("Rules", [])
