"""JWE3 draws one material per mesh; PZ shares a mesh between materials.

Measured 2026-09-26: vanilla Pyroraptor_Female has 20 meshes, 4 materials and 20
objects, with ZERO meshes carrying more than one material. The PZ Aardvark has 15
meshes, 5 materials and 17 objects - meshes 1 and 4 each carry both
`Aardvark_Female_Fur` and `Aardvark_Female_Fur_Shell`. The surplus objects ARE
those shared meshes. Blender cannot express the shared form either: its exporter
reads `b_me.materials[0]` and never iterates slots.
"""
import os
import sys

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if OSTEOBLAST not in sys.path:
    sys.path.insert(0, OSTEOBLAST)

from core.pz import deshare_meshes


def plan(objects, meshes, lods=None, materials=None):
    return {
        "materials": materials or [("A", 0), ("B", 263)],
        "objects": list(objects),
        "meshes": list(meshes),
        "lods": lods if lods is not None else [],
        "dropped_materials": 0, "dropped_objects": 0,
        "dropped_lods": 0, "dropped_meshes": 0,
    }


def test_a_shared_mesh_is_duplicated_once_per_object():
    # two objects on mesh slot 0 (original mesh 7), one on slot 1 (original 9)
    out, sources = deshare_meshes(plan(
        objects=[(0, 0), (1, 0), (0, 1)], meshes=[7, 9]))
    assert len(out["meshes"]) == len(out["objects"]) == 3
    assert [m for _mat, m in out["objects"]] == [0, 1, 2]
    assert out["meshes"] == [7, 7, 9]
    assert sources == [0, 0, 1]
    # materials are untouched
    assert [mat for mat, _m in out["objects"]] == [0, 1, 0]


def test_no_sharing_is_a_no_op_on_order():
    original = plan(objects=[(0, 0), (1, 1)], meshes=[3, 5])
    out, sources = deshare_meshes(original)
    assert out["meshes"] == [3, 5]
    assert out["objects"] == [(0, 0), (1, 1)]
    assert sources == [0, 1]


def test_three_way_sharing():
    out, sources = deshare_meshes(plan(
        objects=[(0, 0), (1, 0), (0, 0)], meshes=[4]))
    assert out["meshes"] == [4, 4, 4]
    assert [m for _mat, m in out["objects"]] == [0, 1, 2]
    assert sources == [0, 0, 0]


def test_lods_are_untouched_because_object_count_is_unchanged():
    lods = [{"distance": 0.0, "stream_index": 0, "bone_index": 0,
             "first_object_index": 0, "last_object_index": 3}]
    out, _sources = deshare_meshes(plan(
        objects=[(0, 0), (1, 0), (0, 1)], meshes=[7, 9], lods=lods))
    assert out["lods"] == lods
    assert len(out["objects"]) == 3


def test_the_input_plan_is_not_mutated():
    original = plan(objects=[(0, 0), (1, 0)], meshes=[7])
    before_objects = list(original["objects"])
    before_meshes = list(original["meshes"])
    deshare_meshes(original)
    assert original["objects"] == before_objects
    assert original["meshes"] == before_meshes


import pytest

KIT = os.path.dirname(os.path.dirname(OSTEOBLAST))
COBRA = os.path.join(KIT, "Cobra Dev", "cobra-tools-master")
PZ_MS2 = os.path.join(KIT, "JWE3 Ports", "VLAardvark", "_source",
                      "aardvark_female_.ms2")

VLA_BUILD = os.path.join(KIT, "JWE3 Ports", "VLAardvark",
                         "_generated", "Scenery")

needs_source = pytest.mark.skipif(
    not (os.path.isfile(PZ_MS2) and os.path.isdir(COBRA)),
    reason="PZ source .ms2 or cobra-tools not present")


@needs_source
def test_converting_the_aardvark_leaves_one_mesh_per_object(tmp_path):
    """The real model, end to end: 15 meshes / 17 objects in, 17 / 17 out."""
    from core import pz

    out = str(tmp_path / "models.ms2")
    report = pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    assert report["deshared_meshes"] == 2

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File
    ms2 = Ms2File()
    ms2.load(out)
    for model_info in ms2.model_infos:
        model = model_info.model
        assert len(model.meshes) == len(model.objects), "one mesh per object"
        by_mesh = {}
        for obj in model.objects:
            by_mesh.setdefault(int(obj.mesh_index), []).append(int(obj.material_index))
        assert all(len(v) == 1 for v in by_mesh.values()), \
            f"a mesh is still shared: {by_mesh}"


@needs_source
def test_deshare_does_not_cross_model_infos(tmp_path):
    """Indices are per model_info; a duplicate must not leak between them."""
    from core import pz

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File
    ms2 = Ms2File()
    ms2.load(out)
    for model_info in ms2.model_infos:
        model = model_info.model
        for obj in model.objects:
            assert 0 <= int(obj.mesh_index) < len(model.meshes)
            assert 0 <= int(obj.material_index) < len(model.materials)


@needs_source
def test_lod_object_ranges_survive_deshare(tmp_path):
    from core import pz

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File
    ms2 = Ms2File()
    ms2.load(out)
    for model_info in ms2.model_infos:
        model = model_info.model
        for lod in model.lods:
            first, last = int(lod.first_object_index), int(lod.last_object_index)
            assert 0 <= first <= last <= len(model.objects)


@needs_source
def test_fur_mesh_fields_match_vanilla_not_the_pz_source(tmp_path):
    """JWE3 drives fur from the MATERIAL, not from mesh fields.

    Measured 2026-09-26 with `read_bytes=True, read_editable=True` on both sides:

        vanilla Pyroraptor fur/shell/fin   shell_count 0   fur_length 0.0
        PZ Aardvark      fur/shell/fin     shell_count 1   fur_length 0.0

    So the conversion producing 0 is CORRECT - it matches the target - and
    carrying PZ's `shell_count = 1` across would make us the only JWE3 model with
    a non-zero one. The knobs that actually matter are FGM attributes:
    `pDinosaurFur_OverrideShellCount` (vanilla: -1) and `pFurDepthScale` (1.0).

    An earlier probe WITHOUT those load flags reported `fur_length=None` on the PZ
    source AND on vanilla; that was unloaded buffers, not missing data. The value
    is genuinely 0.0 in both games.
    """
    from core import pz

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")

    after = Ms2File()
    after.load(out, read_bytes=True, read_editable=True)
    for wrapper in after.model_infos[0].model.meshes:
        mesh = getattr(wrapper, "mesh", wrapper)
        assert int(getattr(mesh, "shell_count", 0)) == 0, (
            "shell_count must match vanilla's 0; JWE3 sets shell count in the FGM")
        assert float(getattr(mesh, "fur_length", 0.0)) == 0.0


@needs_source
def test_the_shell_fgm_carries_the_fur_parameters(tmp_path):
    """The FGM is where fur depth and shell count live, so they must be present.

    Vanilla Pyroraptor's shell FGM sets `pDinosaurFur_OverrideShellCount = -1`
    and `pFurDepthScale = 1.0`. Ours inherits them from DinosaurFur's template;
    if a future change strips unmapped attributes the way it strips unmapped
    TEXTURES, the fur would silently lose its depth.
    """
    import xml.etree.ElementTree as ET

    fgm = os.path.join(VLA_BUILD, "aardvark_female_fur_shell.fgm")
    if not os.path.isfile(fgm):
        pytest.skip("run the VLAardvark build first")
    names = {info.get("name") for info in ET.parse(fgm).getroot().iter("attribinfo")}
    assert "pDinosaurFur_OverrideShellCount" in names
    assert "pFurDepthScale" in names
