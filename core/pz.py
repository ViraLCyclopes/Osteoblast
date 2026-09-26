"""Convert a Planet Zoo MS2 (v50) into a JWE3 one (v55 as cobra-tools counts it).

This is a different job from the JWE2 path in `convert.py`, and not a harder
version of it.  JWE2 (52) and JWE3 (55) both store geometry in a `ChunkedMesh`,
so that conversion rewrites version-dependent fields in place.  **Planet Zoo
uses a different container** - `NewMeshData`, unchunked - so the geometry has to
be re-chunked from scratch.  Flipping the game and saving fails outright:

    BufferError: Failed writing 'MeshDataWrap.mesh'

The chunking algorithm is NOT reimplemented here.  `plugin/modules_export/
mesh_chunks.py` imports only `logging`, so it runs perfectly well outside
Blender; what this module supplies is the marshalling the Blender exporter
normally does out of bmesh.  That matters for fidelity as well as dependencies:
a Blender round trip pushes geometry through bmesh, which reorders vertices and
recomputes normals and tangents, while this preserves the source arrays.

Both containers derive from `MeshData`, so the per-vertex arrays share names and
`MeshData.set_verts` takes 13-tuples in a fixed order - which is what makes the
marshalling small.

Vertex COUNT GROWS (~20% on the Aardvark) and that is correct: chunking splits
vertices at chunk boundaries, exactly as the Blender exporter does.  Triangle
counts and the bounding box must not move, and `verify` enforces both.
"""

from __future__ import annotations

import logging
import os
import sys

SOURCE_VERSION = 50
TARGET_VERSION = 55
TARGET_GAME = "Jurassic World Evolution 3"

# The root sentinel widens with the bone-parent field, exactly as for JWE2.
PZ_NO_PARENT = 0xFF
JWE3_NO_PARENT = 0xFFFF


class ConversionError(RuntimeError):
    pass


def _cobra(cobra_dir: str | None):
    """Import what we need out of cobra-tools, including the chunker."""
    if cobra_dir is None:
        from core.settings import COBRA_HELP, SETTINGS
        cobra_dir = SETTINGS.cobra_dir
        if not cobra_dir:
            raise ConversionError(COBRA_HELP)
    if cobra_dir not in sys.path:
        sys.path.insert(0, cobra_dir)
    from generated.formats.ms2 import Ms2File
    from generated.formats.ms2.enums.MeshFormat import MeshFormat
    from plugin.modules_export.mesh_chunks import (
        ChunkedMesh, DISCARD_STATIC_TRIS, DYNAMIC_ID, NO_BONES_ID)
    logging.getLogger().setLevel(logging.ERROR)
    logging.success = logging.info      # cobra calls this; stdlib has no such level
    return {
        "Ms2File": Ms2File, "MeshFormat": MeshFormat, "ChunkedMesh": ChunkedMesh,
        "DISCARD_STATIC_TRIS": DISCARD_STATIC_TRIS,
        "DYNAMIC_ID": DYNAMIC_ID, "NO_BONES_ID": NO_BONES_ID,
    }


def _wrappers(model):
    """Every mesh wrapper with the ModelInfo that owns it."""
    pairs = []
    for model_info in model.model_infos:
        for wrapper in model_info.model.meshes:
            pairs.append((wrapper, model_info))
    return pairs


def _capture(mesh, model_info):
    """Lift everything set_verts will need, while the PZ mesh is still readable."""
    import numpy as np
    bone_indices = np.asarray(mesh.bone_indices)
    bone_weights = np.asarray(mesh.bone_weights)
    weights = []
    for v in range(int(mesh.vertex_count)):
        pairs = [(int(b), float(w))
                 for b, w in zip(bone_indices[v], bone_weights[v]) if w > 0.0]
        # A vertex with no positive weight still has to name a bone.
        weights.append(pairs or [(int(bone_indices[v][0]), 1.0)])
    return {
        "count": int(mesh.vertex_count),
        "faces": np.asarray(mesh.tri_indices).reshape(-1, 3),
        "vertices": np.asarray(mesh.vertices),
        "normals": np.asarray(mesh.normals),
        "normals_custom": np.asarray(mesh.normals_custom),
        "negate_bitangents": np.asarray(mesh.negate_bitangents),
        "tangents": np.asarray(mesh.tangents),
        "uvs": np.asarray(mesh.uvs),
        "colors": np.asarray(mesh.colors),
        "wind": np.asarray(mesh.wind),
        "whatever": np.asarray(mesh.whatever),
        "lod_keys": np.asarray(mesh.lod_keys),
        "center_keys": np.asarray(mesh.center_keys),
        "weights": weights,
        "vertex_bone": bone_indices[:, 0],
        "shell_count": int(mesh.shell_count),
        "rigged": bool(len(mesh.bone_indices)),
        # PZ keeps these on the ModelInfo; JWE3 wants them on the mesh, which is
        # also where the Blender exporter copies them to.
        "pack_base": getattr(model_info, "pack_base",
                             getattr(mesh, "pack_base", 1.0)),
        "precision": getattr(model_info, "precision",
                             getattr(mesh, "precision", 1.0)),
    }


