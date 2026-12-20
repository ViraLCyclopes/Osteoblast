"""Convert Planet Zoo animation bundles into JWE3 ones.

    python anim.py inspect <ovl-extract-folder-or-manis>
    python anim.py run     <folder-or-manis> -o <out> --species vlaardvark
    python anim.py run     <folder> -o <out> --species vlaardvark --clips idle01,walk
    python anim.py run     <folder> -o <out> --species vlaardvark --ms2 models.ms2

`inspect` is read-only: it reports the codec, the clip inventory and what the
conversion would cost in bytes.  `run` converts and then re-reads every file it
wrote, comparing the samples against the decode it started from - a clean parse
is not evidence on its own, because cobra parses a desynchronised bundle
happily.  See `core/anim.py` for why this does not go through `ManisFile.save()`.

Two output codecs:

* default, **dtype 0** (`core/anim.py`) - every key uncompressed.  GAME-VERIFIED,
  and fully resident: no LOD streaming, because the `_L0`/`_L1` bulk tiers only
  exist for database-backed ACL.
* `--ms2`, **ACL** (`core/acl.py`) - what vanilla ships.  Measured 14.9x smaller
  on the Aardvark's restloop01 (604 KB -> 40.6 KB), of which 17.5 KB is bulk that
  can stream rather than reside.  Every offline gate passes; NOT yet game-tested.

The source bundles come out of a PZ animal OVL:

    python ovl_tool_cmd.py extract <Animal_Female.ovl> -o <dir> -g "Planet Zoo"
"""

from __future__ import annotations

import argparse
import glob
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import acl as core_acl  # noqa: E402
from core import anim as core_anim  # noqa: E402
from core import settings as core_settings  # noqa: E402


def find_bundles(target):
    if os.path.isfile(target):
        return [target]
    found = sorted(glob.glob(os.path.join(target, "*.manis")))
    if not found:
        raise SystemExit(f"no .manis files in {target}")
    return found


def cobra_dir():
    problems = core_settings.SETTINGS.problems()
    if problems:
        raise SystemExit("\n".join(problems))
    return core_settings.SETTINGS.cobra_dir


def cmd_inspect(args):
    cobra = args.cobra or cobra_dir()
    ManisFile, _, _, _ = core_anim._cobra_imports(cobra)
    total_src = total_out = 0
    for path in find_bundles(args.target):
        m = ManisFile()
        m.load(path)
        ver = (m.context.version, m.context.mani_version)
        codec = {core_anim.PZ_VERSION: "PZ segmented quantiser",
                 core_anim.JWE3_VERSION: "JWE3 ACL"}.get(ver, "unknown")
        if getattr(m.context, "pz2_manis_layout", False):
            codec = "Planet Zoo 2 (256-byte ManiInfo)"
        src = os.path.getsize(path)
        est = 0
        scale_clips = 0
        for mi in m.mani_infos:
            est += int(mi.frame_count) * (int(mi.pos_bone_count) * 12
                                          + int(mi.ori_bone_count) * 8
                                          + int(mi.float_count) * 4)
            est += 512
            if int(mi.scl_bone_count):
                scale_clips += 1
        total_src += src
        total_out += est
        print(f"{os.path.basename(path)}")
        print(f"   manis {ver[0]}/{ver[1]} ({codec}), {len(m.mani_infos)} clips, "
              f"{src/1024:.0f} KB -> approx {est/1024:.0f} KB dtype-0")
        tb = sorted({int(mi.target_bone_count) for mi in m.mani_infos})
        print(f"   target_bone_count {tb}, clips carrying scale: {scale_clips}")
        if args.verbose:
            for mi in m.mani_infos:
                print(f"      {core_anim.clip_stem(str(mi.name)):<40} "
                      f"{int(mi.frame_count):>5} frames")
    if total_src:
        print(f"\ntotal {total_src/1024/1024:.2f} MB -> approx "
              f"{total_out/1024/1024:.2f} MB ({total_out/total_src:.2f}x)")
    return 0


