"""A JWE3 fur shell is THREE replicated meshes, not one.

Measured 2026-09-26 at tri_chunk level on two vanilla fur species, which is the
only level where the fields exist - `shell_index` and `shell_count` are declared
on `TriChunk` (ms2.xml:632-633), NOT on `ChunkedMesh`:

    Pyroraptor_Female       Therizinosaurus_Female
    _Fur          0 / 0     _Fur          0 / 0      (shell_index / shell_count)
    _Feathers     0 / 0     _Feathers     0 / 0
    _Fur_Shell    0 / 3     _Fur_Shell    0 / 3      <- three meshes, same
    _Fur_Shell    1 / 3     _Fur_Shell    1 / 3         chunk count each, one
    _Fur_Shell    2 / 3     _Fur_Shell    2 / 3         per shell layer
    _Fur_Fin      0 / 0     _Fur_Fin      0 / 0

Both species' shell FGMs set `pDinosaurFur_OverrideShellCount = -1`, i.e. "do not
override, use the mesh's count", so the layer count is GEOMETRY: the shader gets
its depth from `shell_index / shell_count`, and one mesh at 0/1 renders a single
layer flat against the skin - fur with no volume.
"""
import os
import sys

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if OSTEOBLAST not in sys.path:
    sys.path.insert(0, OSTEOBLAST)

from core.pz import deshare_meshes, replicate_shells

MATS = [("Aardvark_Female_Skin", 0), ("Aardvark_Female_Fur", 0),
        ("Aardvark_Female_Fur_Shell", 263), ("Aardvark_Female_Fur_Fin", 263)]


def plan(objects, meshes, lods=None, materials=None):
    return {
        "materials": materials if materials is not None else MATS,
        "objects": list(objects),
        "meshes": list(meshes),
        "lods": lods if lods is not None else [],
        "dropped_materials": 0, "dropped_objects": 0,
        "dropped_lods": 0, "dropped_meshes": 0,
    }


def test_a_shell_object_becomes_three_layers():
    out, layers = replicate_shells(plan(
        objects=[(0, 0), (2, 1)], meshes=[10, 11]))
    assert len(out["objects"]) == 4
    assert len(out["meshes"]) == 4
    # the skin passes through, the shell is tripled off the SAME source mesh
    assert out["meshes"] == [10, 11, 11, 11]
    assert [m for _mat, m in out["objects"]] == [0, 1, 2, 3]
    assert [mat for mat, _m in out["objects"]] == [0, 2, 2, 2]
    assert layers == [(0, 0), (0, 3), (1, 3), (2, 3)]


def test_a_non_shell_mesh_carries_vanillas_zero_not_pzs_one():
    _out, layers = replicate_shells(plan(
        objects=[(0, 0), (1, 1), (3, 2)], meshes=[4, 5, 6]))
    assert layers == [(0, 0), (0, 0), (0, 0)], \
        "vanilla ships shell_count 0 on every non-shell mesh"


def test_the_fin_is_not_a_shell():
    out, layers = replicate_shells(plan(objects=[(3, 0)], meshes=[7]))
    assert len(out["objects"]) == 1, "_Fur_Fin is its own material, never layered"
    assert layers == [(0, 0)]


def test_lod_object_ranges_grow_by_the_replication():
    lods = [{"distance": 0.0, "stream_index": 0, "bone_index": 0,
             "first_object_index": 0, "last_object_index": 2},
            {"distance": 10.0, "stream_index": 1, "bone_index": 0,
             "first_object_index": 2, "last_object_index": 4}]
    out, _layers = replicate_shells(plan(
        # per LOD: one skin + one shell -> 1 + 3 = 4 objects
        objects=[(0, 0), (2, 1), (0, 2), (2, 3)], meshes=[0, 1, 2, 3], lods=lods))
    assert len(out["objects"]) == 8
    assert [(l["first_object_index"], l["last_object_index"]) for l in out["lods"]] \
        == [(0, 4), (4, 8)]
    # everything else about the LOD survives
    assert [l["distance"] for l in out["lods"]] == [0.0, 10.0]
    assert [l["stream_index"] for l in out["lods"]] == [0, 1]


