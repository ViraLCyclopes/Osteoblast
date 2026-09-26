"""Tests for the from-scratch JWE3 ACL writer.

The load-bearing claim is not "it produces a file" - cobra parses a broken
bundle happily - it is that what reaches the game is what we meant:

* a sub-track we do not animate is STRIPPED, so the runtime supplies the bone's
  bind pose, rather than stored as identity and flattening the skeleton;
* every sub-track that IS stored has its mask bit set, or it is inert in game;
* the block geometry puts the container and the blob where the runtime computes
  them to be.

The Aardvark clip animates all 143 bones, so it does not exercise stripping at
all. `test_unanimated_subtracks_are_stripped_and_unmasked` is the one that does.
"""
import os
import sys

import numpy as np
import pytest

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = os.path.dirname(os.path.dirname(OSTEOBLAST))
COBRA = os.path.join(KIT, "Cobra Dev", "cobra-tools-master")
VLAARDVARK = os.path.join(KIT, "JWE3 Ports", "VLAardvark")
PZ_BUNDLE = os.path.join(
    VLAARDVARK, "_source",
    "animationnotmotionextractedbehaviour.maniset1b75d874.manis")
MS2 = os.path.join(VLAARDVARK, "_generated", "Scenery", "models.ms2")
CLIP = "restloop01"

from core import acl  # noqa: E402
from core import anim  # noqa: E402

have_assets = all(os.path.isfile(p) for p in (PZ_BUNDLE, MS2)) and os.path.isdir(COBRA)
needs_assets = pytest.mark.skipif(
    not have_assets, reason="PZ source bundle or converted .ms2 not present")


# -- pure layout, no assets needed ------------------------------------------

class FakeInfo:
    """The handful of ManiInfo fields the block layout depends on."""

    def __init__(self, pos=0, ori=0, scl=0, flo=0, frames=1, spans=None):
        self.pos_bone_count, self.ori_bone_count = pos, ori
        self.scl_bone_count, self.float_count = scl, flo
        self.frame_count = frames
        spans = spans or {}
        for kind, count in (("pos", pos), ("ori", ori), ("scl", scl)):
            low, high = spans.get(kind, (0, count - 1) if count else (255, 0))
            setattr(self, f"{kind}_bone_min", low)
            setattr(self, f"{kind}_bone_max", high)


@pytest.mark.parametrize("info", [
    FakeInfo(),
    FakeInfo(pos=1, ori=1),
    FakeInfo(pos=143, ori=143, flo=10),
    FakeInfo(pos=30, ori=30, spans={"pos": (5, 109), "ori": (5, 109)}),
    FakeInfo(pos=150, ori=146, scl=4, flo=9),
])
def test_the_blob_sits_0x80_or_0x88_after_the_container(info):
    """The only two gaps vanilla ever shows, across 1042 measured clips.

    Container at align8 after the channel tables, blob at align16 after the
    container - so the gap can only be 0x80 (container 16-aligned) or 0x88
    (container 8 past). A third value means the geometry is wrong.
    """
    prefix_start, blob_start = acl.block_geometry(info)
    container_start = prefix_start + (-prefix_start % 8)
    assert container_start % 8 == 0
    assert blob_start % 16 == 0
    assert blob_start - container_start in (0x80, 0x88)


@pytest.mark.parametrize("info", [
    FakeInfo(),
    FakeInfo(pos=1, ori=1, frames=55),
    FakeInfo(pos=143, ori=143, flo=10, frames=209),
    FakeInfo(pos=30, ori=30, frames=65, spans={"pos": (5, 109), "ori": (5, 109)}),
    FakeInfo(pos=150, ori=146, scl=4, flo=9, frames=390),
])
def test_extracting_channel_table_extent_did_not_change_block_sizes(info):
    """`expected_block_size` is game-verified; the refactor must be a no-op.

    Recomputed here from the original inline arithmetic rather than by calling
    the function under test, so this compares two independent expressions.
    """
    pos, ori = info.pos_bone_count, info.ori_bone_count
    scl, flo = info.scl_bone_count, info.float_count
    size = 4 * (pos + ori + scl + flo) + pos + ori + scl
    for kind in ("pos", "ori", "scl"):
        lo = int(getattr(info, f"{kind}_bone_min"))
        hi = int(getattr(info, f"{kind}_bone_max"))
        if lo <= hi:
            size += hi - lo + 1
    size += -size % 4
    assert acl.dtype0.channel_table_extent(info) == size
    size += info.frame_count * (pos * 3 * 4 + ori * 4 * 2 + scl * 2 * 4
                                + scl * 3 * 4 + flo * 4)
    size += -size % 8
    assert anim.expected_block_size(info) == size


