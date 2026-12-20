"""Planet Zoo -> JWE3 ACL: the Planet Zoo half.

The writer lives in cobra-tools, at `source/formats/manis/acl_writer.py`. It
knows how to build a database-backed JWE3 bundle and nothing about where the
samples came from, which is what makes it reusable for the Blender exporter (see
`bonemask.sync_file`, which documents the gap it fills), for a JWE2 port, and for
whatever Planet Zoo 2 turns out to need. Only the parts that are specifically
about reading a PZ bundle are here:

* checking the source really is PZ (260/276) rather than something else;
* picking clips out of it by stem;
* renaming them to `<species><sep><stem>` for JWE3;
* dropping the IK / footplant / look-at scalar channels a scenery deco has no
  targets for.

`core/anim.py` remains the **dtype 0** path: every key uncompressed, ~15x bigger
and fully resident, but game-verified. This one is what vanilla ships - measured
14.9x smaller on the Aardvark's restloop01 (603,667 B -> 40,579 B), of which
17,482 B is database bulk the packer splits into the `.ovs.anim_l0` / `_l1` LOD
streams rather than keeping resident.

RETARGETING IS NOT NEEDED, and that is not an assumption. Osteoblast ports the PZ
rig verbatim, so the JWE3 `.ms2` carries the same bones under the same names in
the same order. Track index N is the same joint on both sides, so the channel
maps and `target_bone_count` carry across untouched - and the `.ms2` can be
handed to the encoder as the bind pose its defaults are measured against.
"""

from __future__ import annotations

import os
import sys

from . import anim as dtype0


def _writer(cobra_dir):
    """Import the cobra-tools ACL writer from the authoritative checkout."""
    if cobra_dir not in sys.path:
        sys.path.insert(0, cobra_dir)
    from generated.formats.manis import ManisFile
    from source.formats.manis import acl_writer
    return ManisFile, acl_writer


def transcode(cobra_dir, src, dst, species, ms2, keep=None, sep=dtype0.DECO_SEP,
              drop_floats=False, precision=None, medium=None, low=None,
              flag=1, database=True, reporter=None):
    """Write a database-backed JWE3 ACL bundle from a Planet Zoo one.

    `ms2` is the JWE3 model whose bind pose becomes the ACL defaults; for a port
    that is the converted model, whose rig is the PZ rig verbatim.

    Returns a per-clip report, which `verify` compares the written file against.
    """
    say = reporter or (lambda message: None)
    ManisFile, writer = _writer(cobra_dir)

    manis = ManisFile()
    manis.load(src)
    got = (manis.context.version, manis.context.mani_version)
    if getattr(manis.context, "pz2_manis_layout", False):
        raise ValueError("PZ2 input needs resident output. Run without --ms2.")
    if got != dtype0.PZ_VERSION:
        raise ValueError(f"{os.path.basename(src)} is manis {got[0]}/{got[1]}, "
                         f"expected Planet Zoo {dtype0.PZ_VERSION[0]}/"
                         f"{dtype0.PZ_VERSION[1]}")

    if keep is not None:
        wanted = {dtype0.clip_stem(str(s)) for s in keep}
        chosen = [mi for mi in manis.mani_infos
                  if dtype0.clip_stem(str(mi.name)) in wanted]
        if not chosen:
            raise ValueError(f"none of {sorted(wanted)} are in {os.path.basename(src)}")
        manis.mani_infos[:] = chosen

    # Decode while the file is still PZ-shaped. samples_from_keys writes NaN for
    # a sub-track with no channel, which is what makes ACL strip it and the
    # runtime substitute the bone's bind pose - see its docstring.
    clips = [writer.samples_from_keys(manis, mi) for mi in manis.mani_infos]
    say(f"  decoded {len(clips)} clips")

    if drop_floats:
        # The PZ clip's scalar channels are IK / footplant / look-at CONSTRAINT
        # INFLUENCES pinned at 1.0, and a scenery deco has no IK or look-at target
        # for the runtime to solve against. The one shipped animated deco
        # (MiniExhibitPack's Longisquama) carries float_count = 0.
        dropped = set()
        for mani_info in manis.mani_infos:
            dropped.update(dtype0.drop_float_channels(mani_info))
        clips = [(samples, None) for samples, _ in clips]
        if dropped:
            say(f"  dropped {len(dropped)} scalar channel(s)")

    for mani_info in manis.mani_infos:
        mani_info.name = dtype0.rename_clip(str(mani_info.name), species, sep)

    return writer.write_bundle(manis, clips, str(ms2), str(dst),
                               precision=precision, medium=medium, low=low,
                               flag=flag, database=database, reporter=say)


def verify(cobra_dir, dst, report, reporter=None, max_rotation_deg=None,
           max_translation=None, database=True):
    """Re-read the written bundle and prove it is what we meant to write.

    Thin pass-through to the writer's own gates, kept so a caller only has to
    know about one module. Returns a list of problems; empty means every gate
    passed.
    """
    _ManisFile, writer = _writer(cobra_dir)
    return writer.verify_bundle(str(dst), report, reporter=reporter,
                                max_rotation_deg=max_rotation_deg,
                                max_translation=max_translation,
                                database=database)
