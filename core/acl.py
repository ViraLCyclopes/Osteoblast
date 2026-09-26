"""Write a JWE3 ACL bundle from scratch, from decoded samples.

`core/anim.py` emits **dtype 0**: every key stored uncompressed.  That is
game-verified and it is what the Aardvark deco ships, but it costs ~7.2x and it
is FULLY RESIDENT - the `_L0`/`_L1` bulk tiers only exist for database-backed
ACL, so a deco with many clips sits in memory permanently.  This module emits
what vanilla ships instead: ACL-compressed clips bound to a shared ACL database,
with the per-frame detail split out into the low and medium bulk tiers.

Nothing here needs a vanilla donor bundle.  The pieces:

* `acl.encode_tracks` / `manis_database_cmd.build_database` take RAW SAMPLES, so
  the sample source can be a PZ transcode rather than a decoded ACL blob.
  (`manis_database_cmd.py` itself cannot: it reads its samples by decoding ACL
  blobs that are already in the file, which is why this is a separate writer and
  not a flag on that script.)
* `bonemask.build_container` builds the 0x80 struct that precedes each clip's
  blob - see below.
* `ManisFile.save()` assembles everything else.

WHY THIS *DOES* USE `ManisFile.save()`
--------------------------------------
The dtype-0 path hand-assembles the file because cobra's dtype-0 writer pads a
ManiBlock to 8 where the reader wants 16.  That bug does not reach the
compressed branch - a compressed block's tail padding comes from
`CompressedManiDataPC2`, which pads to 16 - and `splice.py`'s standing objection
to `save()` (that it drops the database, the inter-block data and the bulk) is
now two thirds out of date: `CompressedHeaderReader` keeps the database blob
verbatim and `KeysReader` keeps `inter_block_data`.

Re-measured over 46 shipped JWE3 bundles, `save()` reproduces the whole keys
region BYTE-IDENTICALLY unless the last clip carries a limb structure, in which
case the output is a strict prefix - the limb bytes sit past `eoh` and are never
read.  See `tests/test_manis_compressed_write.py` in cobra-tools.

We write `has_list = 1`, which has no limb structure at all (vanilla-attested by
17 shipped Acrocanthosaurus clips), so that limitation cannot bite - and it also
keeps us away from the structure behind the `JWE3.exe+0x1697FBD` spawn crash.
The trailing bulk genuinely is not modelled; this module appends it.

The resulting dtype is **48** (unk 0, use_ushort 0, compression 1, has_list 1),
which `manis.xml` lists among the values PC2/JWE3 actually ship and which
`CompressedHeaderReader` calls out as "the dtype 48/49 bundle, which has
has_list == 1 yet still carries a database".

THE 0x80 CONTAINER, AND WHY `build_record` IS NOT ENOUGH
--------------------------------------------------------
Between a block's channel tables and its ACL blob sits a fixed 0x80 struct
holding THREE bone masks.  `bonemask.build_record` covers only its last 0x48 -
the rotation mask plus the bone count and flag.  A writer that emits just that
produces a container with **no translation mask**, so every bone's translation
is stored in the blob and masked off: a valid file that passes every offline
check and does not move in game, which is the same failure the rotation mask
took eight sessions to find.  `bonemask.build_container` emits all of it.

STRIPPED SUB-TRACKS ARE THE POINT, NOT AN OPTIMISATION
------------------------------------------------------
ACL omits a sub-track whose samples all equal its default, and the runtime
supplies the default back.  Frontier's default is the BIND POSE, so a bone the
clip does not animate is stripped and the animal holds its bind pose there.

`core/anim.py`'s `decode_bundle` fills tracks no channel writes with an IDENTITY
quaternion and unit scale, because dtype 0 has to write a key for every track.
Feeding that to ACL would store 143 bones of identity rotation and pose the
whole skeleton flat.  `track_samples` here writes NaN instead, which is what
`bindpose.clip_defaults` reads as "vanilla stripped this" - so an unanimated
bone is stripped exactly as vanilla strips it, and the mask bits follow from
what ACL actually stored.
"""

