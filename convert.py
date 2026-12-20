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
from core import pz as core_pz  # noqa: E402

# Two source games, two different jobs.  JWE2 and JWE3 share the ChunkedMesh
# container so that conversion rewrites fields in place; Planet Zoo uses
# NewMeshData and has to be re-chunked.  See core/pz.py.
BACKENDS = {
    core_convert.SOURCE_VERSION: ("JWE2", core_convert),
    56: ("Planet Zoo 2", core_convert),
    core_pz.SOURCE_VERSION: ("Planet Zoo", core_pz),
}


def backend_for(version: int):
    """(label, module) for a source version, or (None, None) if unsupported."""
    label, module = BACKENDS.get(int(version), (None, None))
    return label, module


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
    print("%-44s %-5s %-11s %-8s %-9s %s"
          % ("file", "ver", "source", "meshes", "tris", "notes"))
    needs = 0
    for path in files:
        name = os.path.basename(path)[:44]
        try:
            version = core_convert.read_version(path)
        except Exception as error:  # noqa: BLE001
            print("%-44s ERROR %s" % (name, error))
            continue
        label, module = backend_for(version)
        if module is None:
            why = ("already JWE3" if int(version) == core_convert.TARGET_VERSION
                   else "not a convertible source")
            print("%-44s %-5s %-11s %-8s %-9s %s"
                  % (name, version, "-", "-", "-", why))
            continue
        try:
            info = module.inspect(path)
        except Exception as error:  # noqa: BLE001
            print("%-44s %-5s %-11s ERROR %s" % (name, version, label, error))
            continue
        needs += 1
        if module is core_pz:
            notes = "rechunk %s, %d roots" % (info["container"], info["roots"])
        else:
            notes = "stale255=%d badBounds=%d" % (info["stale_parents"],
                                                  info["bad_bounds"])
        print("%-44s %-5s %-11s %-8s %-9s %s"
              % (name, version, label, info.get("meshes", info.get("models")),
                 info.get("tris", "?"), notes))
    print("\n%d file(s), %d convertible (sources: %s)"
          % (len(files), needs,
             ", ".join("%s=v%d" % (l, v) for v, (l, _) in sorted(BACKENDS.items()))))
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
            version = core_convert.read_version(path)
            label, module = backend_for(version)
            if module is None:
                why = ("is already JWE3" if int(version) == core_convert.TARGET_VERSION
                       else "is not a convertible source")
                print("  skip  %-46s v%s %s" % (relative[:46], version, why))
                skipped += 1
                continue
            options = {}
            if args.source_model:
                if module is not core_pz:
                    raise ValueError("--source-model requires a Planet Zoo 1 file")
                options["source_model"] = args.source_model
            report = module.convert(path, destination, **options)
            if module is core_pz:
                print("  ok    %-46s %-11s parents=%-3d chunks=%-6d tris=%d"
                      % (relative[:46], label, report["widened_parents"],
                         report["chunks"], report["tris"]))
            else:
                print("  ok    %-46s %-11s parents=%-3d bounds zeroed=%d"
                      % (relative[:46], label, report["fixed_parents"],
                         report["zeroed_bounds"]))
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
    run.add_argument("--source-model", help="select one PZ1 rig by its exact model name")
    run.add_argument("-o", "--output", required=True)
    args = parser.parse_args()
    return {"inspect": cmd_inspect, "run": cmd_run}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
