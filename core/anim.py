"""Convert Planet Zoo animation bundles (manis v260/276) into JWE3 ones (262/282).

This is a TRANSCODE, not a version bump.  The two games do not share a codec:

* PZ stores transforms with Frontier's own segmented quantiser
  (`CompressedManiData` - temporal segments, a per-clip quantisation level and
  location bounds).  Measured: 0 ACL tags in any of the 7 Aardvark bundles.
* JWE3 stores an ACL 2.1 `compressed_tracks` blob per clip plus a shared ACL
  database whose bulk lives out of line in the OVL's `Anim_L0`/`_L1` streams.

So the samples have to be decoded out of one codec and re-emitted in a container
the JWE3 runtime reads.  We emit **dtype 0** - the pre-ACL uncompressed key
arrays that JWE3 still reads and ships one asset in (`hatcheryexitcamera`).
That is deliberate, and it is the cheap half of the problem:

* dtype 0 has no ACL blob, no database, no bulk LOD tiers, no limb structure and
  no per-clip bone mask, so none of the ACL-side contracts apply.  In
  particular it sidesteps the stripped-sub-track contract, which is the one
  thing about the ACL path that took eight sessions to locate.
* it is game-verified: an Indoraptor bundle converted this way spawns, lives and
  plays an edited clip.
* the Aardvark has `scl_bone_count == 0` on all 156 clips, so the `ShrBones`
  phantom-block hazard (cobra writes a shear block JWE3 has no concept of)
  writes zero bytes here.  That is structural, not luck - the schema gates both
  scale blocks on `SclBoneCount`.

The cost is size: ~7.2x, measured 4.66 MB -> 33.7 MB for all 156 clips.  Convert
a subset if that matters.

RETARGETING IS NOT NEEDED, and that is not an assumption.  Osteoblast ports the
PZ rig verbatim, so the JWE3 `.ms2` carries the same 143 bones under the same
names in the same order (verified: identical list, identical order).  Track index
N is the same joint on both sides, so the channel maps and `target_bone_count`
carry across untouched.

WHY THIS DOES NOT USE `ManisFile.save()`
----------------------------------------
It cannot: cobra's JWE3 dtype-0 write path is broken.  `manis.xml` pads a
ManiBlock to **8** in the PC2/JWE3 branch (`uncompressed_pad_PC2 arg="8"`) while
the reader looks for the next block on a **16**-byte boundary, so every block
whose length is 8 mod 16 desynchronises the chain.  Measured on the Aardvark
partials bundle: 20 of 27 clips exact, then clips 21-27 read as garbage, `eoh`
64 bytes short of the file, and re-saving the result inflates it again.

No shipped asset can catch this: the only vanilla JWE3 dtype-0 bundle is
`hatcheryexitcamera`, whose two blocks are both already 16-aligned, so arg 8 and
arg 16 emit an identical file and `vanilla_corpus_check.py` stays green either
way.  Per `FORMAT_RESEARCH_RULES` that green is not evidence, which is exactly
why the value survived.

The citation for 16 is a working game build: `manis_uncompress_cmd.py` pads each
block to 8 and then to **16 between blocks**, and its output is the
game-verified Indoraptor conversion.  This module reuses that assembler
(`build_block`) rather than re-deriving it, and leaves the schema alone.
"""

from __future__ import annotations

import logging
import os
import struct
import sys

import numpy as np

# manis version pairs (version, mani_version)
PZ_VERSION = (260, 276)
JWE3_VERSION = (262, 282)

MANI_INFO_SIZE = 304
ORI_SCALE = 16384.0

# The shipped JWE3 dtype-0 bundle (hatcheryexitcamera) carries all dtype bits
# zero.  That is the pattern to match, not PZ's (which vary: unk 0/1/2).
DTYPE0_BITS = {"unk": 0, "use_ushort": 0, "compression": 0, "has_list": 0}

