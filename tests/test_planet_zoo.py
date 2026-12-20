"""Portable checks plus optional integrations using local game extracts."""
from pathlib import Path
from types import SimpleNamespace as Record

import numpy as np
import pytest

from convert import backend_for
from core import anim, banis, convert, pz, settings
from core.skin import check_skin

ROOT = Path(__file__).resolve().parents[1]
PZ1 = ROOT.parents[1] / "JWE3 Ports/MiniExhibitPack/animal_sources/yellow_anaconda"
PZ2 = ROOT / "out/ostrich"


def test_dispatch():
    assert backend_for(50)[1] is pz
    assert backend_for(52)[1] is convert
    assert backend_for(56) == ("Planet Zoo 2", convert)
    assert backend_for(54)[1] is None
    assert backend_for(55)[1] is None


def test_static_lod_cannot_drive_an_animated_skin():
    mesh = Record(bone_indices=np.array([[72, -1]]), bone_weights=np.array([[1., 0.]]))
    lod = Record(first_object_index=0, last_object_index=1, bone_index=4)
    info = Record(name="snake", bone_info=Record(bones=list(range(75))),
                  model=Record(objects=[Record(mesh=mesh)], lods=[lod]))
    with pytest.raises(ValueError, match="LOD 0"):
        check_skin(info)
    lod.bone_index = 73
    check_skin(info)
    lod.bone_index = 72
    with pytest.raises(ValueError):
        check_skin(info)


def test_stripped_acl_channels():
    samples = np.zeros((3, 2, 4))
    samples[:, 1] = np.nan
    assert anim.live_channels(samples).tolist() == [True, False]
    samples[0, 1] = 0.
    with pytest.raises(ValueError, match="Incomplete"):
        anim.live_channels(samples)


def test_local_world_roundtrip():
    local = np.tile(np.eye(4), (2, 3, 1, 1))
    local[1, :, 0, 3] = [1., 2., 3.]
    parents = [-1, 0, 1]
    world = banis.to_world(parents, local)
    assert world[1, 2, 0, 3] == 6.
    np.testing.assert_allclose(banis.to_local(parents, world), local)


@pytest.mark.skipif(not PZ1.exists(), reason="local yellow anaconda extract required")
def test_exhibit(tmp_path):
    cb = settings.detect_cobra()
    src = next(PZ1.glob("*.ms2"))
    dst = tmp_path / src.name
    with pytest.raises(ValueError, match="Select one rig"):
        banis.load_rig(src, None, cb)
    pz.convert(str(src), str(dst), cb, source_model="yellow_anaconda")
    rig = banis.load_rig(dst, None, cb)
    orig = banis.load_rig(src, "yellow_anaconda", cb)
    assert rig.names == orig.names and len(rig.names) == 75
    np.testing.assert_array_equal(rig.local, orig.local)
    assert banis.transcode(cb, next(PZ1.glob("*.banis")), dst,
                           tmp_path / "snake.manis", "snake") == 12


@pytest.mark.skipif(not PZ2.exists(), reason="local ostrich extract required")
def test_ostrich(tmp_path):
    cb = settings.detect_cobra()
    src = next(PZ2.rglob("*.ms2"))
    convert.convert(str(src), str(tmp_path / src.name), cb)
    count = 0
    for path in PZ2.rglob("*.manis"):
        dst = str(tmp_path / path.name)
        report = anim.transcode(cb, str(path), dst, "ostrich")
        assert not anim.verify(cb, str(path), dst, report)
        cls = anim._cobra_imports(cb)[0]
        source, output = cls(), cls()
        source.load(str(path))
        output.load(dst)
        anim.decode_pz2(source, str(path))
        assert not getattr(output.context, "pz2_manis_layout", False)
        for old, new in zip(source.mani_infos, output.mani_infos, strict=True):
            for tag in ("pos", "ori"):
                for suffix in ("_channel_to_bone", "_bones_names"):
                    attr = tag + suffix
                    assert list(getattr(old.keys, attr)) == list(getattr(new.keys, attr))
        count += len(report)
    assert count == 181