from __future__ import annotations

import os
import sys
import tempfile

import numpy as np

from . import anim as dtype0

QVVF = 12                     # ACL track_type for a qvv transform stream
SCALAR = 0                    # ACL track_type for a float1 stream
BULK_ALIGNMENT = 16
# Mirrors `bonemask.CONTAINER_SIZE`, so the block layout can be computed without
# the cobra checkout imported. test_acl.py asserts the two stay equal.
CONTAINER_SIZE = 0x80

# unk 0, use_ushort 0, compression 1, has_list 1 -> the uint 48.
# has_list 1 means NO limb structure, which 17 shipped Acrocanthosaurus clips
# attest is a legal configuration for a database-backed clip.
DTYPE_ACL_BITS = {"unk": 0, "use_ushort": 0, "compression": 1, "has_list": 1}

# qvv sample component groups, as both cobra and ACL order them
SUB_TRACKS = {"rotation": (0, 4), "translation": (4, 7), "scale": (7, 10)}


def _imports(cobra_dir):
    """Import the cobra-tools pieces, from the authoritative checkout."""
    if cobra_dir not in sys.path:
        sys.path.insert(0, cobra_dir)
    import importlib.util

    from generated.formats.manis import ManisFile
    from generated.formats.manis.acl import AclSamples, encode_tracks
    from generated.formats.manis.imports import name_type_map
    from source.formats.manis import bonemask
    from source.formats.manis.acl_patch import parse_transform_layout, sub_track_types
    from source.formats.manis.bindpose import (
        bind_bytes, extend_bind_pose, read_ms2_bind)
    from source.formats.manis.database import locate_bulk, read_bulk_info
    from source.formats.manis.splice import list_clip_blobs, read_blob_header

    # build_database lives in a top-level script, not a package
    spec = importlib.util.spec_from_file_location(
        "manis_database_cmd", os.path.join(cobra_dir, "manis_database_cmd.py"))
    db_cmd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(db_cmd)

    return dict(ManisFile=ManisFile, AclSamples=AclSamples,
                encode_tracks=encode_tracks, name_type_map=name_type_map,
                bonemask=bonemask, parse_transform_layout=parse_transform_layout,
                sub_track_types=sub_track_types, bind_bytes=bind_bytes,
                extend_bind_pose=extend_bind_pose, read_ms2_bind=read_ms2_bind,
                locate_bulk=locate_bulk, read_bulk_info=read_bulk_info,
                list_clip_blobs=list_clip_blobs, read_blob_header=read_blob_header,
                build_database=db_cmd.build_database)


def _pad(data, alignment=BULK_ALIGNMENT):
    return data + b"\x00" * (-len(data) % alignment)


def track_samples(manis, mani_info):
    """One clip's samples in TRACK space, NaN where the clip animates nothing.

    Shape is `(frames, target_bone_count, 10)`: rotation xyzw, translation xyz,
    scale xyz - the component order `jwe3_acl_decode.exe` reports for a QVVF
    stream, and the same order `core/anim.py` uses.

    The NaN fill is load-bearing, not tidiness.  `bindpose.clip_defaults` reads
    an all-NaN sub-track as "vanilla stripped this" and leaves the default on the
    bind pose, so ACL strips it and the runtime substitutes the bone's bind
    transform.  Writing a real value there instead - identity, as the dtype-0
    decoder does - would store 143 bones of identity rotation and flatten the
    skeleton.
    """
    if mani_info.dtype.compression:
        manis.decompress(mani_info)
    k = mani_info.keys
    frames = int(mani_info.frame_count)
    tracks = int(mani_info.target_bone_count)

    samples = np.full((frames, tracks, 10), np.nan, dtype=np.float32)

    ori = np.array(k.ori_bones, dtype=np.float32, copy=True)
    # Unroll BEFORE scattering. `q` and `-q` are the same rotation, so a sign
    # flip between frames is invisible to every offline check, and the runtime
    # interpolates the stored quaternions and sends the bone the 360 degree way
    # round - measured in game on the dtype-0 path as limbs whipping into spikes.
    # ACL quantises what it is given, so the fix belongs here too.
    dtype0.unroll_quaternions(ori)
    pos = np.asarray(k.pos_bones, dtype=np.float32)
    scl = np.asarray(k.scl_bones, dtype=np.float32) if int(mani_info.scl_bone_count) else None

    for channel, track in enumerate(int(x) for x in k.ori_channel_to_bone):
        samples[:, track, 0:4] = ori[:, channel]
    for channel, track in enumerate(int(x) for x in k.pos_channel_to_bone):
        samples[:, track, 4:7] = pos[:, channel]
    if scl is not None:
        for channel, track in enumerate(int(x) for x in k.scl_channel_to_bone):
            samples[:, track, 7:10] = scl[:, channel, :3]

    scalars = None
    if int(mani_info.float_count):
        flo = np.asarray(k.floats, dtype=np.float32)
        scalars = flo.reshape(flo.shape[0], flo.shape[1], 1)
    return samples, scalars


