"""Convert JWE2 MS2 models (v52) into JWE3 ones (v55 as cobra-tools counts it -
the game's own OVLs hold 54; see core/convert.py for why the two differ).

    python convert.py inspect <file-or-folder>
    python convert.py run     <file-or-folder> -o <output folder>
    python gui.py

`inspect` is read-only and reports what would change.  `run` converts, then
re-reads every file it wrote and fails loudly if anything is wrong - a clean
round trip through cobra-tools is NOT evidence, because its importer accepts
both the JWE2 and JWE3 bone-parent sentinels.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import convert as core_convert  # noqa: E402


def gather(target: str) -> list[str]:
    if os.path.isfile(target):
        return [target]
    found: list[str] = []
    for root, _dirs, files in os.walk(target):
        for name in files:
            if name.lower().endswith(".ms2"):
                found.append(os.path.join(root, name))
    return sorted(found)


def cmd_inspect(args) -> int:
    files = gather(args.target)
    if not files:
        print("no .ms2 found under %s" % args.target)
        return 1
    print("%-52s %-6s %-8s %-10s %s" % ("file", "ver", "models", "stale255", "badBounds"))
    needs = 0
    for path in files:
        try:
            info = core_convert.inspect(path)
        except Exception as error:  # noqa: BLE001
            print("%-52s ERROR %s" % (os.path.basename(path)[:52], error))
            continue
        flag = ""
        if info["version"] == core_convert.SOURCE_VERSION:
            needs += 1
            flag = "  <- convertible"
        print("%-52s %-6s %-8s %-10s %s%s" % (
            os.path.basename(path)[:52], info["version"], info["models"],
            info["stale_parents"], info["bad_bounds"], flag))
    print("\n%d file(s), %d at v%d and convertible"
          % (len(files), needs, core_convert.SOURCE_VERSION))
    return 0


def cmd_run(args) -> int:
    files = gather(args.target)
    if not files:
        print("no .ms2 found under %s" % args.target)
        return 1
    base = args.target if os.path.isdir(args.target) else os.path.dirname(args.target)
    converted = skipped = failed = 0
    for path in files:
        relative = os.path.relpath(path, base) if os.path.isdir(args.target) \
            else os.path.basename(path)
        destination = os.path.join(args.output, relative)
        try:
            info = core_convert.inspect(path)
            if info["version"] != core_convert.SOURCE_VERSION:
                print("  skip  %-46s already v%s" % (relative[:46], info["version"]))
                skipped += 1
                continue
            report = core_convert.convert(path, destination)
            print("  ok    %-46s parents fixed=%-4d bounds zeroed=%-3d"
                  % (relative[:46], report["fixed_parents"], report["zeroed_bounds"]))
            converted += 1
        except Exception as error:  # noqa: BLE001
            print("  FAIL  %-46s %s" % (relative[:46], error))
            failed += 1
    print("\nconverted %d, skipped %d, failed %d" % (converted, skipped, failed))
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="report without converting")
    inspect.add_argument("target")
    run = sub.add_parser("run", help="convert and verify")
    run.add_argument("target")
    run.add_argument("-o", "--output", required=True)
    args = parser.parse_args()
    return {"inspect": cmd_inspect, "run": cmd_run}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
