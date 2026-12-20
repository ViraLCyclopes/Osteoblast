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


def _capture(mesh, model_info, dynamic_id: int = -1):
    """Lift everything set_verts will need, while the PZ mesh is still readable.

    `vertex_bone` follows the Blender exporter's rule exactly
    (`export_weights`): a vertex names a bone ONLY when it has exactly one
    non-zero weight; a blended vertex is DYNAMIC.  An earlier version used
    `bone_indices[:, 0]`, which handed a real bone to blended vertices too, so
    faces that should have been dynamic were chunked as rigidly bone-attached
    and lost their blend - our Aardvark body came out 100 static / 17 weighted
    where vanilla Pyroraptor is roughly 138/168.

    Weights are sorted strongest-first and truncated to 4, as the exporter does.
    """
    import numpy as np
    bone_indices = np.asarray(mesh.bone_indices)
    bone_weights = np.asarray(mesh.bone_weights)
    weights = []
    vertex_bone = []
    for v in range(int(mesh.vertex_count)):
        pairs = [(int(b), float(w))
                 for b, w in zip(bone_indices[v], bone_weights[v]) if w > 0.0]
        pairs.sort(key=lambda pair: pair[1], reverse=True)
        del pairs[4:]
        if not pairs:
            # A vertex with no positive weight still has to name a bone; treat
            # the repair as a rigid single influence.
            pairs = [(int(bone_indices[v][0]), 1.0)]
        weights.append(pairs)
        vertex_bone.append(pairs[0][0] if len(pairs) == 1 else dynamic_id)
    return {
        "count": int(mesh.vertex_count),
        # Winding: read RAW indices but flip them, because `mesh.tris = ...`
        # flips again on the way in (both the getter and the setter reverse each
        # tri "to account for the flipped normals from mirroring in blender").
        # Feeding raw tris to the setter reverses them exactly once, which
        # inverts every normal in the model - game-observed 2026-09-26.
        "faces": _drop_degenerate(
            np.flip(np.asarray(mesh.tri_indices).reshape(-1, 3), axis=-1)),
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
        "vertex_bone": vertex_bone,
        "shell_count": int(mesh.shell_count),
        "rigged": bool(len(mesh.bone_indices)),
        # PZ keeps these on the ModelInfo; JWE3 wants them on the mesh, which is
        # also where the Blender exporter copies them to.
        "pack_base": getattr(model_info, "pack_base",
                             getattr(mesh, "pack_base", 1.0)),
        "precision": getattr(model_info, "precision",
                             getattr(mesh, "precision", 1.0)),
    }


def _drop_degenerate(faces):
    """Discard triangles that name the same vertex twice.

    **Planet Zoo ships these; JWE3 does not.** Measured 2026-09-27 on the Aardvark:
    PZ's fin carries 1,879 of 22,962 (8.2%) triangles whose three indices are not
    distinct, and every other PZ mesh carries none. Vanilla JWE3 fins - Pyroraptor,
    Ornithomimus - carry zero.

    Such a triangle has no area, so nothing visible is lost. What it DOES produce
    is a self-edge (a, a) and a pile of non-manifold ones: our fin measured 1,305
    self-edges and edges shared by up to 8 faces, against vanilla's 0 and a clean
    manifold 2. That is what made Blender 5.2 hang for minutes entering Edit Mode
    on the fin - 4.5 tolerates it, 5.2 does not, and vanilla's larger 35,346-poly
    fin enters in 0.11s.

    Dropping them is also what keeps the model closest to vanilla, which is the
    standing requirement for this port.
    """
    import numpy as np

    if faces.size == 0:
        return faces
    a, b, c = faces[:, 0], faces[:, 1], faces[:, 2]
    keep = (a != b) & (b != c) & (a != c)
    return faces[keep]