def sample_rate(mani_info):
    """Frames per second for the ACL stream.

    A clip of `n` frames spans `n - 1` intervals, so the rate is
    `(n - 1) / duration`. Vanilla stores 30.0003 rather than a clean 30 - the
    float32 nearest whatever Frontier's exporter computed - so this does not try
    to reproduce a magic constant, it reproduces the RELATIONSHIP, which is what
    keeps the ManiInfo's `duration` and the blob's rate from disagreeing.
    """
    frames = int(mani_info.frame_count)
    duration = float(mani_info.duration)
    if frames < 2 or duration <= 0.0:
        return 30.0
    return (frames - 1) / duration


def container_for(cobra, blob, prefix_start, blob_start, flag=1):
    """The `acl_prefix` bytes for one block: pad8, the 0x80 container, pad16.

    `prefix_start` and `blob_start` are offsets from the ManiBlock's own start.
    cobra models everything between the channel tables and the ACL blob as one
    opaque run (`AclPaddingReader`), so the padding on both sides of the
    container is ours to emit.
    """
    layout = cobra["parse_transform_layout"](blob)
    posed = {}
    for kind in SUB_TRACKS:
        if kind == "scale" and not layout.has_scale:
            posed[kind] = []
            continue
        types = cobra["sub_track_types"](blob, layout, kind)
        posed[kind] = [i for i, t in enumerate(types) if t]

    container = cobra["bonemask"].build_container(
        layout.num_tracks, rotation=posed["rotation"],
        translation=posed["translation"], scale=posed["scale"], flag=flag)

    lead = -prefix_start % 8
    body = prefix_start + lead + len(container)
    if body > blob_start:
        raise AssertionError(
            f"container runs to {body} but the blob starts at {blob_start}")
    return b"\x00" * lead + container + b"\x00" * (blob_start - body), posed, layout


def block_geometry(mani_info, container_size=CONTAINER_SIZE):
    """(prefix_start, blob_start) for one block, relative to the block's start.

    The runtime walks a compressed clip as `align8 -> 0x80 container -> align16
    -> transform blob`, which is why the container-to-blob gap is always 0x80 or
    0x88 and never anything else.

    `container_size` defaults to this module's own copy of the constant rather
    than importing `bonemask`, so the geometry can be reasoned about (and tested)
    without the cobra checkout on `sys.path`.  `test_acl.py` asserts the two
    copies agree whenever cobra is available, which is what stops them drifting.
    """
    prefix_start = dtype0.channel_table_extent(mani_info)
    container_start = prefix_start + (-prefix_start % 8)
    blob_start = container_start + CONTAINER_SIZE
    blob_start += -blob_start % 16
    return prefix_start, blob_start


