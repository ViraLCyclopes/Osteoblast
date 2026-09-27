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


def test_the_pz_shell_blend_mode_is_remapped_to_jwe3s():
    """GAME-OBSERVED 2026-09-27: carrying PZ's 263 meant the shell never drew.

    The fur body rendered, the fins' own 6 was already right, and nothing errored -
    the shell geometry was simply not rasterised. Census: both vanilla JWE3 fur
    species use 7 on the shell, PZ uses 263 (= 256 + 7, a high bit JWE3 does not
    use), and every OTHER material's mode already agrees across the two games.

        Pyroraptor_Fur_Shell        7      Aardvark_Female_Fur_Shell   263
        Therizinosaurus_Fur_Shell   7
    """
    from core.pz import jwe3_blend_mode

    assert jwe3_blend_mode(263) == 7, "PZ's alpha-blended shell mode"
    # everything measured as already agreeing must pass through untouched
    assert jwe3_blend_mode(0) == 0
    assert jwe3_blend_mode(6) == 6
    assert jwe3_blend_mode(7) == 7


def test_an_unknown_blend_mode_is_left_alone():
    """Only measured pairs are remapped; guessing bit semantics is how the BC1
    rule got invented. An unknown value passes through and stays visible in the
    build output rather than being silently rewritten."""
    from core.pz import jwe3_blend_mode

    assert jwe3_blend_mode(1234) == 1234


@needs_source
def test_chunks_are_not_shattered_into_slivers(tmp_path):
    """Our chunker must produce vanilla-like chunk sizes, not thousands of slivers.

    Measured 2026-09-27 on three models that import into Blender without trouble,
    against our output which hangs it:

        vanilla Pyroraptor    2,898 chunks  mean 45.1  median 45  <=4 tris:  4%
        vanilla Ornithomimus  3,459 chunks  mean 43.6  median 32  <=4 tris:  1%
        OURS                  7,786 chunks  mean 11.8  median  4  <=4 tris: 53%

    `_group_faces` keys faces by bone and folds undersized static groups into the
    DYNAMIC group - but only if a dynamic group exists. A mesh whose faces are all
    rigid on some bone therefore keeps every 1-3 face group as its own chunk.
    Cobra's own exporter hands ChunkedMesh a SINGLE bone id per object, which is
    why vanilla partitions into even 32-64 triangle chunks.

    Beyond Blender this is a real cost in game: chunks are draw/cull units.
    """
    import statistics
    from core import pz

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    ms2 = Ms2File()
    ms2.load(out, read_bytes=True, read_editable=True)

    sizes = []
    for wrapper in ms2.model_infos[0].model.meshes:
        for chunk in wrapper.mesh.tri_chunks:
            sizes.append(int(chunk.tris_count))

    slivers = sum(1 for n in sizes if n <= 4) / len(sizes)
    median = statistics.median(sizes)
    assert slivers < 0.10, (
        "%.0f%% of %d chunks are <=4 triangles; both vanilla references are "
        "under 5%%" % (100 * slivers, len(sizes)))
    assert median >= 16, (
        "median chunk is %d triangles; both vanilla references are 32-45" % median)
    # Format limits, not tuning: vanilla's largest chunk is 64 triangles, and a
    # chunk's tri indices are uint8 so >255 vertices wraps silently. A repack pass
    # that re-islanded its leftovers produced a 328-triangle chunk.
    assert max(sizes) <= 64, "largest chunk is %d triangles; vanilla's is 64" % max(sizes)
    for wrapper in ms2.model_infos[0].model.meshes:
        for chunk in wrapper.mesh.vert_chunks:
            assert int(chunk.vertex_count) <= 255, (
                "chunk holds %d vertices; uint8 tri indices allow 255"
                % int(chunk.vertex_count))


@needs_source
def test_every_triangle_keeps_its_three_vertex_positions(tmp_path):
    """The gate that was missing: chunking must not move a triangle's corners.

    Triangle COUNT and the overall bounding box both survive a wrong index remap -
    the vertices are all still there, just wired together differently - so
    `verify()` passed while the mesh rendered as shredded spikes in Blender
    (2026-09-27). Compare the multiset of position-triples instead, per mesh, which
    pins the actual topology.
    """
    import numpy as np
    from core import pz

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")

    def triangle_positions(path):
        ms2 = Ms2File()
        ms2.load(path, read_bytes=True, read_editable=True)
        per_mesh = []
        for wrapper in ms2.model_infos[0].model.meshes:
            mesh = wrapper.mesh
            verts = np.asarray(mesh.vertices)
            tris = np.asarray(mesh.tris)
            if verts.size == 0 or tris.size == 0:
                per_mesh.append(set())
                continue
            rounded = np.round(verts.astype(np.float64), 4)
            bag = set()
            for tri in tris:
                corners = sorted(tuple(rounded[i]) for i in tri)
                bag.add(tuple(corners))
            per_mesh.append(bag)
        return per_mesh

    before = triangle_positions(PZ_MS2)
    after = triangle_positions(out)
    # De-share and shell layering duplicate meshes, so compare as a whole model:
    # every triangle we emit must exist in the source.
    source = set().union(*before) if before else set()
    produced = set().union(*after) if after else set()
    stray = produced - source
    assert not stray, (
        "%d of %d distinct triangles do not exist in the PZ source - the chunker "
        "rewired them" % (len(stray), len(produced)))


@needs_source
def test_degenerate_triangles_are_dropped(tmp_path):
    """PZ ships zero-area triangles; JWE3 does not, and Blender 5.2 chokes on them.

    Measured 2026-09-27: PZ's Aardvark fin carries 1,879 of 22,962 triangles whose
    three indices are not distinct (8.2%), every other PZ mesh carries none, and
    vanilla Pyroraptor/Ornithomimus fins carry none. Carrying them across gave our
    fin 1,305 self-edges and edges shared by up to 8 faces, against vanilla's 0 and
    a manifold 2 - which hung Blender 5.2 for minutes entering Edit Mode, while
    vanilla's LARGER fin entered in 0.11s.
    """
    import numpy as np
    from core import pz

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    ms2 = Ms2File()
    ms2.load(out, read_bytes=True, read_editable=True)

    self_edges = 0
    for wrapper in ms2.model_infos[0].model.meshes:
        tris = np.asarray(wrapper.mesh.tris)
        if tris.size == 0:
            continue
        for tri in tris:
            if len({int(x) for x in tri}) < 3:
                self_edges += 1
    assert self_edges == 0, (
        "%d triangles still name a vertex twice; vanilla JWE3 fins have none"
        % self_edges)