def _group_faces(data, api):
    """`pre_chunk`, driven off the mesh's own bone indices instead of bmesh.

    A face whose vertices all share one bone becomes a static chunk for that
    bone; a face spanning several becomes dynamic.  Small static chunks are
    folded into the dynamic one, which is what the exporter does.

    `data["vertex_bone"]` already encodes the exporter's rule - a vertex names a
    bone only when it has exactly one non-zero weight, otherwise DYNAMIC - so a
    face is static only when all three vertices are rigid on the SAME bone.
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
    # Fold undersized static groups into the dynamic one, CREATING it if the mesh
    # has no dynamic faces of its own.
    #
    # Gating this on `dynamic in groups` - which is what the exporter's own
    # comment describes - shattered any mesh whose faces are all rigid on some
    # bone: every 1-3 face group survived as its own chunk. Measured 2026-09-27,
    # the Aardvark came out at 7,786 chunks, median 4 triangles, 53% of them <= 4,
    # against 2,898/median 45 for vanilla Pyroraptor and 3,459/median 32 for
    # Ornithomimus. Chunks are draw and cull units, so that is a real cost in game
    # as well as a pathological mesh to load in Blender.
    #
    # A dynamic chunk carries per-vertex weights instead of one bone index, which
    # is always valid for a rigged mesh - it is what cobra's exporter emits for a
    # skinned Blender object, and it lets `partition()` grow proper 60-triangle
    # chunks instead of honouring an accidental per-bone split.
    #
    # NO_BONES_ID is excluded: an unrigged mesh has no weights to put in a dynamic
    # chunk, and it is a single group anyway, so there is nothing to fold.
    undersized = [key for key, tris in groups.items()
                  if key not in (dynamic, api["NO_BONES_ID"])
                  and len(tris) < api["DISCARD_STATIC_TRIS"]]
    if undersized:
        merged = groups.setdefault(dynamic, [])
        for key in undersized:
            merged.extend(groups.pop(key))
    return groups


CHUNK_MAX_TRIS = 60
CHUNK_MAX_VERTS = 60
# Hard format limit, not a tuning knob: a chunk's tri indices are uint8.
CHUNK_MAX_LOCAL_VERTS = 255


def _vert_tuple(data, g, blended):
    """One vertex in the layout `set_verts` expects."""
    return (
        data["vertices"][g],
        blended,                         # use_blended_weights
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
    )


def _islands(faces):
    """Split faces into connected components, joined by shared vertices."""
    parent: dict[int, int] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for face in faces:
        for v in face:
            parent.setdefault(v, v)
        union(face[0], face[1])
        union(face[0], face[2])
    grouped: dict[int, list] = {}
    for face in faces:
        grouped.setdefault(find(face[0]), []).append(face)
    return list(grouped.values())


def _pack_islands(faces, max_tris=CHUNK_MAX_TRIS, max_verts=CHUNK_MAX_VERTS):
    """(islands too big to be one chunk, buckets of small islands packed together).

    **Cobra's chunker cannot cross an island boundary.** `Chunk.grow` only ever
    adds DIRECT NEIGHBOURS of tris already in the chunk, and when none remain it
    breaks - for static chunks the `break` sits immediately above commented-out
    code whose own label is "avoid tiny chunks". So every disconnected scrap of
    geometry becomes its own chunk however small it is, and fur fin cards are
    isolated quads: 2 triangles each, one chunk each.

    Measured 2026-09-27, that gave the Aardvark 7,786 chunks at median 4 triangles
    with 53% of them <= 4, against vanilla Pyroraptor's 2,898/median 45 and
    Ornithomimus' 3,459/median 32. Vanilla is even because Frontier's own exporter
    packs unrelated cards into one chunk; cobra's does not, so we do it here.

    Chunks are draw and cull units, so this is a real cost in game, not only a
    pathological mesh for Blender to load.
    """
    big, small = [], []
    for island in _islands(faces):
        (big if len(island) > max_tris else small).append(island)

    # First-fit-decreasing: keeps buckets full without needing adjacency.
    packed, current, current_verts = [], [], set()
    for island in sorted(small, key=len, reverse=True):
        verts = {v for face in island for v in face}
        if current and (len(current) + len(island) > max_tris
                        or len(current_verts | verts) > max_verts):
            packed.append(current)
            current, current_verts = [], set()
        current.extend(island)
        current_verts |= verts
    if current:
        packed.append(current)
    return big, packed


def _pack_buckets(buckets, max_tris=CHUNK_MAX_TRIS, max_verts=CHUNK_MAX_VERTS):
    """First-fit face buckets into chunk-sized groups, each bucket ATOMIC.

    Not `_pack_islands`: that recomputes connectivity, and leftovers taken from one
    island are still joined to each other, so re-islanding merges them straight
    back into a single oversized island. Doing that shipped a 328-triangle chunk
    where vanilla's largest is 64 - and since a chunk's vertex indices are uint8,
    an oversized chunk corrupts silently once it passes 255 vertices.
    """
    out, current, current_verts = [], [], set()
    for bucket in sorted(buckets, key=len, reverse=True):
        verts = {v for face in bucket for v in face}
        if current and (len(current) + len(bucket) > max_tris
                        or len(current_verts | verts) > max_verts):
            out.append(current)
            current, current_verts = [], set()
        current.extend(bucket)
        current_verts |= verts
    if current:
        out.append(current)
    return out


def _rechunk(data, api):
    """(tris_chunks, verts) in the layout `mesh.tris` and `set_verts` expect."""
    out_tris: list = []
    out_verts: list = []
    dynamic = api["DYNAMIC_ID"]
    for bone_id, faces in _group_faces(data, api).items():
        blended = bone_id == dynamic

        def emit(bucket):
            used = sorted({i for face in bucket for i in face})
            if len(used) > CHUNK_MAX_LOCAL_VERTS:
                # A chunk's tri indices are written as uint8, so this wraps rather
                # than erroring - exactly the class of silent corruption that is
                # invisible until the game renders garbage.
                raise ConversionError(
                    "chunk would hold %d vertices; the format allows %d"
                    % (len(used), CHUNK_MAX_LOCAL_VERTS))
            local = {global_i: i for i, global_i in enumerate(used)}
            out_verts.extend(_vert_tuple(data, g, blended) for g in used)
            out_tris.append((bone_id, [[local[i] for i in face] for face in bucket]))

        big, packed = _pack_islands(faces)
        leftovers = list(packed)
        for island in big:
            # Large connected islands are exactly what partition() is good at, so
            # let cobra split them by adjacency. It indexes in_tris into in_verts,
            # so remap to island-local first, then map its chunks back.
            used = sorted({i for face in island for i in face})
            local = {global_i: i for i, global_i in enumerate(used)}
            in_verts = [_vert_tuple(data, g, blended) for g in used]
            in_tris = [tuple(local[i] for i in face) for face in island]
            chunks, _verts = [], []
            # is_shell=False on purpose: it would drop cobra to 8-triangle chunks
            # "to avoid flickering", and vanilla's own shells measure 60-64.
            chunked = api["ChunkedMesh"](in_tris, in_verts, chunks, _verts,
                                         bone_id, False)
            chunked.partition()
            for chunk in chunked.chunks:
                # `chunk.tris` is ISLAND-local, so it maps back through `used`.
                # The (bone_id, tris) tuples partition() appends to `chunks` do
                # NOT: `remap()` rewrites those to CHUNK-local indices against the
                # chunk's own vertex subset. Mapping those through `used` indexes
                # arbitrary vertices and shreds the mesh into spikes - and it
                # survives both gates, because the triangle COUNT and the overall
                # bounding box are unchanged. Found in Blender, 2026-09-27.
                globals_ = [[used[i] for i in tri] for tri in chunk.tris]
                if not globals_:
                    continue
                # Repack short chunks rather than ship slivers: partition() fills
                # greedily and leaves a remainder per island.
                if len(globals_) >= CHUNK_MAX_TRIS // 2:
                    emit(globals_)
                else:
                    leftovers.append(globals_)

        # One more first-fit pass over everything short, across all islands.
        for bucket in _pack_buckets(leftovers):
            emit(bucket)
    return out_tris, out_verts


def plan_filter(model_info, drop: set[str]) -> dict:
    """Work out what survives dropping some materials, WITHOUT touching anything.

    Used for PZ fur, though NOT because JWE3 cannot do fur - it can.  Measured
    2026-09-26 off Pyroraptor: JWE3 ships `DinosaurFur_Vanilla_Shell`,
    `_Fin` and `_BaseLayered`, a near one-to-one match for PZ's `FurShell`,
    `FurFin` and `FurBase`.  What does not carry over is the TEXTURE contract -
    the two shaders share only `pShellMap` - so fur needs its FGMs re-authored,
    and dropping it is a way to defer that, not a limitation of the engine.

    A material is referenced by an *object*, an object names a mesh, and a LOD is
    a contiguous RANGE of objects, so dropping a material touches all four arrays
    and their counts.  A LOD left with no objects is removed: the Aardvark's last
    LOD is fur-only.

    Planning is separate from applying because the caller has to read the geometry
    off the ORIGINAL mesh array before it is resized.
    """
    lowered = {name.casefold() for name in drop}
    materials = list(model_info.model.materials)
    keep_material = [i for i, m in enumerate(materials)
                     if m.name.casefold() not in lowered]
    if not keep_material:
        raise ConversionError("dropping %s would leave no materials" % sorted(drop))

    objects = list(model_info.model.objects)
    keep_flags = [int(o.material_index) in keep_material for o in objects]
    material_map = {old: new for new, old in enumerate(keep_material)}

    kept_meshes: list[int] = []
    kept_objects: list[tuple[int, int]] = []
    for o, keep in zip(objects, keep_flags):
        if not keep:
            continue
        mesh_index = int(o.mesh_index)
        if mesh_index not in kept_meshes:       # mesh order follows first use
            kept_meshes.append(mesh_index)
        kept_objects.append((material_map[int(o.material_index)], mesh_index))
    # Second pass now that the mesh order is settled.
    mesh_map = {old: new for new, old in enumerate(kept_meshes)}
    kept_objects = [(m, mesh_map[mesh]) for m, mesh in kept_objects]

    lods = list(model_info.model.lods)
    kept_lods, cursor = [], 0
    for lod in lods:
        first, last = int(lod.first_object_index), int(lod.last_object_index)
        survivors = sum(1 for i in range(first, last) if keep_flags[i])
        if not survivors:
            continue
        kept_lods.append({
            "distance": float(lod.distance),
            "stream_index": int(lod.stream_index),
            "bone_index": int(lod.bone_index),
            "first_object_index": cursor,
            "last_object_index": cursor + survivors,
        })
        cursor += survivors

    return {
        "materials": [(materials[i].name,
                       jwe3_blend_mode(materials[i].blend_mode))
                      for i in keep_material],
        "objects": kept_objects,
        "meshes": kept_meshes,
        "lods": kept_lods,
        "dropped_materials": len(materials) - len(keep_material),
        "dropped_objects": len(objects) - len(kept_objects),
        "dropped_lods": len(lods) - len(kept_lods),
        "dropped_meshes": len(model_info.model.meshes) - len(kept_meshes),
    }


def deshare_meshes(plan: dict) -> tuple[dict, list[int]]:
    """Give every object its OWN mesh slot.  Returns (new plan, source slots).

    **JWE3 draws one material per mesh.**  Measured 2026-09-26: vanilla
    Pyroraptor_Female is 20 meshes / 4 materials / 20 objects with ZERO meshes
    carrying more than one material, while the PZ Aardvark is 15 / 5 / 17 -
    meshes 1 and 4 each carry `Fur` AND `Fur_Shell`, and the two surplus objects
    ARE that sharing.  Blender cannot express the shared form either: its
    exporter reads `b_me.materials[0]` and never iterates slots, so the
    duplicate is not a workaround for the addon, it is the only representable
    shape.

    The shell is the SAME surface re-rendered displaced, so both materials cover
    the same faces - which is why this duplicates whole meshes rather than
    splitting faces between them.

    Every object gets its own slot unconditionally, so `len(meshes) ==
    len(objects)` always holds afterwards and a model with no sharing comes back
    in the same order.  `source_slots[i]` is the OLD mesh slot that new slot `i`
    copies, which is what lets the caller re-index its captured geometry.

    LODs are returned untouched: the object COUNT does not change, so
    `first/last_object_index` stay valid.
    """
    new_meshes: list[int] = []
    new_objects: list[tuple[int, int]] = []
    source_slots: list[int] = []
    for material_index, mesh_slot in plan["objects"]:
        source_slots.append(mesh_slot)
        new_objects.append((material_index, len(new_meshes)))
        new_meshes.append(plan["meshes"][mesh_slot])
    out = dict(plan)
    out["objects"] = new_objects
    out["meshes"] = new_meshes
    return out, source_slots


FUR_SHELL_SUFFIX = "_fur_shell"
VANILLA_SHELL_LAYERS = 3

# PZ blend mode -> JWE3 blend mode, for the modes that actually differ.
#
# GAME-OBSERVED 2026-09-27: with PZ's 263 the fur SHELL was never rasterised. The
# body rendered, the fin's 6 was already right, the OVL packed and collected, and
# nothing errored - the shell just did not draw.
#
# Census: both vanilla JWE3 fur species agree on 7, and every other mode already
# matches across the two games, so this is the single disagreement:
#
#     Pyroraptor_Fur_Shell       7     Aardvark_Female_Fur_Shell  263
#     Therizinosaurus_Fur_Shell  7     (263 == 256 + 7)
#
# Only MEASURED pairs are remapped. 263 looks like "7 plus a high bit JWE3 does
# not use", and masking on that theory would be inventing bit semantics - the same
# move that produced the since-disproven BC1 rule.
BLEND_MODE_REMAP = {263: 7}


def jwe3_blend_mode(value: int) -> int:
    """Translate one PZ material blend mode, leaving unmeasured values alone."""
    return BLEND_MODE_REMAP.get(int(value), int(value))


def replicate_shells(plan: dict, layers: int = VANILLA_SHELL_LAYERS
                     ) -> tuple[dict, list[tuple[int, int]]]:
    """Layer every fur shell the way vanilla does.  Returns (plan, shell fields).

    **A JWE3 fur shell is `layers` replicated meshes, not one.**  Measured
    2026-09-26 on vanilla Pyroraptor_Female and Therizinosaurus_Female, reading
    `shell_index` / `shell_count` off the `TriChunk`s - the only place those
    fields exist (ms2.xml:632-633 declares them on TriChunk, NOT on ChunkedMesh,
    so a mesh-level `getattr` reads a default and can never disagree):

        _Fur, _Feathers, _Fur_Fin   shell_index 0   shell_count 0
        _Fur_Shell x3               shell_index 0/1/2   shell_count 3

    The three shell meshes hold the SAME geometry with the same chunk count; only
    the index differs.  Both species' shell FGMs set
    `pDinosaurFur_OverrideShellCount = -1` - "use the mesh's count" - so the layer
    count is geometry, and the shader takes its displacement from
    `shell_index / shell_count`.  One mesh at 0/1 renders a single layer flat
    against the skin: fur with no volume.

    PZ expresses the same thing differently - its fur mesh carries
    `ModelFlag.num_shells = 5` and the geometry is stored ONCE - which is why
    this is a conversion and not a copy.  We follow JWE3's 3, not PZ's 5.

    `shell_count` is left OFF the returned mesh data on purpose: `_rechunk` reads
    `data["shell_count"] > 1` to pick 8-triangle chunks over 60, and vanilla
    shells measure 60-64 triangles per chunk, so feeding the layer count into
    chunking would move us AWAY from vanilla.  The shell fields are metadata.

    Run this AFTER `deshare_meshes`, which is what gives the shell its own slot.
    """
    names = [str(name) for name, _blend in plan["materials"]]
    is_shell = [names[material_index].casefold().endswith(FUR_SHELL_SUFFIX)
                for material_index, _slot in plan["objects"]]
    expansion = [layers if shell else 1 for shell in is_shell]

    new_objects: list[tuple[int, int]] = []
    new_meshes: list[int] = []
    shell_fields: list[tuple[int, int]] = []
    for old_index, (material_index, slot) in enumerate(plan["objects"]):
        for layer in range(expansion[old_index]):
            new_objects.append((material_index, len(new_meshes)))
            new_meshes.append(plan["meshes"][slot])
            shell_fields.append((layer, layers) if is_shell[old_index] else (0, 0))

    # A LOD is a contiguous RANGE of objects, so every range past a replicated
    # shell shifts.  Recompute from a cursor over each LOD's own expansion.
    new_lods = []
    cursor = 0
    for lod in plan["lods"]:
        first, last = int(lod["first_object_index"]), int(lod["last_object_index"])
        total = sum(expansion[first:last])
        new_lods.append(dict(lod, first_object_index=cursor,
                             last_object_index=cursor + total))
        cursor += total

    out = dict(plan)
    out["objects"] = new_objects
    out["meshes"] = new_meshes
    out["lods"] = new_lods
    return out, shell_fields


def dedupe_materials(model_info) -> int:
    """Collapse materials that share a name into one entry, remapping objects.

    **JWE3 draws one material per mesh**, and renaming several PZ materials onto
    a single JWE3 one leaves several identical entries behind - the Aardvark
    ended up with two separate `rocks_desert` slots.  Vanilla never does this:
    the Thylacine's two materials have two distinct names.

    Returns how many entries were removed.
    """
    model = model_info.model
    materials = [(m.name, int(m.blend_mode)) for m in model.materials]
    unique: list = []
    remap: dict = {}
    for index, entry in enumerate(materials):
        key = (entry[0].casefold(), entry[1])
        for position, kept in enumerate(unique):
            if (kept[0].casefold(), kept[1]) == key:
                remap[index] = position
                break
        else:
            remap[index] = len(unique)
            unique.append(entry)
    if len(unique) == len(materials):
        return 0

    objects = [(remap[int(o.material_index)], int(o.mesh_index))
               for o in model.objects]
    model_info.num_materials = len(unique)
    model.reset_field("materials")
    for slot, (name, blend_mode) in zip(model.materials, unique):
        slot.name = name
        slot.blend_mode = blend_mode
    for slot, (material_index, mesh_index) in zip(model.objects, objects):
        slot.material_index = material_index
        slot.mesh_index = mesh_index
    return len(materials) - len(unique)


def apply_filter(model_info, plan: dict) -> None:
    """Resize the model's arrays to the plan and write the scalars back.

    Assigning a plain Python list looks like it works and then fails on SAVE,
    because cobra's writer needs its own Array type (`.arg`, `.dtype`).  The
    supported route is: set the count, reset_field to get a fresh array of that
    length, then repopulate.
    """
    model = model_info.model
    model_info.num_materials = len(plan["materials"])
    model_info.num_objects = len(plan["objects"])
    model_info.num_meshes = len(plan["meshes"])
    model_info.num_lods = len(plan["lods"])
    if hasattr(model_info, "num_lods_2"):
        model_info.num_lods_2 = len(plan["lods"])

    for field in ("materials", "objects", "lods", "meshes"):
        model.reset_field(field)

    for slot, (name, blend_mode) in zip(model.materials, plan["materials"]):
        slot.name = name
        slot.blend_mode = blend_mode
    for slot, (material_index, mesh_index) in zip(model.objects, plan["objects"]):
        slot.material_index = material_index
        slot.mesh_index = mesh_index
    for slot, values in zip(model.lods, plan["lods"]):
        for key, value in values.items():
            setattr(slot, key, value)


# PZ's physics surfaces are named for animals; JWE3's enum has no such members,
# and an unknown member is not tolerated - cobra's importer raises
# `enum "Animal" not found in (...)` on the FIRST collider and abandons the rest,
# so 37 of 38 capsules silently vanish.  Values measured off vanilla Pyroraptor,
# which is the closest JWE3 analogue to a quadruped animal rig.
SURFACE_MAP = {"Animal": "DinosaurLimb"}
CLASSIFICATION_MAP = {"Animal": "Dinosaur"}


def retarget_colliders(model) -> dict:
    """Rename PZ-only collider enum members to their JWE3 equivalents."""
    changed = {"surface": 0, "classification": 0}
    seen = set()
    for info in model.models_reader.bone_infos:
        if info is None or id(info) in seen:
            continue
        seen.add(id(info))
        for joint_info in list(info.joints.joint_infos):
            for hitcheck in list(getattr(joint_info, "hitchecks", []) or []):
                surface = SURFACE_MAP.get(str(hitcheck.surface_name))
                if surface:
                    hitcheck.surface_name = surface
                    changed["surface"] += 1
                classification = CLASSIFICATION_MAP.get(
                    str(hitcheck.classification_name))
                if classification:
                    hitcheck.classification_name = classification
                    changed["classification"] += 1
    return changed


def relink_model(model_info) -> None:
    """Rebuild the runtime links `save` relies on.

    cobra normally makes these in `lookup_material()` while reading, but
    `reset_field` drops them, and `update_buffer_2_bytes` then dies on
    `lod.objects`.  Done by hand rather than by calling `lookup_material`,
    because that also rewrites `material.name` from `name_index` and would
    undo any rename.

    Must run AFTER the meshes are rebuilt - an object needs a real mesh to link.
    """
    model = model_info.model
    for obj in model.objects:
        obj.mesh = model.meshes[int(obj.mesh_index)].mesh
        obj.material = model.materials[int(obj.material_index)]
    for lod in model.lods:
        lod.objects = model.objects[int(lod.first_object_index):
                                    int(lod.last_object_index)]
    # Every mesh must also carry the index of the LOD that owns it.  PZ keeps the
    # ranges on `model.lods`, and cobra's Blender exporter sets `mesh.lod_index`
    # from them (export_ms2.py: `wrapper.mesh.lod_index = lod_i`), but a rebuild
    # that never assigns it leaves every mesh at 0 - so the game draws ALL LODs at
    # once, stacked.  The lower-detail Skin meshes then overlay the LOD0 body and
    # the model renders with that material's atlas (mouth, teeth, tongue) on the
    # fur.  Game-observed on the PZ Aardvark 2026-09-26: 13 meshes all at lod 0,
    # against 0,0,0,1,1,1,2,2,3,3,4,4,5 in a working Blender round trip.
    for lod_index, lod in enumerate(model.lods):
        for obj in lod.objects:
            obj.mesh.lod_index = lod_index
    # JWE3 binds the material PER CHUNK, not per object: every tri_chunk carries
    # its own material_index, and that is what the renderer uses.  The chunker
    # leaves them all at 0, so a mesh whose object points at material 1 still
    # draws with material 0 - the fur body renders with the Skin atlas (mouth,
    # teeth, tongue) on it.  Game-observed on the PZ Aardvark 2026-09-26: our fur
    # chunks held material_index 0 where a working Blender round trip held 1.
    for obj in model.objects:
        material_index = int(obj.material_index)
        for chunk in obj.mesh.tri_chunks:
            chunk.material_index = material_index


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


def convert(source: str, destination: str, cobra_dir: str | None = None,
            drop_materials: set[str] | None = None,
            material_renames: dict[str, str] | None = None,
            model_name: str | None = None, source_model: str | None = None) -> dict:
    """Transcode one PZ model.  Returns a report; raises on failure.

    `drop_materials` removes everything drawn with those materials - use it for
    PZ fur, whose textures do not map onto JWE3's fur shaders unchanged.
    `material_renames` points the survivors at materials that exist on the JWE3
    side; without either, the output keeps PZ material names that nothing in JWE3
    can resolve.

    `model_name` renames the ms2's `mdl_2_names` entry, and **a scenery mod almost
    always needs it.**  That name becomes the `<name>.mdl2` entry when the ms2 is
    packed, and `.mdl2` is what a prefab's `Model.ModelName` and `HitcheckModel`
    actually resolve against.  Leave it alone and the package ships
    `aardvark_female.mdl2` while the prefab asks for `VLAardvark`, so the model
    silently does not render AND has no hitcheck - one cause, two symptoms, and
    nothing is logged.
    """
    api = _cobra(cobra_dir)
    import numpy as np

    model = api["Ms2File"]()
    model.load(source, read_bytes=True, read_editable=True)
    if model.context.version != SOURCE_VERSION:
        raise ConversionError(
            "expected a Planet Zoo MS2 v%d, got v%s: %s"
            % (SOURCE_VERSION, model.context.version, source))

    if source_model:
        selected = [i for i in model.model_infos if i.name == source_model]
        if len(selected) != 1:
            raise ConversionError(f"Expected one {source_model!r}, found {len(selected)}")
        model.model_infos[:] = selected
        model.models_reader.bone_infos[:] = [selected[0].bone_info]
        selected[0].increment_flag = 0

    # Plan the filter, capture geometry off the ORIGINAL arrays, then resize.
    # That order matters: apply_filter calls reset_field, which replaces the mesh
    # wrappers with empty ones, so anything read afterwards would be gone.
    filtered = {"dropped_materials": 0, "dropped_objects": 0,
                "dropped_lods": 0, "dropped_meshes": 0}
    # Plan UNCONDITIONALLY, even with nothing to drop: the de-share pass below
    # works on the plan, and `apply_filter` is what writes the resized arrays.
    # Gating this on `drop_materials` meant that a build which drops nothing got
    # no plan, no apply_filter and therefore no de-share.
    plans = {}
    shells = {}
    deshared = 0
    layered = 0
    for model_info in model.model_infos:
        plan = plan_filter(model_info, set(drop_materials or ()))
        for key in filtered:
            filtered[key] += plan[key]
        before = len(plan["meshes"])
        plan, _source_slots = deshare_meshes(plan)
        deshared += len(plan["meshes"]) - before
        # Order matters: de-share gives the shell its own slot, and only then can
        # that slot be replicated into vanilla's three layers.
        before = len(plan["meshes"])
        plan, shell_fields = replicate_shells(plan)
        layered += len(plan["meshes"]) - before
        plans[id(model_info)] = plan
        shells[id(model_info)] = shell_fields

    captured = []
    owners = []
    shell_per_slot: list[tuple[int, int]] = []
    for model_info in model.model_infos:
        plan = plans[id(model_info)]
        wrappers = list(model_info.model.meshes)
        # Capture each ORIGINAL mesh once, then hand out one dict per new slot.
        # `plan["meshes"]` is post-de-share and post-replication, so it may name
        # the same original mesh several times; capturing per slot would read the
        # same buffers repeatedly.  The memo key is that original mesh INDEX,
        # which is exactly what "same geometry" means here.  Each slot still gets
        # its own dict, so nothing downstream can mutate another slot's entry.
        once = {}
        for slot, original in enumerate(plan["meshes"]):
            if original not in once:
                once[original] = _capture(
                    wrappers[original].mesh, model_info,
                    dynamic_id=api["DYNAMIC_ID"])
            captured.append(dict(once[original]))
            owners.append(model_info)
        shell_per_slot.extend(shells[id(model_info)])

    for model_info in model.model_infos:
        apply_filter(model_info, plans[id(model_info)])

    renamed = 0
    merged = 0
    if material_renames:
        lowered = {k.casefold(): v for k, v in material_renames.items()}
        for model_info in model.model_infos:
            for material in model_info.model.materials:
                replacement = lowered.get(material.name.casefold())
                if replacement:
                    material.name = replacement
                    renamed += 1
        # Renaming several materials onto one JWE3 material leaves duplicate
        # entries; JWE3 expects one material per mesh and no redundant slots.
        for model_info in model.model_infos:
            merged += dedupe_materials(model_info)

    pairs = _wrappers(model)
    if len(pairs) != len(captured):
        raise ConversionError(
            "filter left %d mesh slots but %d were captured"
            % (len(pairs), len(captured)))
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
    for (wrapper, _), data, (shell_index, shell_count) in zip(
            pairs, captured, shell_per_slot):
        tris_chunks, verts = _rechunk(data, api)
        chunks += len(tris_chunks)
        # reset_field re-instantiates the wrapper's mesh under the NEW context,
        # which is what turns NewMeshData into ChunkedMesh.
        wrapper.reset_field("mesh")
        mesh = wrapper.mesh
        # The tris setter reads all of these; the exporter sets them the same way.
        # These two come from `replicate_shells`, not from the PZ source: PZ says
        # 1 on every mesh, vanilla JWE3 says 0 off a shell and 0/1/2-of-3 on one.
        # The `tris` setter below copies them onto every tri_chunk, which is the
        # only place the format declares them.
        mesh.shell_count = shell_count
        mesh.shell_index = shell_index
        mesh.mesh_format = api["MeshFormat"].SEPARATE
        mesh.material_effects = False
        if not np.isfinite(data["pack_base"]) or data["pack_base"] <= 0:
            raise ConversionError("Invalid vertex packing scale")
        mesh.pack_base = data["pack_base"]
        mesh.precision = data["precision"]
        mesh.tris = tris_chunks
        mesh.set_verts(verts)
        # The chunked setter fills each tri_chunk.tri_indices but never the
        # mesh-level flat array, which write_data reads for tri_index_count.
        mesh.tri_indices = np.concatenate(
            [np.asarray(c.tri_indices) for c in mesh.tri_chunks])

    # Relink only now that every mesh exists; save() recomputes the LOD vertex
    # and triangle totals from these links.
    for model_info in model.model_infos:
        relink_model(model_info)

    colliders = retarget_colliders(model)

    renamed_model = None
    if model_name:
        if len(model.model_infos) != 1:
            raise ConversionError(
                "model_name needs exactly one model, got %d" % len(model.model_infos))
        # Assign ModelInfo.name, NOT mdl_2_names: save() calls update_names(),
        # which rebuilds mdl_2_names from model_info.name and would discard a
        # direct assignment.
        renamed_model = (str(model.model_infos[0].name), model_name)
        model.model_infos[0].name = model_name

    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    model.save(destination)

    report = verify(destination, expected_tris, source_bounds, cobra_dir,
                    expect_model_name=model_name)
    report.update({"widened_parents": widened, "chunks": chunks,
                   "renamed_materials": renamed, "merged_materials": merged,
                   "colliders": colliders,
                   "model_name": renamed_model,
                   "deshared_meshes": deshared,
                   "layered_shells": layered,
                   "source_vertices": sum(d["count"] for d in captured)})
    report.update(filtered)
    return report


def _bounds(arrays):
    import numpy as np
    stacked = np.concatenate([a for a in arrays if len(a)])
    return stacked.min(axis=0), stacked.max(axis=0)


def verify(destination: str, expected_tris: list[int], source_bounds,
           cobra_dir: str | None = None, tolerance: float = 0.01,
           expect_model_name: str | None = None) -> dict:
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

    from .skin import check_skin
    for info in check.model_infos:
        if info.bone_info and len(info.bone_info.bones):
            check_skin(info)

    stale_enums = set()
    for info in check.models_reader.bone_infos:
        if info is None:
            continue
        for joint_info in list(info.joints.joint_infos):
            for hitcheck in list(getattr(joint_info, "hitchecks", []) or []):
                if str(hitcheck.surface_name) in SURFACE_MAP:
                    stale_enums.add(str(hitcheck.surface_name))
                if str(hitcheck.classification_name) in CLASSIFICATION_MAP:
                    stale_enums.add(str(hitcheck.classification_name))
    if stale_enums:
        raise ConversionError(
            "PZ-only collider enum(s) %s survived; JWE3 rejects the first one and "
            "drops every remaining collider: %s" % (sorted(stale_enums), destination))

    for info in check.models_reader.bone_infos:
        if info is None:
            continue
        stale = [n for n, v in enumerate(info.parents) if int(v) == PZ_NO_PARENT]
        if stale:
            raise ConversionError(
                "kept the v50 root sentinel 255 at bone(s) %s, which JWE3 reads "
                "as bone index 255: %s" % (stale, destination))

    if expect_model_name is not None:
        got = [str(n) for n in check.mdl_2_names]
        if got != [expect_model_name]:
            raise ConversionError(
                "mdl2 name is %s, not %r - the packed .mdl2 would not match the "
                "prefab's ModelName: %s" % (got, expect_model_name, destination))

    return {"version": check.context.version, "meshes": len(meshes),
            "tris": sum(tris), "mdl2": [str(n) for n in check.mdl_2_names],
            "vertices": sum(int(m.vertex_count) for m in meshes)}