def transcode(cobra_dir, src, dst, species, ms2, keep=None, sep=dtype0.DECO_SEP,
              drop_floats=False, precision=None, medium=None, low=None,
              flag=1, reporter=None):
    """Write a database-backed JWE3 ACL bundle from a Planet Zoo one.

    `ms2` is the JWE3 model whose bind pose becomes the ACL defaults; for a port
    that is the converted model, whose rig is the PZ rig verbatim.

    Returns a list of per-clip dicts, which `verify` compares the written file
    against.
    """
    say = reporter or (lambda m: None)
    cobra = _imports(cobra_dir)

    manis = cobra["ManisFile"]()
    manis.load(src)
    got = (manis.context.version, manis.context.mani_version)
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

    # 1. decode every clip while the file is still PZ-shaped
    decoded = [track_samples(manis, mi) for mi in manis.mani_infos]
    say(f"  decoded {len(decoded)} clips")

    if drop_floats:
        dropped = set()
        for mi in manis.mani_infos:
            dropped.update(dtype0.drop_float_channels(mi))
        decoded = [(samples, None) for samples, _ in decoded]
        if dropped:
            say(f"  dropped {len(dropped)} scalar channel(s)")

    # 2. rename, and switch the container to JWE3
    for mi in manis.mani_infos:
        mi.name = dtype0.rename_clip(str(mi.name), species, sep)
    manis.context.version, manis.context.mani_version = dtype0.JWE3_VERSION
    manis.version, manis.mani_version = dtype0.JWE3_VERSION
    for mi in manis.mani_infos:
        # The two dtype classes order their bits differently, so the PZ object
        # cannot be written through the PC2 class - build a fresh one.
        dtype = cobra["name_type_map"]["ManisDtypePC2"](manis.context, 0, None)
        for field, value in DTYPE_ACL_BITS.items():
            setattr(dtype, field, value)
        mi.dtype = dtype

    # 3. the bind pose, which supplies ACL's per-track defaults. One bind serves
    #    the bundle, so it has to cover the widest clip.
    parents, bind_values = cobra["read_ms2_bind"](ms2)
    widest = max(int(mi.target_bone_count) for mi in manis.mani_infos)
    if widest > len(parents):
        parents, bind_values = cobra["extend_bind_pose"](parents, bind_values, widest)
        say(f"  padded bind to {widest} tracks")
    elif widest < len(parents):
        # Not an error. Tracks are index-aligned with bones, `build_database`
        # slices the per-clip bind to the clip's own width, and Frontier ships
        # clips authored on a rig other than the one they play on. Worth saying
        # out loud, because it is ALSO what a mismatched .ms2 looks like.
        say(f"  note: {os.path.basename(ms2)} has {len(parents)} bones but the "
            f"widest clip declares {widest} tracks - fine if this is the right "
            f"rig, wrong .ms2 if it is not")
    bind = cobra["bind_bytes"](parents, bind_values)
    say(f"  bind pose: {len(parents)} bones from {os.path.basename(ms2)}")

    # 4. synthesise the stream list build_database wants. It only ever reads
    #    .track_type / .values / .sample_rate, plus headers[i]['wrap_optimized'],
    #    so nothing here has to come from a decoded ACL blob.
    streams, headers, index_of = [], [], []
    for mi, (samples, scalars) in zip(manis.mani_infos, decoded):
        rate = sample_rate(mi)
        index_of.append(len(streams))
        streams.append(cobra["AclSamples"](
            QVVF, samples.shape[1], samples.shape[0], samples.shape[2], rate, samples))
        # wrap_optimized drops the repeated final sample and shifts the reported
        # duration by one frame. Not used: it is a second variable on a path with
        # no in-game result yet, and vanilla ships plenty of wrap=False clips.
        headers.append({"wrap_optimized": False})
        if scalars is not None and int(mi.float_count):
            streams.append(cobra["AclSamples"](
                SCALAR, scalars.shape[1], scalars.shape[0], 1, rate, scalars))
            headers.append({"wrap_optimized": False})

    with tempfile.TemporaryDirectory(prefix="osteoblast_acl_") as work:
        bound, database, low_bulk, medium_bulk = cobra["build_database"](
            streams, headers, bind, work, parents, bind_values,
            precision=precision, medium_proportion=medium, low_proportion=low)
    say(f"  database {len(database)} bytes, bulk low={len(low_bulk)} "
        f"medium={len(medium_bulk)}")

    # 5. per clip: the transform blob is database-bound, the scalar blob is not
    report = []
    geometries = []
    for clip_i, (mi, (samples, scalars)) in enumerate(zip(manis.mani_infos, decoded)):
        transform_i = index_of[clip_i]
        blob = bound[transform_i]
        if not cobra["read_blob_header"](blob).get("has_database"):
            raise AssertionError(f"{mi.name}: build_database did not bind this clip")

        prefix_start, blob_start = block_geometry(mi)
        geometries.append((prefix_start, blob_start))
        prefix, posed, layout = container_for(cobra, blob, prefix_start, blob_start,
                                              flag=flag)

        k = mi.keys
        k.acl_prefix.data = prefix
        _set_blob(cobra, manis, k, "compressed", blob)
        if scalars is not None and int(mi.float_count):
            scalar_blob = cobra["encode_tracks"](
                streams[transform_i + 1].values, SCALAR, sample_rate(mi), wrap=False)
            _set_blob(cobra, manis, k, "compressed_floats", scalar_blob)
        report.append(dict(name=str(mi.name), samples=samples, scalars=scalars,
                           num_tracks=layout.num_tracks, posed=posed,
                           blob_size=len(blob), frames=int(mi.frame_count)))

    # 6. save() writes the preamble, the ManiInfo array, the database blob, the
    #    name buffer and every block; the bulk tiers are ours to append.
    manis.compressed_header.data = _pad(database)
    manis.save(dst)

    # save() rebuilds `bones_lut` and re-derives every clip's bone min/max
    # (`update_key_indices`), and those are exactly what size the channel tables
    # the prefix above was measured against. The values come back out of the same
    # `channel_to_bone` arrays they went in on, so this has never been observed
    # to move - but the prefix is already written by then, so if it ever did, every
    # ACL blob in the file would shift off its 16-byte boundary. Check, do not
    # assume: `KeysReader` swallows its own failures, so the symptom downstream
    # would be a clean parse of a broken file.
    for mi, was in zip(manis.mani_infos, geometries):
        now = block_geometry(mi)
        if now != was:
            raise AssertionError(
                f"{mi.name}: save() changed the channel-table layout from {was} to "
                f"{now}, so the ACL container and blob are at the wrong offsets")

    with open(dst, "ab") as fh:
        fh.write(_pad(low_bulk))
        fh.write(_pad(medium_bulk))

    say(f"  wrote {os.path.basename(dst)} ({os.path.getsize(dst)} bytes)")
    return report


