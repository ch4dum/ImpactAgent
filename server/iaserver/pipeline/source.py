"""Where a demo came from: `upload` / Valve matchmaking (`mm`) / `faceit`.

Only the demo header can answer it, and only by its server name (the four calibration demos show
the two shapes clearly):

- `Valve Counter-Strike 2 … Server (srcds…)` -> Valve matchmaking
- `FACEIT.com register to play here`         -> FACEIT
- anything else                               -> a demo someone uploaded (no platform marker)

The value is stored in `matches.source` (migration 0006) so the Matches list can draw the icon
without opening the bundle. It is a label, not a claim: an unrecognised server is just `upload`.
"""

from __future__ import annotations

SOURCES = ("upload", "mm", "faceit")


def detect_source(header: dict | None) -> str:
    """-> one of SOURCES from the demo header (`snapshot/header.json` -> header)."""
    text = " ".join(str(value) for value in (header or {}).values()).lower()
    if "faceit" in text:
        return "faceit"
    if "valve" in text and "server" in text:
        return "mm"
    return "upload"
