"""PZ1 exhibit clips on their original skeleton, using JWE3 resident keys."""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import anim
from .convert import TARGET_GAME, _ms2_class


def quat_to_matrix(q: np.ndarray) -> np.ndarray:
    q = np.asarray(q, float)
    q = q / np.linalg.norm(q, axis=-1, keepdims=True)
    x, y, z, w = (q[..., i] for i in range(4))
    return np.stack([
        np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], -1),
        np.stack([2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], -1),
        np.stack([2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)], -1),
    ], -2)


def matrix_to_quat(m: np.ndarray) -> np.ndarray:
    """Rotation matrices (..., 3, 3) -> XYZW, from the largest of the four squares."""
    m = np.asarray(m, float)
    t = np.trace(m, axis1=-2, axis2=-1)
    squares = np.stack([1 + 2 * m[..., 0, 0] - t, 1 + 2 * m[..., 1, 1] - t,
                        1 + 2 * m[..., 2, 2] - t, 1 + t], -1)
    a, b, c = m[..., 2, 1], m[..., 0, 2], m[..., 1, 0]
    d, e, f = m[..., 1, 2], m[..., 2, 0], m[..., 0, 1]
    rows = np.stack([
        np.stack([squares[..., 0], c + f, b + e, a - d], -1),
        np.stack([c + f, squares[..., 1], a + d, b - e], -1),
        np.stack([b + e, a + d, squares[..., 2], c - f], -1),
        np.stack([a - d, b - e, c - f, squares[..., 3]], -1),
    ], -2)
    pick = np.argmax(squares, -1)
    q = np.take_along_axis(rows, pick[..., None, None], -2)[..., 0, :]
    return q / np.linalg.norm(q, axis=-1, keepdims=True)


@dataclass
class Rig:
    names: list[str]
    parents: list[int]          # -1 = no parent
    local: np.ndarray           # (bones, 4, 4) rest pose, relative to the parent
    world: np.ndarray           # (bones, 4, 4) rest pose

    def index(self, name: str) -> int:
        return self.names.index(name)


def to_world(parents: list[int], local: np.ndarray) -> np.ndarray:
    """(..., bones, 4, 4) relative -> world.  Parents always precede children."""
    world = np.array(local, float)
    for i, parent in enumerate(parents):
        if parent >= i:
            raise ValueError(f"bone {i} comes before its parent {parent}")
        if parent >= 0:
            world[..., i, :, :] = world[..., parent, :, :] @ local[..., i, :, :]
    return world


def to_local(parents: list[int], world: np.ndarray) -> np.ndarray:
    local = np.array(world, float)
    for i, parent in enumerate(parents):
        if parent >= 0:
            local[..., i, :, :] = np.linalg.inv(world[..., parent, :, :]) @ world[..., i, :, :]
    return local


def load_rig(ms2: Path, model: str | None, cobra_dir: str) -> Rig:
    """`model` picks one of several in the file (Planet Zoo ships posed copies)."""
    source = _ms2_class(cobra_dir)()
    source.load(str(ms2), read_bytes=True)
    matches = [i for i in source.model_infos if model in (None, i.name)]
    if len(matches) != 1:
        raise ValueError("Select one rig with --source-model from " +
                         ", ".join(i.name for i in source.model_infos))
    info = matches[0].bone_info
    names = [bone.name for bone in info.bones]
    sentinel = 255 if source.context.version < 53 else 65535
    parents = [-1 if int(p) == sentinel else int(p) for p in info.parents]
    local = np.tile(np.eye(4), (len(names), 1, 1))
    for i, bone in enumerate(info.bones):
        local[i, :3, :3] = quat_to_matrix([bone.rot.x, bone.rot.y, bone.rot.z, bone.rot.w])
        local[i, :3, 3] = bone.loc.x, bone.loc.y, bone.loc.z
    return Rig(names, parents, local, to_world(parents, local))


@dataclass
class Clip:
    name: str
    duration: float
    world: np.ndarray           # (frames, bones, 4, 4) on the rig it was loaded for


def load_banis(path: Path, rig: Rig) -> dict[str, Clip]:
    """PZ1 .banis: each key is a world-space change applied to the rest pose.

    Source: cobra plugin/import_banis.py:animate_core, mode 5 (version < 7).
    """
    from generated.formats.bani import BanisFile

    banis = BanisFile()
    banis.load(str(path))
    if banis.context.version >= 7:
        raise ValueError(f"{path.name}: banis v{banis.context.version} is not the PZ1 layout")
    clips = {}
    for anim in banis.anims:
        quats = np.asarray(anim.quats, float)           # WXYZ
        if quats.shape[1] != len(rig.names):
            raise ValueError(f"{anim.name}: {quats.shape[1]} bones, rig has {len(rig.names)}")
        keys = np.tile(np.eye(4), (*quats.shape[:2], 1, 1))
        keys[..., :3, :3] = quat_to_matrix(quats[..., [1, 2, 3, 0]])
        keys[..., :3, 3] = anim.locs
        clips[str(anim.name)] = Clip(str(anim.name), float(anim.data.animation_length),
                                     keys @ rig.world[None])
    return clips


STILL_POS, STILL_ORI = 5e-5, 2e-4


