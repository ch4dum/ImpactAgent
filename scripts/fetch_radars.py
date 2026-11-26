"""Download the replay / Map Zones radar assets from MurkyYT/cs2-map-icons (replay-standard §8.1).

    python scripts/fetch_radars.py            # download the pinned commit into web/public/radar
    python scripts/fetch_radars.py --check    # verify the committed files against the manifest

One pinned commit supplies BOTH the images (`images/radars/<map>_radar_psd.png`, plus
`<map>_lower_radar_psd.png`) and the overview values (`data/radar_info/<map>.txt`), so a radar and
its coordinates are always the same game build. The images are Valve's own overhead textures
(extracted from the CS2 depot by that repo); two of the entries we keep (`de_debris`,
`de_eldorado`, `de_poseidon`) are community RadGen renders because the game ships no radar for
them - SOURCE.md records which is which.

The PNGs are copied byte-for-byte to `web/public/radar/` (no re-encoding: the browser gets the
native resolution). The radar_info txts are kept in `data/cs2-radars/` so `scripts/replay_maps.py`
can rebuild `maps.json` offline, and `manifest.json` pins the commit + sha256 of every file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "public" / "radar"
INFO = ROOT / "data" / "cs2-radars"
MANIFEST = INFO / "manifest.json"

#: Pinned commit of MurkyYT/cs2-map-icons: `manifest 8225060435969537482`, 2026-11-20.
COMMIT = "e4084ea21b0093603e984d53f255a66851dbf9e2"
COMMIT_DATE = "2026-11-20"
RAW = f"https://raw.githubusercontent.com/MurkyYT/cs2-map-icons/{COMMIT}"

#: The maps the product serves a radar for: every CS2 map plus the three community maps we used to
#: fall back to a mesh drawing for. A map missing here has no radar at all and the replay says so.
MAPS = [
    "cs_italy", "cs_office",
    "de_ancient", "de_anubis", "de_cache", "de_cbble", "de_debris", "de_dust2",
    "de_eldorado", "de_inferno", "de_mirage", "de_nuke", "de_overpass", "de_poseidon",
    "de_train", "de_vertigo",
]

#: Preferred file order per map. RadGen-rendered maps carry several historical renders; the ones
#: listed first are the current build (`available.json` order).
PREFER = {
    "de_eldorado": ["de_eldorado_v20_radar_tga.png", "de_eldorado_radar_tga.png"],
    "de_cache": ["de_cache_radar_psd.png"],
    "de_cbble": ["de_cbble_radar_psd.png"],
}

UA = {"User-Agent": "ImpactAgent-radar-fetch"}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get(url: str) -> bytes:
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - fixed host
        return response.read()


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def pick(available: dict, map_name: str) -> tuple[str, str | None]:
    """-> (main radar filename, lower radar filename or None) for one map."""
    entry = available["maps"][map_name]
    names = [path.rsplit("/", 1)[-1] for path in entry["radar_paths"]]
    lower = next((name for name in names if "_lower_" in name), None)
    mains = [name for name in names if "_lower_" not in name]
    preferred = [name for name in PREFER.get(map_name, []) if name in mains]
    ordered = preferred + [name for name in mains if name not in preferred]
    if not ordered:
        raise SystemExit(f"{map_name}: no upper radar in the pinned commit")
    return ordered[0], lower


def download(dry_run: bool) -> int:
    available = json.loads(get(f"{RAW}/data/available.json"))
    OUT.mkdir(parents=True, exist_ok=True)
    INFO.mkdir(parents=True, exist_ok=True)
    files: dict[str, dict] = {}
    missing: list[str] = []
    for map_name in MAPS:
        if map_name not in available["maps"]:
            missing.append(f"{map_name}: not in the pinned build")
            continue
        main, lower = pick(available, map_name)
        wanted = [(f"{map_name}.png", f"images/radars/{main}")]
        if lower:
            wanted.append((f"{map_name}_lower.png", f"images/radars/{lower}"))
        for target_name, remote in wanted:
            data = get(f"{RAW}/{remote}")
            width, height = png_size(data)
            if not dry_run:
                (OUT / target_name).write_bytes(data)
            files[target_name] = {
                "url": f"{RAW}/{remote}",
                "sha256": sha256(data),
                "bytes": len(data),
                "width": width,
                "height": height,
                "generated": "RadGen" if "_tga" in remote else "Valve",
            }
            print(f"{map_name}: {target_name} {width}x{height} {len(data) // 1024} KiB")
        info = get(f"{RAW}/data/radar_info/{map_name}.txt")
        if not dry_run:
            (INFO / f"{map_name}.txt").write_bytes(info)
        files[f"radar_info/{map_name}.txt"] = {
            "url": f"{RAW}/data/radar_info/{map_name}.txt",
            "sha256": sha256(info),
            "bytes": len(info),
        }

    manifest = {
        "repo": "MurkyYT/cs2-map-icons",
        "commit": COMMIT,
        "commit_date": COMMIT_DATE,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "license": "Valve game assets (overhead map textures); RadGen renders for the maps the "
                   "game ships no radar for",
        "files": files,
        "missing": missing,
    }
    if dry_run:
        print(json.dumps({k: len(v) for k, v in [("files", files)]}, indent=1))
        return 0
    MANIFEST.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {MANIFEST.relative_to(ROOT)} ({len(files)} files)")
    for line in missing:
        print(f"MISSING {line}")
    return 1 if missing else 0


def check() -> int:
    if not MANIFEST.is_file():
        print(f"{MANIFEST.relative_to(ROOT)} missing: run scripts/fetch_radars.py")
        return 1
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems = []
    for name, item in manifest["files"].items():
        # radar_info is stored flat in data/cs2-radars/, the images in web/public/radar/
        path = (INFO / name.removeprefix("radar_info/")) if name.startswith("radar_info/") \
            else (OUT / name)
        if not path.is_file():
            problems.append(f"{name}: missing")
            continue
        digest = sha256(path.read_bytes())
        if digest != item["sha256"]:
            problems.append(f"{name}: sha256 changed")
    for problem in problems:
        print(problem)
    print(f"radar assets: {len(manifest['files'])} files, "
          f"{'OK' if not problems else f'{len(problems)} problems'}")
    return 0 if not problems else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the committed files")
    parser.add_argument("--dry-run", action="store_true", help="download but do not write")
    args = parser.parse_args(argv)
    if args.check:
        return check()
    return download(args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