@needs_assets
def test_our_container_size_still_matches_cobras(cobra):
    """`block_geometry` keeps its own copy so it needs no cobra import; pin it."""
    assert acl.CONTAINER_SIZE == cobra["bonemask"].CONTAINER_SIZE


@pytest.mark.parametrize("frames,duration,want", [
    (61, 2.0, 30.0),
    (55, 1.8, 30.0),
    (209, 6.933333, 30.0),
    (1, 1.0, 30.0),     # a single frame spans no interval; fall back rather than /0
    (10, 0.0, 30.0),    # duration 0 would divide by zero
])
def test_sample_rate_matches_duration(frames, duration, want):
    info = FakeInfo(frames=frames)
    info.duration = duration
    assert acl.sample_rate(info) == pytest.approx(want, rel=1e-4)


# -- the stripping contract, which needs the ACL encoder --------------------

@pytest.fixture(scope="module")
def cobra():
    if not have_assets:
        pytest.skip("assets not present")
    return acl._imports(COBRA)


@pytest.fixture(scope="module")
def aardvark(cobra):
    """One decoded PZ clip in track space, plus the bind pose it encodes against."""
    manis = cobra["ManisFile"]()
    manis.load(PZ_BUNDLE)
    chosen = [mi for mi in manis.mani_infos
              if anim.clip_stem(str(mi.name)) == CLIP]
    if not chosen:
        pytest.skip(f"{CLIP} not in the source bundle")
    manis.mani_infos[:] = chosen
    mi = manis.mani_infos[0]
    samples, _scalars = acl.track_samples(manis, mi)
    parents, bind_values = cobra["read_ms2_bind"](MS2)
    return samples, parents, bind_values, mi


@needs_assets
def test_track_samples_leaves_no_nan_where_a_channel_exists(aardvark):
    samples, _p, _b, mi = aardvark
    ori_tracks = {int(t) for t in mi.keys.ori_channel_to_bone}
    pos_tracks = {int(t) for t in mi.keys.pos_channel_to_bone}
    for track in range(samples.shape[1]):
        rot_nan = bool(np.isnan(samples[:, track, 0:4]).all())
        tra_nan = bool(np.isnan(samples[:, track, 4:7]).all())
        assert rot_nan == (track not in ori_tracks), f"rotation track {track}"
        assert tra_nan == (track not in pos_tracks), f"translation track {track}"


@needs_assets
def test_scale_is_nan_when_the_clip_has_no_scale_channels(aardvark):
    """NaN, not 1.0.

    A unit scale written explicitly is a STORED sub-track: ACL keeps it, the
    container has to mask it, and the runtime then applies our number instead of
    the bone's bind scale. NaN is what makes it stripped.
    """
    samples, _p, _b, mi = aardvark
    if int(mi.scl_bone_count):
        pytest.skip("this clip animates scale")
    assert np.isnan(samples[:, :, 7:10]).all()


@needs_assets
def test_unanimated_subtracks_are_stripped_and_unmasked(cobra, aardvark, tmp_path):
    """The contract the Aardvark clip itself cannot test.

    Its 143 bones are all animated, so nothing is stripped and the NaN path
    never runs. Blank the rotation of every track but the first ten and check
    that ACL strips exactly those and the container masks exactly the rest - if
    the mask were built from the rig rather than from what the blob stores, this
    is where it shows.
    """
    samples, parents, bind_values, mi = aardvark
    keep = list(range(10))
    edited = samples.copy()
    edited[:, 10:, 0:4] = np.nan

    stream = cobra["AclSamples"](acl.QVVF, edited.shape[1], edited.shape[0],
                                 edited.shape[2], 30.0, edited)
    bind = cobra["bind_bytes"](parents, bind_values)
    bound, _db, _low, _med = cobra["build_database"](
        [stream], [{"wrap_optimized": False}], bind, str(tmp_path),
        parents, bind_values)
    blob = bound[0]

    layout = cobra["parse_transform_layout"](blob)
    stored_rot = [i for i, t in enumerate(
        cobra["sub_track_types"](blob, layout, "rotation")) if t]
    assert stored_rot == keep, (
        f"expected rotation stored for {keep}, got {stored_rot[:16]}"
        f"{'...' if len(stored_rot) > 16 else ''}")

    prefix_start, blob_start = acl.block_geometry(mi)
    _prefix, posed, _layout = acl.container_for(cobra, blob, prefix_start, blob_start)
    assert posed["rotation"] == keep
    container = cobra["bonemask"].build_container(
        layout.num_tracks, rotation=posed["rotation"],
        translation=posed["translation"], scale=posed["scale"])
    got = cobra["bonemask"].read_container(container, 0, layout.num_tracks)
    assert got["rotation"] == keep
    assert got["translation"] == posed["translation"]


