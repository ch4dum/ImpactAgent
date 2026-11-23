"""Inline the kill icons as SVG paths for the replay overlay (replay-standard §8.7).

The 2D replay draws weapon / grenade icons on the radar. Rasterising them (canvas `drawImage`, an
`<img>` at a fixed size, or a pre-tinted 32x32 buffer) blurs them and drops their aspect ratio, so
the radar icons are inlined as real SVG `<path>`s: the viewBox of the source file decides the ratio
and the caller only sets the rendered height (§8.7 "preserveAspectRatio=xMidYMid meet").

The paths are a static asset (`web/public/killicons/paths.json`, fetched once and cached) instead of
a TS module, so the icon set never inflates the JS bundle.

Source: `docs/cs2-killicons/svg/*.svg` (the same set as `web/public/killicons`, our own copy).

    python scripts/build_icon_paths.py [--check]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "cs2-killicons" / "svg"
TARGET = ROOT / "web" / "public" / "killicons" / "paths.json"

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_PATH_NUMBER = re.compile(r"(-?\d+\.\d{2,})")


def _viewbox(text: str) -> tuple[str, float, float]:
    match = re.search(r'viewBox="([^"]+)"', text)
    if match:
        parts = [float(value) for value in _NUMBER.findall(match.group(1))][:4]
        if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
            return (" ".join(f"{value:g}" for value in parts), parts[2], parts[3])
    width = re.search(r'width="([\d.]+)px"', text)
    height = re.search(r'height="([\d.]+)px"', text)
    if width and height:
        w, h = float(width.group(1)), float(height.group(1))
        return (f"0 0 {w:g} {h:g}", w, h)
    raise ValueError("no viewBox / width+height")


def _round_numbers(text: str) -> str:
    def fix(match: re.Match[str]) -> str:
        value = round(float(match.group(1)), 1)
        return f"{value:g}"

    return _PATH_NUMBER.sub(fix, text)


def _body(text: str) -> str:
    inner = re.sub(r"(?s)^.*?<svg[^>]*>", "", text)
    inner = re.sub(r"(?s)</svg>\s*$", "", inner)
    # the icons are white glyphs; the caller decides the colour with `fill`
    inner = re.sub(r'\sfill="#[fF]{3}(?:[fF]{3})?"|\sfill="white"|\sfill="none"',
                   "", inner)
    inner = re.sub(r"<g[^>]*>|</g>", "", inner)
    inner = re.sub(r"\s+", " ", inner)
    inner = inner.replace("> <", "><").strip()
    return _round_numbers(inner)


def build() -> str:
    icons: dict[str, dict] = {}
    for path in sorted(SOURCE.glob("*.svg")):
        text = path.read_text(encoding="utf-8")
        view_box, vb_w, vb_h = _viewbox(text)
        body = _body(text)
        if not body or "<path" not in body:
            print(f"skip {path.name}: no path", file=sys.stderr)
            continue
        icons[path.stem] = {"viewBox": view_box, "vbW": round(vb_w, 3),
                            "vbH": round(vb_h, 3), "body": body}
    return json.dumps({"icons": icons}, separators=(",", ":"), sort_keys=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fail if the file is out of date")
    args = parser.parse_args()
    content = build()
    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
        if current != content:
            print(f"{TARGET} is stale: run python scripts/build_icon_paths.py", file=sys.stderr)
            return 1
        print(f"{TARGET.name}: up to date ({len(content) // 1024} KB, "
              f"{len(json.loads(content)['icons'])} icons)")
        return 0
    TARGET.write_text(content, encoding="utf-8")
    icons = json.loads(content)["icons"]
    print(f"wrote {TARGET.relative_to(ROOT)} ({len(content) // 1024} KB, {len(icons)} icons)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