def _set_blob(cobra, manis, keys, field, blob):
    """Put a raw ACL blob into one of a ManiBlock's CompressedManiDataPC2 slots."""
    holder = cobra["name_type_map"]["CompressedManiDataPC2"](manis.context, keys, None)
    holder.size = len(blob)
    holder.acl_data = np.frombuffer(blob[4:], dtype=np.uint8).copy()
    setattr(keys, field, holder)


# ---------------------------------------------------------------------------
# Gates
#
# Written before the first game test, deliberately.  The dtype-0 session burned
# three in-game round trips on defects that were all measurable offline, and a
# clean parse is not one of the measurements: cobra parsed a desynchronised
# bundle happily, and `KeysReader` logs and SWALLOWS its own failures, so
# `ManisFile.load()` comes back clean on a file whose block chain is broken.
# ---------------------------------------------------------------------------

def verify(cobra_dir, dst, report, reporter=None, max_rotation_deg=0.5,
           max_translation=0.01):
    """Re-read the written bundle and prove it is what we meant to write.

    Returns a list of problems; empty means every gate passed.
    """
    say = reporter or (lambda m: None)
    cobra = _imports(cobra_dir)
    from generated.formats.manis.acl import decode_file
    from source.formats.manis.database import check_name_buffer
    from source.formats.manis.selfcontained import count_parsed_maniblocks

    problems = []
    data = open(dst, "rb").read()

    # --- container level -------------------------------------------------
    parsed, total = count_parsed_maniblocks(dst)
    if parsed != total:
        problems.append(f"only {parsed} of {total} ManiBlocks parse")

    out = cobra["ManisFile"]()
    out.game = "Jurassic World Evolution 3"
    out.load(dst)
    if (out.context.version, out.context.mani_version) != dtype0.JWE3_VERSION:
        problems.append(f"wrote manis {out.context.version}/{out.context.mani_version}")
    if len(out.mani_infos) != len(report):
        problems.append(f"{len(out.mani_infos)} clips out, {len(report)} in")

    ok, message = check_name_buffer(dst)
    if not ok:
        problems.append(f"name buffer: {message}")

    # --- database and bulk -------------------------------------------------
    info = cobra["read_bulk_info"](data)
    if info is None:
        problems.append("no ACL database header in the written file")
    elif cobra["locate_bulk"](data) is None:
        problems.append("the bulk tiers do not hash-match the database header - "
                        "ACL's database_context::initialize does NOT validate this, "
                        "it crashes during decompression instead")
    else:
        say(f"  database {info['db_size']} B, bulk low={info['low_size']} "
            f"medium={info['medium_size']}, hashes match")

    # --- per clip ----------------------------------------------------------
    blobs = [(o, s) for o, s in cobra["list_clip_blobs"](data)
             if cobra["read_blob_header"](data, o)["track_type"] == QVVF]
    if len(blobs) != len(report):
        problems.append(f"{len(blobs)} transform blobs for {len(report)} clips")

    for mi, expected, (off, size) in zip(out.mani_infos, report, blobs):
        name = str(mi.name)
        blob = data[off:off + size]
        head = cobra["read_blob_header"](data, off)

        if not head.get("has_database"):
            problems.append(f"{name}: transform clip is not database-backed - the "
                            f"game rejects self-contained clips")
        if head.get("trivial_defaults"):
            problems.append(f"{name}: trivial_defaults is set, so the runtime will "
                            f"not supply the bind pose for stripped sub-tracks")

        # `extra_count` is JWE3-only.  cobra sizes the scalar section from
        # `float_count`, so a wrong one plays perfectly in Blender; the GAME
        # reads `extra_count` and every channel table after it shifts.
        if int(getattr(mi, "extra_count", 0)) != int(mi.float_count):
            problems.append(
                f"{name}: extra_count={int(getattr(mi, 'extra_count', 0))} but "
                f"float_count={int(mi.float_count)} - vanilla is always equal")

        if (int(mi.dtype.compression), int(mi.dtype.has_list)) != (1, 1):
            problems.append(f"{name}: dtype compression/has_list is "
                            f"{int(mi.dtype.compression)}/{int(mi.dtype.has_list)}, "
                            f"expected 1/1")

        # --- the container, which is the failure mode build_record alone has --
        start = cobra["bonemask"].find_container(data, off, expected["num_tracks"])
        if start is None:
            problems.append(f"{name}: no 0x80 container before the blob - the clip "
                            f"has no bone mask and can pose nothing")
            continue
        got = cobra["bonemask"].read_container(data, start, expected["num_tracks"])
        layout = cobra["parse_transform_layout"](blob)
        for kind in SUB_TRACKS:
            if kind == "scale" and not layout.has_scale:
                stored = []
            else:
                stored = [i for i, t in enumerate(
                    cobra["sub_track_types"](blob, layout, kind)) if t]
            if got[kind] != stored:
                unmasked = sorted(set(stored) - set(got[kind]))
                spurious = sorted(set(got[kind]) - set(stored))
                problems.append(
                    f"{name}: {kind} mask disagrees with the blob - {len(unmasked)} "
                    f"stored but unmasked (INERT IN GAME, first {unmasked[:4]}), "
                    f"{len(spurious)} masked but not stored (first {spurious[:4]})")
        if not got["rotation"] and expected["posed"]["rotation"]:
            problems.append(f"{name}: rotation mask is empty but the blob stores "
                            f"{len(expected['posed']['rotation'])} rotations")

    # --- samples, decoded back off disk ------------------------------------
    streams = [st for st in decode_file(dst) if st.track_type == QVVF]
    if len(streams) != len(report):
        problems.append(f"{len(streams)} decoded transform streams for "
                        f"{len(report)} clips")

    worst_deg = worst_pos = 0.0
    flips = 0
    for expected, stream in zip(report, streams):
        want = expected["samples"]
        got = stream.values
        if got.shape != want.shape:
            problems.append(f"{expected['name']}: decoded {got.shape}, "
                            f"wrote {want.shape}")
            continue

        # A sub-track we left NaN must come back stripped, and one we filled must
        # come back present.  Getting this backwards is the crush-and-stretch
        # failure: the game substitutes the bind pose for anything not stored.
        for kind, (lo, hi) in SUB_TRACKS.items():
            meant = np.isnan(want[:, :, lo:hi]).all(axis=0).all(axis=-1)
            came = np.isnan(got[:, :, lo:hi]).all(axis=0).all(axis=-1)
            lost = int((~meant & came).sum())
            gained = int((meant & ~came).sum())
            if lost:
                problems.append(f"{expected['name']}: ACL stripped {lost} {kind} "
                                f"sub-track(s) we meant to store - the game will "
                                f"substitute the bind pose there")
            if gained:
                problems.append(f"{expected['name']}: {gained} {kind} sub-track(s) "
                                f"stored that we meant to strip")

        live = np.isfinite(want) & np.isfinite(got)
        rot = live[:, :, 0:4].all(axis=-1)
        if rot.any():
            a = got[:, :, 0:4][rot].astype(np.float64)
            b = want[:, :, 0:4][rot].astype(np.float64)
            na = np.linalg.norm(a, axis=-1)
            nb = np.linalg.norm(b, axis=-1)
            usable = (na > 1e-6) & (nb > 1e-6)
            if usable.any():
                dot = np.abs(np.sum(a[usable] * b[usable], axis=-1)
                             / (na[usable] * nb[usable]))
                worst_deg = max(worst_deg, float(np.degrees(
                    2.0 * np.arccos(np.clip(dot, -1.0, 1.0))).max()))
        tra = live[:, :, 4:7]
        if tra.any():
            worst_pos = max(worst_pos, float(
                np.abs(got[:, :, 4:7][tra] - want[:, :, 4:7][tra]).max()))

        # Hemisphere flips are checked on the INPUT, not on what comes back.
        #
        # On the dtype-0 path the stored sign is ours to choose, 0 flips is
        # achievable, and a flip makes the runtime send the bone the 360 degree
        # way round - game-verified as limbs whipping into spikes. Carrying that
        # gate across to ACL unchanged is a FALSE POSITIVE, and this one fired:
        # ACL's rotation formats drop W and reconstruct it non-negative, so the
        # decoded stream is canonicalised by the codec rather than by us.
        # Measured on the shipped corpus: 962 such "flips" across 213
        # Acrocanthosaurus clips, against 8 negative-w samples in total - i.e.
        # roughly 4.5 per clip is simply what a vanilla ACL clip looks like, and
        # our own clip's 2 was well inside it.
        #
        # What is still ours is the continuity of the samples HANDED TO the
        # encoder, which is what its error metric sees, so that is what is
        # measured. The rotations that come back are checked by the angular
        # error above, which compares |dot| and so is sign-blind by construction.
        flips += dtype0.count_hemisphere_flips(
            np.nan_to_num(want[:, :, 0:4], nan=0.0))

    if worst_deg > max_rotation_deg:
        problems.append(f"worst rotation error {worst_deg:.4g} deg "
                        f"> {max_rotation_deg}")
    if worst_pos > max_translation:
        problems.append(f"worst translation error {worst_pos:.4g} "
                        f"> {max_translation}")
    if flips:
        problems.append(f"{flips} quaternion hemisphere flips in the samples handed "
                        f"to the encoder - unroll them before encoding")

    say(f"  {len(out.mani_infos)} clips parse, {parsed}/{total} blocks, "
        f"masks agree with the blobs, rot <= {worst_deg:.4g} deg, "
        f"pos <= {worst_pos:.4g}, input hemisphere flips={flips}")
    return problems
