"""CLI: python -m iaserver bundle DEMO | recompute BUNDLE... [--all DIR] | r2-lifecycle [--apply]"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from impactagent.constants import PARSE_TIMEOUT_SECONDS


def _demo_stem(path: Path) -> str:
    name = path.name
    for ext in (".bz2", ".gz", ".zst"):
        name = name.removesuffix(ext)
    return name.removesuffix(".dem")


def _cmd_bundle(args: argparse.Namespace) -> int:
    from iaserver.pipeline.bundle import write_bundle
    from iaserver.pipeline.run import run_match

    b = run_match(args.demo, timeout=args.timeout or None, with_replay=not args.no_replay)
    out = Path(args.out or f"data/bundles/{_demo_stem(args.demo)}")
    m = write_bundle(b, out)
    for layer, info in m["layers"].items():
        size = sum(f["bytes"] for f in info["files"].values())
        print(f"{layer:<9} {info['prefix']:<40} {len(info['files']):>3} files {size / 1024:>8.1f} KB")
    print(f"map={b.map_name} rounds={b.rounds_played} dem_sha256={b.sha256[:12]} "
          f"pipeline_version={b.pipeline_version} -> {out}")
    print("timings_s:", m["timings_s"])
    for w in b.warnings:
        print("WARN:", w)
    return 0


def _cmd_recompute(args: argparse.Namespace) -> int:
    from iaserver.pipeline.bundle import recompute

    dirs = list(args.bundles)
    if args.all:
        dirs += sorted(d for d in Path(args.all).iterdir() if (d / "manifest.json").is_file())
    if not dirs:
        print("no bundle given")
        return 1
    for d in dirs:
        m = recompute(d)
        print(f"{Path(d).name}: pipeline_version={m['pipeline_version']} "
              f"(history: {len(m['derived_history'])}) timings_s={m['recompute_timings_s']}")
    return 0


def _cmd_r2_lifecycle(args: argparse.Namespace) -> int:
    from iaserver.core.r2 import R2PermissionError, R2Store

    store = R2Store()
    rules = store.lifecycle_rules(incoming_days=args.incoming_days, failed_days=args.failed_days)
    print(f"bucket {store.bucket} prefix {store.prefix!r}")
    print(json.dumps(rules, ensure_ascii=False, indent=1))
    if not args.apply:
        print("dry run (pass --apply to write the bucket lifecycle configuration)")
        return 0
    try:
        store.apply_lifecycle(rules)
    except R2PermissionError as exc:
        print("NEEDS_OWNER: " + str(exc))
        return 2
    print("applied")
    return 0


def _cmd_worker(args: argparse.Namespace) -> int:
    from iaserver.worker.main import Worker

    worker = Worker()
    if args.once:
        print(worker.run_once() or "no job")
        return 0
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        worker.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(prog="iaserver")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bundle", help="demo -> bundle folder (events / snapshot / derived + manifest)")
    b.add_argument("demo", type=Path)
    b.add_argument("--out", help="default data/bundles/<demo stem>")
    b.add_argument("--timeout", type=float, default=PARSE_TIMEOUT_SECONDS,
                   help=f"parse timeout in s (default {PARSE_TIMEOUT_SECONDS}; 0 = none, parse in-process)")
    b.add_argument("--no-replay", action="store_true",
                   help="skip the 8 Hz replay layer (events / snapshot / derived only)")
    b.set_defaults(func=_cmd_bundle)
    r = sub.add_parser("recompute", help="bundle events/ + snapshot/ -> new derived/ (no demo needed)")
    r.add_argument("bundles", nargs="*", type=Path)
    r.add_argument("--all", metavar="DIR", help="every bundle folder in DIR (e.g. data/bundles)")
    r.set_defaults(func=_cmd_recompute)
    lc = sub.add_parser("r2-lifecycle",
                        help="print the R2 lifecycle rules (incoming 2 days, failed 7 days); --apply writes them")
    lc.add_argument("--apply", action="store_true", help="write the rules to the bucket")
    lc.add_argument("--incoming-days", type=int, help="default from settings (2)")
    lc.add_argument("--failed-days", type=int, help="default from settings (7)")
    lc.set_defaults(func=_cmd_r2_lifecycle)
    w = sub.add_parser("worker", help="pull worker: claim_job -> download -> parse -> bundle -> finish_job")
    w.add_argument("--once", action="store_true", help="process at most one job and exit")
    w.set_defaults(func=_cmd_worker)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
