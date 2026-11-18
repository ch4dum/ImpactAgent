"""In-memory stand-in for `iaserver.core.r2.R2Store` (worker / API tests that do not need R2)."""

from __future__ import annotations

import json
from pathlib import Path

from iaserver.core.r2 import EXTENSIONS, StoredObject


class FakeStore:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    # ------------------------------------------------------------------ keys
    def key(self, *parts: str) -> str:
        return "/".join(str(p).strip("/") for p in parts if str(p).strip("/"))

    def url(self, key: str) -> str:
        return f"fake://{key}"

    def incoming_key(self, job_id: str, ext: str) -> str:
        return self.key("incoming", job_id, f"upload{ext}")

    def failed_key(self, job_id: str, ext: str) -> str:
        return self.key("failed", job_id, f"upload{ext}")

    def bundle_prefix(self, dem_sha256: str) -> str:
        return self.key("matches", dem_sha256)

    def manifest_key(self, dem_sha256: str) -> str:
        return self.key("matches", dem_sha256, "manifest.json")

    # ------------------------------------------------------------------ objects
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream"):
        self.objects[key] = data
        return StoredObject(key, len(data))

    def put_file(self, key: str, path: str | Path, content_type: str | None = None):
        self.objects[key] = Path(path).read_bytes()
        return StoredObject(key, len(self.objects[key]))

    def put_json(self, key: str, obj: dict):
        return self.put_bytes(key, json.dumps(obj).encode("utf-8"), "application/json")

    def get_bytes(self, key: str) -> bytes:
        return self.objects[key]

    def get_json(self, key: str) -> dict:
        return json.loads(self.objects[key].decode("utf-8"))

    def get_file(self, key: str, dest: str | Path) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.objects[key])
        return dest

    def head(self, key: str) -> StoredObject | None:
        return StoredObject(key, len(self.objects[key])) if key in self.objects else None

    def has_incoming(self, job_id: str, ext: str) -> bool:
        return self.incoming_key(job_id, ext) in self.objects

    def upload_incoming(self, job_id: str, path: str | Path, ext: str) -> str:
        key = self.incoming_key(job_id, ext)
        self.put_file(key, path)
        return key

    def download_incoming(self, job_id: str, ext: str, dest: str | Path) -> Path:
        return self.get_file(self.incoming_key(job_id, ext), dest)

    def delete(self, key: str):
        self.objects.pop(key, None)

    def delete_prefix(self, prefix: str) -> int:
        keys = [k for k in self.objects if k.startswith(prefix)]
        for k in keys:
            del self.objects[k]
        return len(keys)

    def delete_incoming(self, job_id: str) -> int:
        return self.delete_prefix(self.key("incoming", job_id))

    def list(self, prefix: str) -> list[StoredObject]:
        return [StoredObject(k, len(v)) for k, v in self.objects.items() if k.startswith(prefix)]

    def copy(self, src: str, dst: str):
        self.objects[dst] = self.objects[src]

    def move_to_failed(self, job_id: str, ext: str, error: dict) -> str:
        src, dst = self.incoming_key(job_id, ext), self.failed_key(job_id, ext)
        if dst not in self.objects:
            if src not in self.objects:
                raise FileNotFoundError(src)
            self.copy(src, dst)
        self.put_json(self.key("failed", job_id, "error.json"), error)
        self.delete_incoming(job_id)
        return dst

    def restore_failed(self, job_id: str) -> str | None:
        ups = [o for o in self.list(self.key("failed", job_id)) if "upload" in o.key]
        if not ups:
            return None
        name = Path(ups[0].key).name
        ext = next((e for e in EXTENSIONS if name.endswith(e)), ".dem")
        dst = self.incoming_key(job_id, ext)
        self.copy(ups[0].key, dst)
        self.delete(ups[0].key)
        return dst

    # ------------------------------------------------------------------ bundles
    def upload_bundle(self, bundle_dir, dem_sha256: str, *, verify: bool = True,
                      layers: tuple[str, ...] | None = None) -> dict:
        d = Path(bundle_dir)
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        prefix = self.bundle_prefix(dem_sha256)
        files = 0
        for layer, info in manifest["layers"].items():
            if layers is not None and layer not in layers:
                continue
            for name in info["files"]:
                path = d / info["prefix"] / name
                self.put_file(f"{prefix}/{info['prefix']}/{name}", path)
                files += 1
        self.put_json(self.manifest_key(dem_sha256), manifest)
        return {"prefix": prefix, "files": files, "manifest": manifest}

    def download_bundle(self, dem_sha256: str, dest, *, layers=None, verify: bool = True) -> dict:
        dest = Path(dest)
        manifest = self.get_json(self.manifest_key(dem_sha256))
        prefix = self.bundle_prefix(dem_sha256)
        for layer, info in manifest["layers"].items():
            if layers is not None and layer not in layers:
                continue
            for name in info["files"]:
                self.get_file(f"{prefix}/{info['prefix']}/{name}", dest / info["prefix"] / name)
        (dest / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return manifest

    def bundle_manifest(self, dem_sha256: str) -> dict:
        return self.get_json(self.manifest_key(dem_sha256))

    def presign_put(self, key: str, size: int, content_type: str = "application/octet-stream",
                    expires: int | None = None) -> str:
        return f"fake://put/{key}?size={size}"

    def delete_bundle(self, dem_sha256: str) -> int:
        return self.delete_prefix(self.bundle_prefix(dem_sha256) + "/")