def _group_faces(data, api):
    """`pre_chunk`, driven off the mesh's own bone indices instead of bmesh.

    A face whose vertices all share one bone becomes a static chunk for that
    bone; a face spanning several becomes dynamic.  Small static chunks are
    folded into the dynamic one, which is what the exporter does.
    """
    groups: dict[int, list] = {}
    for face in data["faces"]:
        if not data["rigged"]:
            key = api["NO_BONES_ID"]
        else:
            bones = {int(data["vertex_bone"][i]) for i in face}
            key = bones.pop() if len(bones) == 1 else api["DYNAMIC_ID"]
        groups.setdefault(key, []).append(tuple(int(i) for i in face))
    dynamic = api["DYNAMIC_ID"]
    if dynamic in groups:
        for key, tris in tuple(groups.items()):
            if key != dynamic and len(tris) < api["DISCARD_STATIC_TRIS"]:
                groups[dynamic].extend(groups.pop(key))
    return groups


def _rechunk(data, api):
    """(tris_chunks, verts) in the layout `mesh.tris` and `set_verts` expect."""
    out_tris: list = []
    out_verts: list = []
    is_shell = data["shell_count"] > 1
    dynamic = api["DYNAMIC_ID"]
    for bone_id, faces in _group_faces(data, api).items():
        # partition() indexes in_tris into in_verts, so remap to group-local.
        used = sorted({i for face in faces for i in face})
        local = {global_i: i for i, global_i in enumerate(used)}
        in_verts = [(
            data["vertices"][g],
            bone_id == dynamic,              # use_blended_weights
            data["normals"][g],
            data["normals_custom"][g],
            data["negate_bitangents"][g],
            data["tangents"][g],
            data["uvs"][g],
            data["colors"][g],
            data["weights"][g],
            data["wind"][g],
            data["whatever"][g],
            data["lod_keys"][g],
            data["center_keys"][g],
        ) for g in used]
        in_tris = [tuple(local[i] for i in face) for face in faces]
        api["ChunkedMesh"](in_tris, in_verts, out_tris, out_verts,
                           bone_id, is_shell).partition()
    return out_tris, out_verts