# -- end to end --------------------------------------------------------------

@needs_assets
def test_a_from_scratch_bundle_passes_every_gate(tmp_path):
    out = str(tmp_path / "out.manis")
    report = acl.transcode(COBRA, PZ_BUNDLE, out, "vlaardvark", MS2,
                           keep=[CLIP], sep="@", drop_floats=True)
    assert len(report) == 1
    problems = acl.verify(COBRA, out, report)
    assert not problems, "\n".join(problems)


@needs_assets
def test_the_acl_bundle_is_far_smaller_than_the_dtype_0_one(tmp_path):
    """Size is the whole reason this path exists; a regression should be loud."""
    acl_out = str(tmp_path / "acl.manis")
    raw_out = str(tmp_path / "raw.manis")
    acl.transcode(COBRA, PZ_BUNDLE, acl_out, "vlaardvark", MS2,
                  keep=[CLIP], sep="@", drop_floats=True)
    anim.transcode(COBRA, PZ_BUNDLE, raw_out, "vlaardvark",
                   keep=[CLIP], sep="@", drop_floats=True)
    ratio = os.path.getsize(raw_out) / os.path.getsize(acl_out)
    assert ratio > 8, f"only {ratio:.1f}x smaller than dtype 0"


@needs_assets
@pytest.mark.slow
def test_packing_grows_the_anim_lod_streams(tmp_path):
    """The claim that makes the size win real, rather than just a smaller file.

    Being smaller is worth little if the bytes are still resident - the point of
    the ACL path is that the database bulk ships in the `_L0`/`_L1` LOD streams.
    Nothing in the bundle asks for that: `MANI.py` derives the stream base from
    the bundle's own stream-name field, which a from-scratch file leaves empty,
    and falls back to `Anim`. So whether a MOD OVL grows the pair at all is a
    property of the packer, and it is cheaper to measure than to reason about.

    Also round-trips the archive, which is the standing rule for anything headed
    for the game: a successful write is not verification.
    """
    import shutil
    import subprocess

    staging = tmp_path / "pack"
    staging.mkdir()
    bundle = staging / os.path.basename(PZ_BUNDLE)
    acl.transcode(COBRA, PZ_BUNDLE, str(bundle), "vlaardvark", MS2,
                  keep=[CLIP], sep="@", drop_floats=True)
    shutil.copy(MS2, staging / "models.ms2")

    out = tmp_path / "out"
    out.mkdir()
    packed = out / "Test.ovl"
    made = subprocess.run(
        [sys.executable, "ovl_tool_cmd.py", "new",
         "-g", "Jurassic World Evolution 3",
         "-i", str(staging), "-o", str(packed)],
        cwd=COBRA, capture_output=True, text=True)
    assert made.returncode == 0, made.stderr[-2000:]
    assert packed.is_file()

    streams = {p.name.lower().split(".ovs.")[-1]: p.stat().st_size
               for p in out.iterdir() if ".ovs." in p.name.lower()}
    assert "anim_l0" in streams and "anim_l1" in streams, (
        f"no LOD streams beside the OVL - the ACL bulk is resident. Got {streams}")
    assert streams["anim_l0"] > 1024 and streams["anim_l1"] > 1024, streams

    # round trip: pack -> extract -> gates, on the copy that came back out
    back = tmp_path / "back"
    back.mkdir()
    got = subprocess.run(
        [sys.executable, "ovl_tool_cmd.py", "extract", str(packed),
         "-o", str(back), "-g", "Jurassic World Evolution 3"],
        cwd=COBRA, capture_output=True, text=True)
    assert got.returncode == 0, got.stderr[-2000:]
    assert "Validating succeeded" in got.stdout + got.stderr
    assert "Collecting succeeded" in got.stdout + got.stderr

    extracted = back / bundle.name
    assert extracted.is_file(), sorted(p.name for p in back.iterdir())

    # The packer fills in the stream-name field a from-scratch bundle leaves
    # empty; everything after it must survive unchanged.
    before = bundle.read_bytes()
    after = extracted.read_bytes()
    assert before[:8] == after[:8]
    assert before[before.index(0, 8) + 1:] == after[after.index(0, 8) + 1:]
    assert after[8:after.index(0, 8)] == b"Anim_L0"

    report = acl.transcode(COBRA, PZ_BUNDLE, str(tmp_path / "again.manis"),
                           "vlaardvark", MS2, keep=[CLIP], sep="@",
                           drop_floats=True)
    problems = acl.verify(COBRA, str(extracted), report)
    assert not problems, "\n".join(problems)
