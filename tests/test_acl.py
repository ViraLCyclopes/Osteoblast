"""The Planet Zoo half of the PZ -> JWE3 ACL path.

The writer's own behaviour - block geometry, the 0x80 container and its three
masks, the stripped-sub-track contract, the gates - is tested in cobra-tools at
`tests/test_manis_acl_writer.py` and `tests/test_manis_bonemask.py`, because that
is where the code lives. What is left here is what Osteoblast actually decides:
that the source really is Planet Zoo, that the right clips come across, and that
the result is worth having over the dtype-0 path.
"""
import os
import subprocess
import sys

import pytest

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = os.path.dirname(os.path.dirname(OSTEOBLAST))
COBRA = os.path.join(KIT, "Cobra Dev", "cobra-tools-master")
VLAARDVARK = os.path.join(KIT, "JWE3 Ports", "VLAardvark")
PZ_BUNDLE = os.path.join(
    VLAARDVARK, "_source",
    "animationnotmotionextractedbehaviour.maniset1b75d874.manis")
MS2 = os.path.join(VLAARDVARK, "_generated", "Scenery", "models.ms2")
JWE3_BUNDLE = os.path.join(
    KIT, "JWE 3 Luas", "Base Game", "Dinosaur Files", "Acro Female",
    "motionextracted.manisetc4dff79e.manis")
CLIP = "restloop01"

from core import acl  # noqa: E402
from core import anim  # noqa: E402

have_assets = all(os.path.isfile(p) for p in (PZ_BUNDLE, MS2)) and os.path.isdir(COBRA)
needs_assets = pytest.mark.skipif(
    not have_assets, reason="PZ source bundle or converted .ms2 not present")


@needs_assets
def test_a_from_scratch_bundle_passes_every_gate(tmp_path):
    out = str(tmp_path / "out.manis")
    report = acl.transcode(COBRA, PZ_BUNDLE, out, "vlaardvark", MS2,
                           keep=[CLIP], sep="@", drop_floats=True)
    assert len(report) == 1
    assert report[0]["name"] == "vlaardvark@%s" % CLIP
    problems = acl.verify(COBRA, out, report)
    assert not problems, "\n".join(problems)


@needs_assets
def test_a_jwe3_bundle_is_refused_rather_than_silently_mangled(tmp_path):
    """The source has to be Planet Zoo. A JWE3 bundle is already ACL."""
    if not os.path.isfile(JWE3_BUNDLE):
        pytest.skip("no JWE3 bundle to hand it")
    with pytest.raises(ValueError, match="Planet Zoo"):
        acl.transcode(COBRA, JWE3_BUNDLE, str(tmp_path / "x.manis"),
                      "vlaardvark", MS2, keep=[CLIP], sep="@")


@needs_assets
def test_asking_for_a_clip_that_is_not_there_says_so(tmp_path):
    with pytest.raises(ValueError, match="none of"):
        acl.transcode(COBRA, PZ_BUNDLE, str(tmp_path / "x.manis"),
                      "vlaardvark", MS2, keep=["no_such_clip"], sep="@")


@needs_assets
def test_dropping_floats_leaves_no_scalar_channels(tmp_path):
    """A scenery deco has no IK or look-at target for the runtime to solve.

    Also guards `extra_count == float_count`: dropping the channels has to take
    the count with it, and the game reads that field where cobra reads another.
    """
    from generated.formats.manis import ManisFile  # noqa: E402

    out = str(tmp_path / "out.manis")
    acl.transcode(COBRA, PZ_BUNDLE, out, "vlaardvark", MS2, keep=[CLIP],
                  sep="@", drop_floats=True)
    sys.path.insert(0, COBRA)
    manis = ManisFile()
    manis.game = "Jurassic World Evolution 3"
    manis.load(out)
    for mani_info in manis.mani_infos:
        assert int(mani_info.float_count) == 0
        assert int(getattr(mani_info, "extra_count", 0)) == 0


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
def test_the_two_channel_table_extents_agree(tmp_path):
    """`core/anim.py` and cobra's writer each compute this; they must not drift.

    Both size the same prologue - it is what the dtype-0 key arrays follow and
    where the ACL container begins - and the subtle part (`bone_to_channel` is one
    byte per bone in min..max, not one per channel) is easy to get wrong twice
    differently.
    """
    sys.path.insert(0, COBRA)
    from generated.formats.manis import ManisFile
    from source.formats.manis import acl_writer

    manis = ManisFile()
    manis.load(PZ_BUNDLE)
    checked = 0
    for mani_info in manis.mani_infos:
        assert (anim.channel_table_extent(mani_info)
                == acl_writer.channel_table_extent(mani_info))
        checked += 1
    assert checked


@needs_assets
@pytest.mark.slow
def test_packing_grows_the_anim_lod_streams(tmp_path):
    """The claim that makes the size win real, rather than just a smaller file.

    Being smaller is worth little if the bytes are still resident - the point of
    the ACL path is that the database bulk ships in the `_L0`/`_L1` LOD streams.
    Nothing in the bundle asks for that: `MANI.py` derives the stream base from
    the bundle's own stream-name field, which a from-scratch file leaves empty,
    and falls back to `Anim`. Whether a MOD OVL grows the pair is a property of
    the packer, and cheaper to measure than to reason about.

    Also round-trips the archive, which is the standing rule for anything headed
    for the game: a successful write is not verification.
    """
    import shutil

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
