"""Convert a JWE2 MS2 (v52) into a JWE3 one (v55 as cobra-tools counts it).

Mind the version numbering, because 55 is not what the game ships.  JWE3's own
OVLs store **54** in the ms2 root, and so does Planet Coaster 2 - so cobra
cannot tell the two apart from a loose file.  `modules/formats/MS2.py`
`get_version()` therefore rewrites 54 to 55 whenever the OVL's game is JWE3
("Bumping ms2 version 54 to 55 to avoid version clash"), and 55 is the only
value that makes `is_jwe3()` fire.  So for a standalone .ms2 - which is all
this tool ever handles - 55 is correct and 54 would be read back as Planet
Coaster 2.

Nothing un-bumps on the way in: `Ms2Loader.create()` takes the version from the
loose file, so a mod OVL packed from our output carries 55 where vanilla
carries 54.  **Game-verified** that JWE3 accepts this: the Indominus Rex
Paddock buildings ship with 55 in all four ms2 files and render and place
correctly.

The conversion is not a version bump either.  JWE3 changed the bone-parent
field width, the vertex flag bit positions and the TriChunk bounds/index
metadata, so the geometry is decoded, every version-dependent field is rebuilt,
and the writer regenerates all four mesh buffers.

Two of those rebuilds were learned the hard way and both fail SILENTLY - the
file round-trips through cobra-tools looking perfect and is wrong in game:

* the bone-parent root sentinel widens with the field (255 -> 65535).  Carry
  255 across and JWE3 parents every root bone to bone 255, then resolves the
  bogus chain as a 180 degree roll - a building comes out upside down.
* collision-only models keep JWE2's "empty AABB" initialiser (min +9999 /
  max -9999, deriving a 13 km radius).  JWE3 tests placement against that
  volume rather than treating it as empty.

Extracted from the Indominus Rex Paddock port's build, where both are
game-verified.
"""

from __future__ import annotations

import logging
import os
import sys

# MS2 bone-parent root sentinels.  ms2.xml declares parents as ubyte until v52
# and ushort since v53, and its comment still says "255 = root" for BOTH, which
# is wrong for >=53.  vanilla-verified: every JWE3 mesh sampled (3 buildings,
# 4 scenery packs, 25 files) uses 65535 and none uses 255.
JWE2_NO_PARENT = 0xFF
JWE3_NO_PARENT = 0xFFFF

SOURCE_VERSION = 52
# cobra-tools' number for JWE3, not the game's: JWE3 OVLs hold 54, which clashes
# with Planet Coaster 2, so cobra bumps it to 55 on read.  See the module
# docstring - for a loose .ms2, 55 is the value that identifies as JWE3.
TARGET_VERSION = 55
TARGET_GAME = "Jurassic World Evolution 3"

class ConversionError(RuntimeError):
    pass


def _default_cobra() -> str:
    from core.settings import COBRA_HELP, SETTINGS
    if not SETTINGS.cobra_dir:
        raise ConversionError(COBRA_HELP)
    return SETTINGS.cobra_dir


def _ms2_class(cobra_dir: str | None):
    cobra_dir = cobra_dir or _default_cobra()
    if cobra_dir not in sys.path:
        sys.path.insert(0, cobra_dir)
    from generated.formats.ms2 import Ms2File
    # After the import, not before: cobra-tools configures the root logger as it
    # loads, and at DEBUG one model buries the report in thousands of lines.
    logging.getLogger().setLevel(logging.ERROR)
    logging.success = logging.info  # cobra calls this; stdlib has no such level
    return Ms2File


def read_version(path: str, cobra_dir: str | None = None) -> int:
    """Just the source version.

    Used to choose a backend, so it must make NO assumption about the mesh
    container - a Planet Zoo file has no `tris_count`, and probing with a
    JWE2-specific inspect() is what broke dispatch once already.
    """
    Ms2File = _ms2_class(cobra_dir)
    model = Ms2File()
    model.load(path, read_bytes=True)
    return int(model.context.version)