def channels(local: np.ndarray, rig: Rig):
    """(position tracks, rotation tracks, samples) - only bones that leave rest.

    A bone with no channel sits at the model's own rest pose.
    """
    frames = local.shape[0]
    samples = np.zeros((frames, len(rig.names), 10), np.float32)
    samples[..., 7:10] = 1
    samples[..., 4:7] = local[..., :3, 3]
    ori = matrix_to_quat(local[..., :3, :3]).astype(np.float32)
    anim.unroll_quaternions(ori)
    samples[..., 0:4] = ori
    rest = matrix_to_quat(rig.local[:, :3, :3])
    off = np.minimum(np.abs(ori - rest).max(-1), np.abs(ori + rest).max(-1)).max(0)
    moved = np.abs(local[..., :3, 3] - rig.local[:, :3, 3]).max((0, -1))
    return (np.flatnonzero(moved > STILL_POS), np.flatnonzero(off > STILL_ORI), samples)


def write(cobra_dir: str, destination: Path, rig: Rig, clips: list[tuple[str, float, np.ndarray]]) -> dict[str, np.ndarray]:
    """clips: (full clip name, seconds, world matrices).  Returns name -> samples written."""
    ManisFile, types, as_bytes, build_block = anim._cobra_imports(cobra_dir)
    from generated.formats.manis.structs.ManiBlock import ManiBlock
    from generated.formats.manis.versions import set_game
    from generated.formats.base.basic import Ubyte

    manis = ManisFile()
    set_game(manis, TARGET_GAME)
    set_game(manis.context, TARGET_GAME)
    if (manis.context.version, manis.context.mani_version) != anim.JWE3_VERSION:
        raise RuntimeError("cobra did not select the JWE3 manis version")
    manis.mani_count = len(clips)
    manis.reset_field("mani_infos")
    manis.reset_field("keys_buffer")
    manis.context.bones_lut = {name: i for i, name in enumerate(rig.names)}
    manis.stream = ""
    written: list[np.ndarray] = []
    for info, (name, seconds, world) in zip(manis.mani_infos, clips):
        pos, ori, samples = channels(to_local(rig.parents, world), rig)
        written.append(samples)
        info.name = name
        info.frame_count = len(samples)
        info.duration = seconds
        info.target_bone_count = len(rig.names)
        dtype = types["ManisDtypePC2"](manis.context, 0, None)
        for field, value in anim.DTYPE0_BITS.items():
            setattr(dtype, field, value)
        info.dtype = dtype
        info.float_count = info.extra_count = 0
        for kind, tracks in (("pos", pos), ("ori", ori), ("scl", ())):
            for suffix in ("", "_repeat", "_related"):
                setattr(info, f"{kind}_bone_count{suffix}", len(tracks))
        info.keys = ManiBlock(manis.context, info, Ubyte)
        info.keys.pos_bones_names[:] = [rig.names[i] for i in pos]
        info.keys.ori_bones_names[:] = [rig.names[i] for i in ori]
        root = "def_c_root_joint"
        for kind, tracks in (("pos", pos), ("ori", ori)):
            names = [rig.names[i] for i in tracks]
            setattr(info, f"root_{kind}_bone", names.index(root) if root in names else 255)
        info.keys.pos_bones[:] = samples[:, pos, 4:7]
        info.keys.ori_bones[:] = samples[:, ori, 0:4]

    # save() fills in the name buffer, the channel tables and the header sizes;
    # its key buffer is mis-padded for JWE3, so the blocks are written again.
    destination.parent.mkdir(parents=True, exist_ok=True)
    scratch = destination.with_suffix(".savetmp")
    manis.save(str(scratch))
    scratch.unlink()
    head = struct.pack("<HHI", *anim.JWE3_VERSION, len(clips)) + b"\0"
    head += b"".join(as_bytes(str(name)) for name in manis.names) + as_bytes(manis.header)
    infos = b"".join(as_bytes(info) for info in manis.mani_infos)
    if len(infos) != len(clips) * anim.MANI_INFO_SIZE:
        raise RuntimeError("ManiInfo size is not JWE3's")
    lookup = {str(n): i for i, n in enumerate(manis.name_buffer.target_names)}
    blocks = bytearray()
    for info, samples in zip(manis.mani_infos, written):
        blocks += bytes(anim._pad_to(len(blocks), 16))
        blocks += build_block(info, info.keys, lookup, samples, None)
    blocks += bytes(anim._pad_to(len(blocks), 16))
    destination.write_bytes(head + infos + as_bytes(manis.name_buffer) + bytes(blocks))

    problems = anim.verify(cobra_dir, None, str(destination),
                                 [(samples, None) for samples in written])
    if problems:
        raise RuntimeError(f"{destination.name}: " + "; ".join(problems))
    return {name: samples for (name, _, _), samples in zip(clips, written)}


def transcode(cobra_dir, source, ms2, destination, species, model=None, keep=None):
    rig = load_rig(Path(ms2), model, cobra_dir)
    found = load_banis(Path(source), rig)
    wanted = set(keep or ())
    clips = [(anim.rename_clip(name, species), clip.duration, clip.world)
             for name, clip in found.items()
             if not wanted or anim.clip_stem(name) in wanted]
    if not clips:
        raise ValueError("No matching exhibit clips")
    if Path(destination).suffix.lower() != ".manis":
        raise ValueError("Choose a .manis output file")
    write(cobra_dir, Path(destination), rig, clips)
    return len(clips)
