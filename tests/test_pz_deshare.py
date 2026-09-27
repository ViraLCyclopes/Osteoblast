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
