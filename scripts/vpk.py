"""Minimal VPK v1/v2 reader for the local CS2 install (no external tools needed).

    python scripts/vpk.py list  <pak01_dir.vpk|map.vpk> [needle]
    python scripts/vpk.py read  <vpk> <entry path> [--out FILE]

CS2 ships one `.vpk` per map (`game/csgo/maps/de_dust2.vpk`) plus the shared
`pak01_*.vpk` archives. Both are Valve Pak v2: a directory tree of
`extension / path / name` strings followed by an entry record (crc, preload
bytes, archive index, offset, length), then the file data. Entries with archive
index 0x7FFF live in the directory file itself; others live in
`<stem>_<NNN>.vpk`. Only what we need for assets is implemented: listing and
reading whole files.
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

MAGIC = 0x55AA1234
EMBEDDED = 0x7FFF


@dataclass
class Entry:
    path: str
    crc: int
    preload: bytes
    archive: int
    offset: int
    length: int


class VPK:
    """One VPK directory file; reads entries that live in any of its archives."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        data = self.path.read_bytes()
        if len(data) < 12:
            raise ValueError(f"{self.path.name}: too small for a VPK")
        magic, version, tree_size = struct.unpack_from("<III", data, 0)
        if magic != MAGIC:
            raise ValueError(f"{self.path.name}: bad VPK magic {magic:#x}")
        self.version = version
        header = 12
        data_section = 0
        if version >= 2:
            if len(data) < 28:
                raise ValueError(f"{self.path.name}: truncated VPK v2 header")
            # data section, archive md5 section, other md5 section, signature section
            data_section = struct.unpack_from("<IIII", data, header)[0]
            header += 16
        tree_start = header
        # the file data section starts right after the directory tree; `data_section` is its size
        self.data_start = tree_start + tree_size
        self.entries: dict[str, Entry] = {}
        self._read_tree(memoryview(data)[tree_start:tree_start + tree_size])

    # ------------------------------------------------------------------ parse
    def _read_tree(self, tree: memoryview) -> None:
        pos = 0

        def cstr() -> str:
            nonlocal pos
            end = bytes(tree[pos:]).find(b"\x00")
            if end < 0:
                raise ValueError("unterminated VPK tree string")
            out = bytes(tree[pos:pos + end]).decode("utf-8", "replace")
            pos += end + 1
            return out

        while True:
            extension = cstr()
            if not extension:
                break
            while True:
                directory = cstr()
                if not directory:
                    break
                while True:
                    name = cstr()
                    if not name:
                        break
                    crc, preload_size, archive, offset, length = struct.unpack_from(
                        "<IHHII", tree, pos)
                    pos += 16
                    (terminator,) = struct.unpack_from("<H", tree, pos)
                    pos += 2
                    if terminator != 0xFFFF:
                        raise ValueError("bad VPK entry terminator")
                    preload = bytes(tree[pos:pos + preload_size])
                    pos += preload_size
                    filename = f"{directory}/{name}"
                    if extension != " ":
                        filename = f"{filename}.{extension}"
                    self.entries[filename.lower()] = Entry(
                        filename, crc, preload, archive, offset, length)

    # ------------------------------------------------------------------- read
    def _archive(self, index: int) -> bytes:
        if index == EMBEDDED:
            return self.path.read_bytes()
        stem = self.path.name
        if stem.endswith("_dir.vpk"):
            stem = stem[:-8]
        else:
            stem = stem[:-4]
        part = self.path.with_name(f"{stem}_{index:03d}.vpk")
        return part.read_bytes()

    def read(self, name: str) -> bytes:
        entry = self.entries.get(name.lower().replace("\\", "/"))
        if entry is None:
            raise KeyError(name)
        data = entry.preload
        if entry.archive == EMBEDDED and entry.length:
            blob = self._archive(EMBEDDED)
            start = self.data_start + entry.offset
            data += blob[start:start + entry.length]
        elif entry.length:
            blob = self._archive(entry.archive)
            data += blob[entry.offset:entry.offset + entry.length]
        return data

    def find(self, needle: str) -> list[str]:
        needle = needle.lower()
        return sorted(name for name in self.entries if needle in name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list")
    listing.add_argument("vpk")
    listing.add_argument("needle", nargs="?", default="")
    reading = sub.add_parser("read")
    reading.add_argument("vpk")
    reading.add_argument("entry")
    reading.add_argument("--out")
    args = parser.parse_args(argv)

    vpk = VPK(args.vpk)
    if args.command == "list":
        for name in vpk.find(args.needle):
            print(name)
        return 0
    data = vpk.read(args.entry)
    if args.out:
        Path(args.out).write_bytes(data)
        print(f"{len(data)} bytes -> {args.out}")
    else:
        sys.stdout.buffer.write(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