def cmd_run(args):
    cobra = args.cobra or cobra_dir()
    os.makedirs(args.out, exist_ok=True)
    keep = [s.strip() for s in args.clips.split(",")] if args.clips else None
    compressed = bool(args.ms2)

    failures = 0
    for path in find_bundles(args.target):
        name = os.path.basename(path)
        dst = os.path.join(args.out, name)
        print(f"{name}")
        try:
            if compressed:
                report = core_acl.transcode(
                    cobra, path, dst, args.species, args.ms2, keep=keep,
                    sep=args.sep, drop_floats=args.drop_floats,
                    precision=args.precision, medium=args.medium, low=args.low,
                    reporter=print)
            else:
                report = core_anim.transcode(
                    cobra, path, dst, args.species, keep=keep, sep=args.sep,
                    drop_floats=args.drop_floats, reporter=print)
        except ValueError as error:
            if keep is not None and "are in" in str(error):
                print(f"  skipped: {error}")
                continue
            print(f"  FAILED: {error}")
            failures += 1
            continue
        if compressed:
            problems = core_acl.verify(cobra, dst, report, reporter=print)
        else:
            problems = core_anim.verify(cobra, path, dst, report, reporter=print)
        if problems:
            failures += 1
            for problem in problems:
                print(f"  PROBLEM: {problem}")
        else:
            print("  verified")
    if failures:
        print(f"\n{failures} bundle(s) failed - do NOT inject these")
        return 1
    print("\nall bundles verified")
    return 0


def cmd_exhibit(args):
    from core import banis
    count = banis.transcode(args.cobra or cobra_dir(), args.target, args.rig,
                            args.output, args.species, args.source_model, args.clips)
    print(f"Verified {count} exhibit clips in {args.output}")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cobra", help="cobra-tools checkout (defaults to Osteoblast's setting)")
    ap.add_argument("-q", "--quiet", action="store_true", help="silence cobra's logging")
    sub = ap.add_subparsers(dest="command", required=True)

    i = sub.add_parser("inspect", help="report codec and conversion cost, read-only")
    i.add_argument("target")
    i.add_argument("-v", "--verbose", action="store_true", help="list every clip")
    i.set_defaults(func=cmd_inspect)

    r = sub.add_parser("run", help="convert and verify")
    r.add_argument("target")
    r.add_argument("-o", "--out", required=True)
    r.add_argument("--species", required=True,
                   help="JWE3 clip prefix, e.g. vlaardvark (clips become <species>$<stem>)")
    r.add_argument("--clips", help="comma-separated clip stems to keep; default all")
    r.add_argument("--sep", default=core_anim.DECO_SEP, choices=[core_anim.DECO_SEP, core_anim.SPECIES_SEP],
                   help="name separator: '@' for a prefab-driven deco (default), "
                        "'$' for a motiongraph-routed species")
    r.add_argument("--drop-floats", action="store_true",
                   help="drop scalar channels (IKEnabled/Footplant/BlendHeadLookOut). "
                        "They are constraint influences a scenery deco has no targets "
                        "for; the one shipped animated deco has float_count=0")
    r.add_argument("--ms2",
                   help="write ACL-COMPRESSED clips instead of dtype 0, using this "
                        "model's bind pose as the ACL defaults (measured 14.9x "
                        "smaller on the Aardvark's restloop01, and most of what is "
                        "left is streamable bulk rather than resident). Pass the "
                        "CONVERTED JWE3 .ms2 - the rig it names must be the rig the "
                        "clips were authored on. Without it the dtype-0 path runs, "
                        "which is the game-verified one")
    r.add_argument("--precision", type=float,
                   help="ACL error threshold in cm; looser values avoid the raw bit "
                        "rate vanilla never uses. Only with --ms2")
    r.add_argument("--medium", type=float,
                   help="fraction of keyframes moved to the medium bulk tier (ACL "
                        "default 0.35). The tiers are the game's LOD streams, so a "
                        "clip whose keys are mostly streamed reconstructs badly at "
                        "distance. Only with --ms2")
    r.add_argument("--low", type=float,
                   help="fraction moved to the lowest tier (ACL default 0.5); "
                        "see --medium. Only with --ms2")
    r.set_defaults(func=cmd_run)

    exhibit = sub.add_parser("exhibit", help="convert PZ1 .banis using the original rig")
    exhibit.add_argument("target")
    exhibit.add_argument("--rig", required=True, help="source .ms2 file")
    exhibit.add_argument("--source-model", help="rigged model in a multi-model file")
    exhibit.add_argument("--species", required=True)
    exhibit.add_argument("--clips", nargs="+", help="clip stems to include")
    exhibit.add_argument("-o", "--output", required=True, help="destination .manis file")
    exhibit.set_defaults(func=cmd_exhibit)

    args = ap.parse_args()
    if args.quiet:
        logging.disable(logging.WARNING)
    else:
        logging.disable(logging.INFO)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