def inspect(path: str, cobra_dir: str | None = None) -> dict:
    """Version, counts and the two things that go wrong, without converting."""
    Ms2File = _ms2_class(cobra_dir)
    model = Ms2File()
    model.load(path, read_bytes=True)
    stale_parents = 0
    bone_infos = []
    seen: set[int] = set()
    for info in model.models_reader.bone_infos:
        if info is None or id(info) in seen:
            continue
        seen.add(id(info))
        bone_infos.append(info)
        stale_parents += sum(1 for v in info.parents if int(v) == JWE2_NO_PARENT)
    bad_bounds = sum(
        1 for info in model.model_infos
        if int(info.num_meshes) == 0
        and (float(info.radius) != 0.0 or float(info.bounds_min.x) != 0.0)
    )
    meshes = [w.mesh for i in model.model_infos for w in i.model.meshes]
    return {
        "version": model.context.version,
        "models": len(model.model_infos),
        "model_names": [i.name for i in model.model_infos],
        "meshes": len(meshes),
        "tris": sum(int(getattr(m, "tris_count", 0)) for m in meshes),
        "buffers": len(model.buffer_infos),
        "bone_infos": len(bone_infos),
        "stale_parents": stale_parents,
        "collision_only": sum(1 for i in model.model_infos if int(i.num_meshes) == 0),
        "bad_bounds": bad_bounds,
    }


def convert(source: str, destination: str, cobra_dir: str | None = None,
            material_renames: dict[str, str] | None = None) -> dict:
    """Convert one file.  Returns a report; raises ConversionError on failure."""
    Ms2File = _ms2_class(cobra_dir)
    renames = {k.casefold(): v for k, v in (material_renames or {}).items()}

    model = Ms2File()
    # Editable loading decodes vertices, chunks and indices.  A raw read/save
    # would retain JWE2 buffer bytes behind a JWE3 header, which validates as an
    # archive but renders no custom geometry in JWE3.
    model.load(source, read_bytes=True, read_editable=True)
    from .skin import signature
    pz2 = model.context.version == 56
    fingerprint = signature(model) if pz2 else None
    if not pz2 and model.context.version != SOURCE_VERSION:
        raise ConversionError(
            "expected JWE2 MS2 v%d or PZ2 v56, got v%s: %s"
            % (SOURCE_VERSION, model.context.version, source)
        )

    renamed = 0
    for model_info in model.model_infos:
        for material in model_info.model.materials:
            replacement = renames.get(material.name.casefold())
            if replacement:
                material.name = replacement
                renamed += 1

    expected_models = len(model.model_infos)
    expected_buffers = len(model.buffer_infos)

    bone_infos = list(model.models_reader.bone_infos)
    parent_lists = {id(i): [int(v) for v in i.parents] for i in bone_infos}
    model.game = TARGET_GAME
    fixed_parents = 0
    seen: set[int] = set()
    for bone_info in bone_infos:
        if id(bone_info) in seen:
            continue
        seen.add(id(bone_info))
        if pz2:
            # v56 moves one of the leading zero words to the header tail.
            if any(bone_info.zeros) or bone_info.zero_pz_2:
                raise ConversionError("Unexpected nonzero PZ2 bone header padding")
            bone_info.reset_field("zeros")
            # v56 already has 16-bit parents and JWE3 enumeration/nibbles.
            continue
        original = parent_lists[id(bone_info)]
        parents = [JWE3_NO_PARENT if v == JWE2_NO_PARENT else v for v in original]
        fixed_parents += sum(1 for a, b in zip(original, parents) if a != b)
        bone_info.reset_field("parents")
        bone_info.parents[:] = parents
        bone_info.reset_field("enumeration")
        bone_info.reset_field("jwe_3_nibbles")
        for index in range(int(bone_info.enum_count)):
            bone_info.enumeration[index] = index

    zeroed_bounds = 0
    for model_info in model.model_infos:
        if int(model_info.num_meshes) != 0:
            continue
        for field in ("bounds_min", "bounds_max", "bounds_min_repeat",
                      "bounds_max_repeat", "center"):
            vector = getattr(model_info, field, None)
            if vector is not None:
                vector.x = vector.y = vector.z = 0.0
        model_info.radius = 0.0
        zeroed_bounds += 1

    expected_geometry: list[tuple[int, int]] = []
    for model_info in model.model_infos:
        for wrapper in model_info.model.meshes:
            mesh = wrapper.mesh
            expected_geometry.append((int(mesh.vertex_count), int(mesh.tris_count)))
            if pz2:
                # Keep packed geometry, shell layers and skin weights verbatim.
                # The PZ2 weights word has an additional bit before has_weights.
                for chunk in mesh.vert_chunks:
                    flag = chunk.weights_flag
                    if int(flag.mesh_format) > 3:
                        raise ConversionError(f"Unsupported PZ2 mesh format {flag.mesh_format}")
                    chunk.reset_field("weights_flag")
                    for field in ("mesh_format", "material_effects", "has_weights", "bone_index"):
                        setattr(chunk.weights_flag, field, getattr(flag, field))
                continue
            for tri_chunk in mesh.tri_chunks:
                tri_chunk.reset_field("bounds")
            for vert_chunk in mesh.vert_chunks:
                flag = vert_chunk.weights_flag
                mesh_format = flag.mesh_format
                has_weights = bool(flag.has_weights)
                bone_index = int(flag.bone_index)
                vert_chunk.reset_field("weights_flag")
                vert_chunk.weights_flag.mesh_format = mesh_format
                vert_chunk.weights_flag.material_effects = False
                vert_chunk.weights_flag.has_weights = has_weights
                vert_chunk.weights_flag.bone_index = bone_index
            # Recalculate JWE3 half-float chunk bounds, value_min and packed
            # vertex metadata.  save() then supplies tris_index and offsets.
            mesh.pack_verts()

    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    model.save(destination)
    report = verify(destination, expected_models, expected_buffers,
                    expected_geometry, cobra_dir, fingerprint=fingerprint)
    report.update({"renamed_materials": renamed, "fixed_parents": fixed_parents,
                   "zeroed_bounds": zeroed_bounds})
    return report