def test_a_lod_with_no_shell_is_left_alone():
    lods = [{"distance": 0.0, "stream_index": 0, "bone_index": 0,
             "first_object_index": 0, "last_object_index": 2}]
    out, _layers = replicate_shells(plan(
        objects=[(0, 0), (1, 1)], meshes=[0, 1], lods=lods))
    assert out["objects"] == [(0, 0), (1, 1)]
    assert out["lods"] == lods


def test_the_input_plan_is_not_mutated():
    original = plan(
        objects=[(2, 0)], meshes=[3],
        lods=[{"distance": 0.0, "stream_index": 0, "bone_index": 0,
               "first_object_index": 0, "last_object_index": 1}])
    before = (list(original["objects"]), list(original["meshes"]),
              [dict(l) for l in original["lods"]])
    replicate_shells(original)
    assert original["objects"] == before[0]
    assert original["meshes"] == before[1]
    assert original["lods"] == before[2]


def test_it_composes_after_deshare():
    """De-share first (one mesh per object), then layer the shells.

    This is the real Aardvark shape: one mesh carries Fur AND Fur_Shell, so the
    two passes have to run in this order - de-share gives the shell its own slot,
    and only then can that slot be tripled.
    """
    shared = plan(objects=[(1, 0), (2, 0)], meshes=[9])
    deshared, _sources = deshare_meshes(shared)
    out, layers = replicate_shells(deshared)
    assert out["meshes"] == [9, 9, 9, 9]
    assert layers == [(0, 0), (0, 3), (1, 3), (2, 3)]


import pytest

KIT = os.path.dirname(os.path.dirname(OSTEOBLAST))
COBRA = os.path.join(KIT, "Cobra Dev", "cobra-tools-master")
PZ_MS2 = os.path.join(KIT, "JWE3 Ports", "VLAardvark", "_source",
                      "aardvark_female_.ms2")

needs_source = pytest.mark.skipif(
    not (os.path.isfile(PZ_MS2) and os.path.isdir(COBRA)),
    reason="PZ source .ms2 or cobra-tools not present")


@needs_source
def test_the_converted_aardvark_carries_vanillas_shell_fields(tmp_path):
    """End to end, read where the fields REALLY are: on the tri_chunks.

    An earlier version of this test read `mesh.shell_count` / `mesh.fur_length`
    off the reloaded ChunkedMesh. Neither is a field of that struct - the first
    is declared only on TriChunk, and `ChunkedMesh.read_verts` hardcodes
    `fur_length = 0.0` - so both assertions read a default and could not fail.
    They passed against output that in fact carried 1 on every mesh.
    """
    from core import pz

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File

    out = str(tmp_path / "models.ms2")
    report = pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    # two shell objects (one per LOD), each becoming three layers
    assert report["layered_shells"] == 4

    after = Ms2File()
    after.load(out, read_bytes=True, read_editable=True)
    model = after.model_infos[0].model
    names = [str(m.name) for m in model.materials]

    seen: dict[str, list[tuple[int, int]]] = {}
    for obj in model.objects:
        mesh = model.meshes[int(obj.mesh_index)].mesh
        material = names[int(obj.material_index)]
        values = {(int(c.shell_index), int(c.shell_count))
                  for c in mesh.tri_chunks}
        assert len(values) == 1, \
            "%s: chunks disagree about the shell layer: %s" % (material, values)
        seen.setdefault(material.casefold(), []).append(values.pop())

    for material, values in seen.items():
        if material.endswith("_fur_shell"):
            assert sorted(values) == sorted(
                [(layer, 3) for _lod in range(len(values) // 3)
                 for layer in range(3)]), \
                "%s must be three layers per LOD, got %s" % (material, values)
        else:
            assert set(values) == {(0, 0)}, \
                "%s must carry vanilla's 0/0, got %s" % (material, values)
