"""The seed script's entrypoint must work as a script (review R146: a NameError was possible).

These run the file with the same interpreter, no database or storage is touched: `--help` exits
before anything else and a missing demo exits 2 before settings / R2 are used.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "seed_dev.py"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                          timeout=120, cwd=ROOT)


def test_help_parses_the_arguments():
    result = _run("--help")
    assert result.returncode == 0, result.stderr
    assert "--demo" in result.stdout
    assert "--steam-id" in result.stdout
    assert "--admin" in result.stdout


def test_a_missing_demo_exits_2(tmp_path):
    result = _run("--demo", str(tmp_path / "missing.dem.bz2"))
    assert result.returncode == 2
    assert "demo not found" in result.stdout