def verify(destination: str, expected_models: int, expected_buffers: int,
           expected_geometry: list[tuple[int, int]],
           cobra_dir: str | None = None, *, fingerprint=None) -> dict:
    """Re-read what was written.  Both silent failures are checked here.

    A clean round trip is NOT evidence: cobra's importer accepts 255 and 65535
    alike, so the sentinel has to be asserted explicitly against the file on
    disk.
    """
    Ms2File = _ms2_class(cobra_dir)
    check = Ms2File()
    pz2 = fingerprint is not None
    check.load(destination, read_bytes=True, read_editable=pz2)
    if pz2:
        from .skin import check_skin, signature
        if signature(check) != fingerprint:
            raise ConversionError("PZ2 rig, geometry, skin or shell data changed")
        for info in check.model_infos:
            check_skin(info)

    if check.context.version != TARGET_VERSION:
        raise ConversionError("did not write v%d: %s" % (TARGET_VERSION, destination))
    if len(check.model_infos) != expected_models or len(check.buffer_infos) != expected_buffers:
        raise ConversionError("structure count changed: %s" % destination)

    geometry = [(int(w.mesh.vertex_count), int(w.mesh.tris_count))
                for i in check.model_infos for w in i.model.meshes]
    if geometry != expected_geometry:
        raise ConversionError("geometry counts changed: %s" % destination)

    seen: set[int] = set()
    for info in check.models_reader.bone_infos:
        if info is None or id(info) in seen:
            continue
        seen.add(id(info))
        stale = [n for n, v in enumerate(info.parents) if int(v) == JWE2_NO_PARENT]
        if stale and not pz2:
            raise ConversionError(
                "kept the JWE2 root sentinel 255 at bone(s) %s, which JWE3 reads "
                "as bone index 255: %s" % (stale, destination)
            )

    for info in check.model_infos:
        if int(info.num_meshes) != 0:
            continue
        if float(info.radius) != 0.0 or float(info.bounds_min.x) != 0.0:
            raise ConversionError(
                "collision-only model kept JWE2's empty-AABB bounds "
                "(radius %s): %s" % (info.radius, destination)
            )

    return {"version": check.context.version, "models": len(check.model_infos),
            "buffers": len(check.buffer_infos), "meshes": len(geometry)}