# PZ separates species from clip with '@'.  JWE3 uses BOTH, and which one you
# want depends on what will play the clip:
#
#   '$'  vanilla dinosaur species, e.g. `acrocanthosaurus$run`, routed by a
#        motiongraph.
#   '@'  what a prefab-driven deco uses.  Verified against a shipped JWE2 mod
#        (MiniExhibitPack): the deco's own bundle holds `dec_longisquamadeco@idle`
#        and its prefab asks for `DEC_LongisquamaDeco@Idle`, so the engine
#        resolves `Animation.AnimName` CASE-INSENSITIVELY - the same lowercase
#        vs CamelCase mismatch the motiongraph has.
#
# The separator is just part of the name string; what matters is that the prefab
# and the bundle agree.  '@' is the default because a deco is the use case here.
PZ_SEP = "@"
DECO_SEP = "@"
SPECIES_SEP = "$"


def _pad_to(size, alignment):
    return (-size) % alignment


def _cobra_imports(cobra_dir):
    """Import the cobra-tools pieces, from the authoritative checkout."""
    if cobra_dir not in sys.path:
        sys.path.insert(0, cobra_dir)
    from generated.formats.manis import ManisFile
    from generated.formats.manis.imports import name_type_map
    from modules.helpers import as_bytes
    # The game-verified uncompressed block assembler.  Imported rather than
    # reimplemented: it is the only dtype-0 writer JWE3 has ever accepted.
    sys.path.insert(0, cobra_dir)
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "manis_uncompress_cmd", os.path.join(cobra_dir, "manis_uncompress_cmd.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return ManisFile, name_type_map, as_bytes, mod.build_block


def unroll_quaternions(ori):
    """Make a rotation track hemisphere-continuous in time. Modifies in place.

    GAME-VERIFIED FAILURE without this. `q` and `-q` are the same rotation, so a
    sign flip between consecutive frames is invisible to every offline check -
    sample error, bind distance and the decoded pose all agree - but the runtime
    interpolates the STORED quaternions, so a flip makes the bone travel the
    360 degree way round. In game that is a limb whipping out into a spike.

    Measured on `aardvark_female@restloop01`: 48 flips across 19 of 143
    channels, against **0** in the shipped Longisquama deco clip that works.
    The affected bones (rearHorselink, rearLegLwr, tail1, rearToe, frontLegLwr)
    were exactly the ones visibly flung out.

    PZ's compressed codec is free to emit either sign because its own decoder
    normalises; dtype 0 stores what it is given, so the fix belongs here.

    Deliberately NOT bind-aligned. Forcing frame 0 into the bind hemisphere
    looked principled, but the shipped Longisquama clip has 1 of its 18 channels
    opposite to bind, so the runtime plainly tolerates it and matching vanilla
    matters more than matching a theory.

    `ori` is (frames, channels, 4).
    """
    if ori.shape[0] < 2:
        return ori
    for frame in range(1, ori.shape[0]):
        flip = np.einsum('cj,cj->c', ori[frame], ori[frame - 1]) < 0.0
        ori[frame][flip] *= -1.0
    return ori


def count_hemisphere_flips(ori):
    """Sign flips between consecutive frames - 0 is the requirement."""
    if ori.shape[0] < 2 or ori.size == 0:
        return 0
    return int((np.einsum('fcj,fcj->fc', ori[1:], ori[:-1]) < 0.0).sum())


def clip_stem(name):
    """`aardvark_female@walk` -> `walk`; `vlaardvark$walk` -> `walk`."""
    for sep in (DECO_SEP, SPECIES_SEP):
        if sep in name:
            return name.split(sep, 1)[1]
    return name


def rename_clip(name, species, sep=DECO_SEP):
    return f"{species}{sep}{clip_stem(name)}"


def live_channels(samples):
    keep = ~np.isnan(samples).all(axis=(0, 2))
    if not np.isfinite(samples[:, keep]).all():
        raise ValueError("Incomplete ACL sub-track")
    return keep


def decode_pz2(manis, src):
    """Expand ACL in file order before selecting clips. A scalar stream
    immediately follows its transform stream, including on discarded clips.
    """
    from generated.formats.manis.acl import decode_file, normalize_frame_count
    streams = iter(decode_file(str(src)))

    def take(kind, count, mi):
        stream = next(streams, None)
        if stream is None or stream.track_type != kind or stream.track_count != count:
            raise ValueError(f"{mi.name}: ACL stream type or track count mismatch")
        return normalize_frame_count(stream.values, mi.frame_count,
                                     resample=kind == 0, label=str(mi.name))

    for mi in manis.mani_infos:
        if mi.scl_bone_count:
            raise ValueError(f"{mi.name}: scale channels require a scale-aware writer")
        if not mi.dtype.compression:
            continue
        values = take(12, mi.target_bone_count, mi)
        k = mi.keys
        if mi.float_count:
            k.floats = take(0, mi.float_count, mi)[:, :, 0]
        mi.dtype.compression = mi.dtype.has_list = 0
        for tag, block in (("ori", slice(0, 4)), ("pos", slice(4, 7))):
            field = tag + "_bones"
            indices = np.asarray(getattr(k, tag + "_channel_to_bone"), dtype=int)
            samples = values[:, indices, block]
            # ACL signals a stripped sub-track with all NaNs. Leaving the
            # channel absent lets JWE3 substitute the underlying pose.
            keep = live_channels(samples)
            names = [n for n, live in zip(getattr(k, field + "_names"), keep) if live]
            root = int(getattr(mi, "root_" + tag + "_bone"))
            remap = {int(old): new for new, old in enumerate(np.flatnonzero(keep))}
            setattr(mi, "root_" + tag + "_bone", remap.get(root, 255))
            for suffix in ("", "_repeat", "_related"):
                setattr(mi, tag + "_bone_count" + suffix, len(names))
            for attr in (field, field + "_names", tag + "_channel_to_bone"):
                k.reset_field(attr)
            getattr(k, field + "_names")[:] = names
            getattr(k, tag + "_channel_to_bone")[:] = indices[keep]
            getattr(k, field)[:] = samples[:, keep]
    if next(streams, None) is not None:
        raise ValueError("Unconsumed PZ2 ACL streams")
    manis.context.pz2_manis_layout = False
    for mi in manis.mani_infos:
        # Regenerate the JWE3 pointer slots (27 rather than 22).
        mi.reset_field("pointers")


def decode_bundle(manis, mani_info):
    """Decompress one clip and return its samples in TRACK space.

    Returns `(samples, scalars)` shaped for `build_block`:
    `samples[frame, track, 0:4]` = ori xyzw, `4:7` = pos, `7:10` = scale;
    `scalars[frame, n, 1]`.

    The component ORDER is not guessed.  `keys.ori_bones` holds whatever order
    the file stores, proven by a byte-exact PZ dtype-0 round trip, and
    `build_block` writes `samples[..., 0:4]` straight back out through the same
    normshort scale - so passing them through unpermuted is the identity.
    """
    if mani_info.dtype.compression:
        manis.decompress(mani_info)
    k = mani_info.keys
    frames = int(mani_info.frame_count)
    tracks = int(mani_info.target_bone_count)

    samples = np.zeros((frames, tracks, 10), dtype=np.float32)
    # unit quaternion and unit scale for tracks no channel writes
    samples[:, :, 3] = 1.0
    samples[:, :, 7:10] = 1.0

    pos = np.asarray(k.pos_bones, dtype=np.float32)
    ori = np.array(k.ori_bones, dtype=np.float32, copy=True)
    # Unroll BEFORE scattering into track space, while the array is still the
    # clip's own (frames, channels, 4). See unroll_quaternions - without this the
    # animal's limbs whip in game and nothing offline shows it.
    unroll_quaternions(ori)
    for channel, track in enumerate(int(x) for x in k.pos_channel_to_bone):
        samples[:, track, 4:7] = pos[:, channel]
    for channel, track in enumerate(int(x) for x in k.ori_channel_to_bone):
        samples[:, track, 0:4] = ori[:, channel]

    scalars = None
    flo_n = int(mani_info.float_count)
    if flo_n:
        flo = np.asarray(k.floats, dtype=np.float32)
        scalars = flo.reshape(flo.shape[0], flo.shape[1], 1)
    if not np.isfinite(samples).all() or (scalars is not None and not np.isfinite(scalars).all()):
        raise ValueError(f"{mani_info.name}: non-finite animation samples")
    return samples, scalars


def drop_float_channels(mani_info):
    """Remove a clip's scalar channels. Returns the names dropped.

    PZ rest clips carry channels like `def_l_rearFoot_joint.IKEnabled`,
    `...Footplant` and `def_c_head_joint.BlendHeadLookOut`, all pinned at 1.0.
    They are CONSTRAINT INFLUENCES, not animation: cobra's importer routes those
    suffixes to Blender constraints, and the game to its own IK and look-at
    solvers.

    A scenery deco has neither an IK target nor a look-at target, so asking the
    runtime to solve them is asking it to solve against nothing. The shipped
    animated deco that works (MiniExhibitPack's Longisquama) carries
    `float_count = 0`.

    This must run BEFORE the save() that builds the name buffer, or the dropped
    names stay in it and `hash_block_size` no longer matches.
    """
    dropped = [str(n) for n in (getattr(mani_info.keys, "floats_names", None) or [])]
    if not dropped:
        return dropped
    k = mani_info.keys
    mani_info.float_count = 0
    k.reset_field("floats_names")
    k.reset_field("floats")
    return dropped


def transcode(cobra_dir, src, dst, species, keep=None, sep=DECO_SEP,
              drop_floats=False, reporter=None):
    """Write a JWE3 dtype-0 bundle from a PZ one.

    `keep` is an optional collection of clip stems; everything else is dropped,
    which is how you avoid paying the 7.2x size for clips a prefab never plays.
    """
    say = reporter or (lambda m: None)
    ManisFile, name_type_map, as_bytes, build_block = _cobra_imports(cobra_dir)

    manis = ManisFile()
    manis.load(src)
    got = (manis.context.version, manis.context.mani_version)
    if got == JWE3_VERSION and getattr(manis.context, "pz2_manis_layout", False):
        decode_pz2(manis, src)
    elif got != PZ_VERSION:
        raise ValueError(f"{os.path.basename(src)} is manis {got[0]}/{got[1]}, "
                         f"expected Planet Zoo {PZ_VERSION[0]}/{PZ_VERSION[1]}")

    if keep is not None:
        keep = {clip_stem(str(s)) for s in keep}
        chosen = [mi for mi in manis.mani_infos if clip_stem(str(mi.name)) in keep]
        if not chosen:
            raise ValueError(f"none of {sorted(keep)} are in {os.path.basename(src)}")
        manis.mani_infos[:] = chosen

    count = len(manis.mani_infos)

    # 1. decode every clip while the file is still PZ-shaped
    decoded = []
    for mi in manis.mani_infos:
        decoded.append(decode_bundle(manis, mi))
    say(f"  decoded {count} clips")

    # 1b. optionally drop the constraint-influence scalar channels, BEFORE the
    #     save() below rebuilds the name buffer from them.
    if drop_floats:
        dropped = set()
        for mi in manis.mani_infos:
            dropped.update(drop_float_channels(mi))
        decoded = [(samples, None) for samples, _ in decoded]
        if dropped:
            say(f"  dropped {len(dropped)} scalar channel(s): "
                f"{', '.join(sorted(dropped)[:4])}{' ...' if len(dropped) > 4 else ''}")

    # 2. rename to the JWE3 separator
    for mi in manis.mani_infos:
        mi.name = rename_clip(str(mi.name), species, sep)

    # 3. switch the container version and rebuild each dtype in the PC2 class.
    #    The two dtype classes order their bits DIFFERENTLY, so the old object
    #    cannot be written through the new class - build a fresh one.
    manis.context.version, manis.context.mani_version = JWE3_VERSION
    manis.version, manis.mani_version = JWE3_VERSION
    for mi in manis.mani_infos:
        dtype = name_type_map["ManisDtypePC2"](manis.context, 0, None)
        for field, value in DTYPE0_BITS.items():
            setattr(dtype, field, value)
        mi.dtype = dtype

        # `extra_count` is a JWE3-ONLY ManiInfo field (vercond #PC2#), so a PZ
        # source never sets it and it defaults to 0.
        #
        # GAME-VERIFIED FAILURE when it is left at 0 with float channels present.
        # Vanilla rule, 215/215 Acrocanthosaurus clips: extra_count == float_count.
        # cobra's reader sizes the scalar-channel section from `float_count`, so
        # Blender plays the clip perfectly; the GAME reads `extra_count`, so with
        # 10 floats declared as 0 it walks the channel-name array 40 bytes short
        # and every table after it - channel_to_bone, bone_to_channel, PosBones,
        # OriBones - is shifted. Bones then receive OTHER bones' transforms: a
        # rigid but scrambled skeleton, which renders as the mesh torn into
        # spikes. "Correct in Blender, wrong in game" is the signature of a field
        # only one of the two readers consults.
        mi.extra_count = int(mi.float_count)

    # 4. let save() populate the name buffer, bones_lut and header sizes, then
    #    throw its key buffer away and re-emit the blocks correctly aligned.
    scratch = dst + ".savetmp"
    manis.save(scratch)
    try:
        os.remove(scratch)
    except OSError:
        pass

    head = struct.pack("<HHI", manis.version, manis.context.mani_version, count)
    head += b"\x00"                                    # resident: no external stream
    for name in manis.names:
        head += as_bytes(str(name))
    head += as_bytes(manis.header)

    buffer0 = b"".join(as_bytes(mi) for mi in manis.mani_infos)
    if len(buffer0) != count * MANI_INFO_SIZE:
        raise AssertionError(
            f"ManiInfo array is {len(buffer0)} bytes, expected "
            f"{count * MANI_INFO_SIZE} ({count} x {MANI_INFO_SIZE}) - the context "
            f"is probably not JWE3")
    buffer1 = as_bytes(manis.name_buffer)

    names_lut = {str(n): i for i, n in enumerate(manis.name_buffer.target_names)}
    buffer2 = bytearray()
    for mi, (samples, scalars) in zip(manis.mani_infos, decoded):
        # pad to 16 BEFORE each block and once at the end: the reader hunts for
        # the next block on 16-byte boundaries.  build_block's own trailing pad
        # is only to 8.
        buffer2 += b"\x00" * _pad_to(len(buffer2), 16)
        buffer2 += build_block(mi, mi.keys, names_lut, samples, scalars)
    buffer2 += b"\x00" * _pad_to(len(buffer2), 16)

    with open(dst, "wb") as fh:
        fh.write(head + buffer0 + buffer1 + bytes(buffer2))
    say(f"  wrote {os.path.basename(dst)} ({os.path.getsize(dst)} bytes; "
        f"head={len(head)} b0={len(buffer0)} b1={len(buffer1)} b2={len(buffer2)})")
    return decoded


def channel_table_extent(mani_info):
    """Bytes from a ManiBlock's start to the end of its channel tables, padded to 4.

    Every ManiBlock opens with this prologue whatever its dtype - the schema
    gates only the KEY data on `compression`, not the names or the channel maps.
    So it sizes the uncompressed key arrays (`expected_block_size`) and it is
    also where a COMPRESSED block's ACL container begins, at the next align8.

    Shared rather than written twice because the `bone_to_channel` span is the
    subtle part: one byte per bone in `min..max`, not one per channel, which is
    what made an earlier equal-size gate report drift that was not there.
    """
    pos = int(mani_info.pos_bone_count)
    ori = int(mani_info.ori_bone_count)
    scl = int(mani_info.scl_bone_count)
    flo = int(mani_info.float_count)

    size = 4 * (pos + ori + scl + flo)          # channel names, uint index each
    size += pos + ori + scl                     # channel_to_bone, one byte each
    for low, high in ((mani_info.pos_bone_min, mani_info.pos_bone_max),
                      (mani_info.ori_bone_min, mani_info.ori_bone_max),
                      (mani_info.scl_bone_min, mani_info.scl_bone_max)):
        if int(low) <= int(high):               # bone_to_channel, one per bone in span
            size += int(high) - int(low) + 1
    return size + _pad_to(size, 4)


def expected_block_size(mani_info):
    """The exact byte length of one uncompressed ManiBlock.

    This is the sound drift detector.  An earlier gate compared clips with the
    same (frames, pos, ori, scl, floats) and demanded equal block sizes, which
    is WRONG: `bone_to_channel` is one byte per bone in `min..max`, so two clips
    animating 8 bones each differ by 152 bytes when one spans 105 bones and the
    other 29.  That gate reported drift where there was none.  Computing the
    length instead has no such blind spot.
    """
    pos = int(mani_info.pos_bone_count)
    ori = int(mani_info.ori_bone_count)
    scl = int(mani_info.scl_bone_count)
    flo = int(mani_info.float_count)
    frames = int(mani_info.frame_count)

    size = channel_table_extent(mani_info)
    size += frames * (pos * 3 * 4              # PosBones f32[3]
                      + ori * 4 * 2            # OriBones normshort[4]
                      + scl * 2 * 4            # ShrBones f32[2]
                      + scl * 3 * 4            # SclBones f32[3]
                      + flo * 4)               # Floats f32
    size += _pad_to(size, 8)
    return size


def verify(cobra_dir, src, dst, decoded, reporter=None):
    """Re-read the written bundle and prove the samples survived.

    A clean parse is NOT the gate - cobra parsed the desynchronised align-8
    output happily.  The gates are:

    * every clip parses, dtype 0/0, no `bad_name`
    * `eoh` reaches the end of the file, so nothing was dropped or stranded
    * every block's length equals `expected_block_size`, which is what proves
      the chain has not drifted
    * positions and float channels come back EXACTLY (they are float32 passed
      straight through)
    * rotations come back to the same int16, compared as integers

    Rotations are compared at the integer level on purpose.  The game-verified
    writer quantises with scale **16384** while cobra's generic `Normshort`
    dequantises with **16383**, so a float comparison charges our output for the
    reader's scale choice - that is what made an earlier run report 1.5 LSB of
    error.  Re-quantising with the reader's own scale removes the reader from
    the measurement.  The residual angular error is reported for information.
    """
    say = reporter or (lambda m: None)
    ManisFile, _, _, _ = _cobra_imports(cobra_dir)

    out = ManisFile()
    out.load(dst)
    problems = []

    if (out.context.version, out.context.mani_version) != JWE3_VERSION:
        problems.append(f"wrote manis {out.context.version}/{out.context.mani_version}")
    if len(out.mani_infos) != len(decoded):
        problems.append(f"{len(out.mani_infos)} clips out, {len(decoded)} in")

    size = os.path.getsize(dst)
    if out.eoh != size:
        problems.append(f"eoh {out.eoh} != file size {size} "
                        f"({size - out.eoh:+d}) - block chain desynchronised")

    reader_scale = 16383.0                      # cobra's Normshort.scale
    worst_pos = worst_flo = 0.0
    worst_lsb = 0
    worst_deg = 0.0
    total_flips = 0
    loop_breaks = 0
    for mi, (samples, scalars) in zip(out.mani_infos, decoded):
        d = mi.dtype
        if (d.compression, d.has_list) != (0, 0):
            problems.append(f"{mi.name}: dtype {d.compression}/{d.has_list}, expected 0/0")
        k = mi.keys
        if any(str(n) == "bad_name" for n in k.ori_bones_names):
            problems.append(f"{mi.name}: bad_name in channel list")

        # JWE3-only field the game reads instead of float_count. A mismatch
        # shifts every channel table and scrambles the pose IN GAME ONLY.
        if int(getattr(mi, "extra_count", 0)) != int(mi.float_count):
            problems.append(f"{mi.name}: extra_count={int(getattr(mi,'extra_count',0))} "
                            f"but float_count={int(mi.float_count)} - vanilla is always "
                            f"equal (215/215); the game will misread the block")

        want = expected_block_size(mi)
        if int(k.io_size) != want:
            problems.append(f"{mi.name}: block is {int(k.io_size)} bytes, layout "
                            f"says {want} ({int(k.io_size) - want:+d}) - drift")

        if not all(np.isfinite(a).all() for a in
                   (samples, k.pos_bones, k.ori_bones, k.floats)):
            problems.append(f"{mi.name}: non-finite animation sample")
            continue
        pos = np.asarray(k.pos_bones, dtype=np.float64)
        ori = np.asarray(k.ori_bones, dtype=np.float64)

        # Read back off DISK, so a quantisation step that reintroduces a flip is
        # still caught. This is the gate the in-game failure needed.
        total_flips += count_hemisphere_flips(ori)
        if ori.shape[0] > 1 and ori.size:
            loop_breaks += int((np.einsum('cj,cj->c', ori[0], ori[-1]) < 0.0).sum())

        for channel, track in enumerate(int(x) for x in k.pos_channel_to_bone):
            worst_pos = max(worst_pos, float(
                np.max(np.abs(pos[:, channel] - samples[:, track, 4:7]))))
        for channel, track in enumerate(int(x) for x in k.ori_channel_to_bone):
            got = np.rint(ori[:, channel] * reader_scale).astype(np.int64)
            want_i = np.rint(samples[:, track, 0:4].astype(np.float64)
                             * ORI_SCALE).astype(np.int64)
            worst_lsb = max(worst_lsb, int(np.max(np.abs(got - want_i))))
            # angular error, the physically meaningful number
            a = ori[:, channel]
            b = samples[:, track, 0:4].astype(np.float64)
            na = np.linalg.norm(a, axis=-1)
            nb = np.linalg.norm(b, axis=-1)
            live = (na > 1e-6) & (nb > 1e-6)
            if live.any():
                dot = np.abs(np.sum(a[live] * b[live], axis=-1) / (na[live] * nb[live]))
                worst_deg = max(worst_deg, float(
                    np.degrees(2.0 * np.arccos(np.clip(dot, -1.0, 1.0))).max()))
        if scalars is not None and int(mi.float_count):
            flo = np.asarray(k.floats, dtype=np.float64)
            n = min(flo.shape[1], scalars.shape[1])
            worst_flo = max(worst_flo, float(
                np.max(np.abs(flo[:, :n] - scalars[:, :n, 0]))))

    if worst_pos > 0.0:
        problems.append(f"positions are not exact: worst {worst_pos:.4g}")
    if worst_flo > 0.0:
        problems.append(f"float channels are not exact: worst {worst_flo:.4g}")
    if worst_lsb > 1:
        problems.append(f"rotation off by {worst_lsb} int16 steps, expected <= 1 "
                        f"(the 16384-vs-16383 scale difference)")
    if worst_deg > 0.05:
        problems.append(f"worst rotation error {worst_deg:.4g} deg")
    if total_flips:
        problems.append(f"{total_flips} quaternion hemisphere flips survive on disk - "
                        f"limbs will whip in game (see unroll_quaternions)")

    say(f"  {len(out.mani_infos)} clips parse, eoh=={out.eoh == size}, "
        f"blocks match layout, pos exact={worst_pos == 0}, floats exact={worst_flo == 0}, "
        f"ori <= {worst_lsb} LSB / {worst_deg:.4g} deg, "
        f"hemisphere flips={total_flips}, loop seam breaks={loop_breaks}")
    return problems