def inspect(path: str, cobra_dir: str | None = None) -> dict:
    """Version, counts and the rig, without converting."""
    api = _cobra(cobra_dir)
    import numpy as np
    model = api["Ms2File"]()
    model.load(path, read_bytes=True, read_editable=True)
    meshes = [w.mesh for w, _ in _wrappers(model)]
    bone_infos, seen = [], set()
    stale = 0
    for info in model.models_reader.bone_infos:
        if info is None or id(info) in seen:
            continue
        seen.add(id(info))
        bone_infos.append(info)
        stale += sum(1 for v in info.parents if int(v) == PZ_NO_PARENT)
    return {
        "version": model.context.version,
        "game": model.game,
        "models": len(model.model_infos),
        "meshes": len(meshes),
        "container": type(meshes[0]).__name__ if meshes else "none",
        "vertices": sum(int(m.vertex_count) for m in meshes),
        "tris": sum(len(np.asarray(m.tri_indices)) // 3 for m in meshes),
        "bones": sum(int(i.bone_count) for i in bone_infos),
        "roots": stale,
    }


def convert(source: str, destination: str, cobra_dir: str | None = None) -> dict:
    """Transcode one PZ model.  Returns a report; raises on failure."""
    api = _cobra(cobra_dir)
    import numpy as np

    model = api["Ms2File"]()
    model.load(source, read_bytes=True, read_editable=True)
    if model.context.version != SOURCE_VERSION:
        raise ConversionError(
            "expected a Planet Zoo MS2 v%d, got v%s: %s"
            % (SOURCE_VERSION, model.context.version, source))

    pairs = _wrappers(model)
    captured = [_capture(w.mesh, mi) for w, mi in pairs]
    expected_tris = [len(d["faces"]) for d in captured]
    source_bounds = _bounds([d["vertices"] for d in captured])

    # Bone parents BEFORE the mesh work, so a failure there leaves nothing half done.
    bone_infos, seen = [], set()
    for info in model.models_reader.bone_infos:
        if info is None or id(info) in seen:
            continue
        seen.add(id(info))
        bone_infos.append(info)
    originals = {id(i): [int(v) for v in i.parents] for i in bone_infos}

    model.game = TARGET_GAME

    widened = 0
    for info in bone_infos:
        original = originals[id(info)]
        parents = [JWE3_NO_PARENT if v == PZ_NO_PARENT else v for v in original]
        widened += sum(1 for a, b in zip(original, parents) if a != b)
        info.reset_field("parents")
        info.parents[:] = parents
        # JWE3-only bone-info fields; absent at v50, so create them empty.
        for field in ("enumeration", "jwe_3_nibbles"):
            try:
                info.reset_field(field)
            except Exception:  # noqa: BLE001 - field may not exist on this rig
                pass
        try:
            for index in range(int(info.enum_count)):
                info.enumeration[index] = index
        except Exception:  # noqa: BLE001
            pass

    chunks = 0
    for (wrapper, _), data in zip(pairs, captured):
        tris_chunks, verts = _rechunk(data, api)
        chunks += len(tris_chunks)
        # reset_field re-instantiates the wrapper's mesh under the NEW context,
        # which is what turns NewMeshData into ChunkedMesh.
        wrapper.reset_field("mesh")
        mesh = wrapper.mesh
        # The tris setter reads all of these; the exporter sets them the same way.
        mesh.shell_count = data["shell_count"]
        mesh.shell_index = 0
        mesh.mesh_format = api["MeshFormat"].SEPARATE
        mesh.material_effects = False
        mesh.pack_base = data["pack_base"]
        mesh.precision = data["precision"]
        mesh.tris = tris_chunks
        mesh.set_verts(verts)
        # The chunked setter fills each tri_chunk.tri_indices but never the
        # mesh-level flat array, which write_data reads for tri_index_count.
        mesh.tri_indices = np.concatenate(
            [np.asarray(c.tri_indices) for c in mesh.tri_chunks])

    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    model.save(destination)

    report = verify(destination, expected_tris, source_bounds, cobra_dir)
    report.update({"widened_parents": widened, "chunks": chunks,
                   "source_vertices": sum(d["count"] for d in captured)})
    return report


def _bounds(arrays):
    import numpy as np
    stacked = np.concatenate([a for a in arrays if len(a)])
    return stacked.min(axis=0), stacked.max(axis=0)


def verify(destination: str, expected_tris: list[int], source_bounds,
           cobra_dir: str | None = None, tolerance: float = 0.01) -> dict:
    """Re-read what was written and prove the geometry survived.

    Vertex counts legitimately grow, so they cannot be asserted.  What must hold
    is the triangle count PER MESH and the overall bounding box - together those
    catch a lost chunk, a mangled index remap and a mis-scaled vertex array.
    """
    api = _cobra(cobra_dir)
    import numpy as np
    check = api["Ms2File"]()
    check.load(destination, read_bytes=True, read_editable=True)

    if check.context.version != TARGET_VERSION:
        raise ConversionError(
            "did not write v%d: %s" % (TARGET_VERSION, destination))

    meshes = [w.mesh for w, _ in _wrappers(check)]
    containers = {type(m).__name__ for m in meshes}
    if containers != {"ChunkedMesh"}:
        raise ConversionError(
            "meshes are %s, not ChunkedMesh: %s" % (containers, destination))

    tris = [len(np.asarray(m.tri_indices)) // 3 for m in meshes]
    if tris != expected_tris:
        raise ConversionError(
            "triangle counts changed per mesh: %s -> %s: %s"
            % (expected_tris, tris, destination))

    low, high = _bounds([np.asarray(m.vertices) for m in meshes])
    if not (np.allclose(low, source_bounds[0], atol=tolerance)
            and np.allclose(high, source_bounds[1], atol=tolerance)):
        raise ConversionError(
            "bounding box moved: %s/%s -> %s/%s: %s"
            % (source_bounds[0], source_bounds[1], low, high, destination))

    for info in check.models_reader.bone_infos:
        if info is None:
            continue
        stale = [n for n, v in enumerate(info.parents) if int(v) == PZ_NO_PARENT]
        if stale:
            raise ConversionError(
                "kept the v50 root sentinel 255 at bone(s) %s, which JWE3 reads "
                "as bone index 255: %s" % (stale, destination))

    return {"version": check.context.version, "meshes": len(meshes),
            "tris": sum(tris),
            "vertices": sum(int(m.vertex_count) for m in meshes)}
