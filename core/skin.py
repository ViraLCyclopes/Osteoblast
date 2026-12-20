"""Checks shared by the two Planet Zoo mesh layouts."""
import hashlib

import numpy as np


def check_skin(info):
    """The engine only evaluates the leading bone_index bones for a LOD."""
    for level, lod in enumerate(info.model.lods):
        limit = int(lod.bone_index)
        for obj in info.model.objects[lod.first_object_index:lod.last_object_index]:
            mesh = obj.mesh
            weights = np.asarray(mesh.bone_weights)
            ids = np.asarray(mesh.bone_indices)[weights > 0]
            if not np.isfinite(weights).all():
                raise ValueError(f"{info.name} LOD {level}: non-finite skin weight")
            if ids.size and (ids.min() < 0 or ids.max() >= limit or
                             ids.max() >= len(info.bone_info.bones)):
                raise ValueError(f"{info.name} LOD {level}: bones {ids.min()}..{ids.max()} "
                                 f"outside the LOD bone limit {limit}")


def signature(model):
    """Compare decoded PZ2 assets before and after changing the container."""
    result = []
    for info in model.model_infos:
        rig = info.bone_info
        result.append((tuple(b.name for b in rig.bones), tuple(rig.parents),
                       tuple(np.asarray(m.data).tobytes() for m in rig.inverse_bind_matrices)))
        for wrapper in info.model.meshes:
            mesh = wrapper.mesh
            for field in ("vertices", "uvs", "normals", "tangents", "tri_indices",
                          "bone_indices", "bone_weights"):
                values = np.asarray(getattr(mesh, field))
                result.append((field, values.shape, hashlib.sha256(values.tobytes()).digest()))
            result.append(tuple((t.material_index, t.shell_index, t.shell_count)
                                for t in mesh.tri_chunks))
    return result
