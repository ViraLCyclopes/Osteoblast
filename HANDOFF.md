# Osteoblast handoff — 2026-09-26 (animation session)

Read `MEMORY.md` (in the memory folder named by the kit's `CLAUDE.md`) first,
then this. Everything below is measured; where something is unproven it says so.

The previous handoff (mesh/material work, two converter bugs, VLAardvark) is
superseded — its "next task" is done. Its process lessons are repeated at the
bottom because they kept being relevant.

---

## 1. What shipped: PZ animations play in JWE3

**GAME-VERIFIED 2026-09-26.** `aardvark_female@restloop01`, 209 frames, on the
VLAardvark scenery deco: the animal lies down, ears up, snout on the ground,
tail out behind. First Planet Zoo animation ever to run in JWE3.

Route: **PZ segmented codec → decoded samples → JWE3 dtype 0 → resident in the
mod's own Scenery OVL → played by a prefab `Animation` component.** No
motiongraph anywhere.

### PZ animation is NOT ACL — this is a transcode

Measured: **0** ACL tags in all 7 Aardvark bundles, against 2–168 per JWE3
bundle. `manis.xml` gives `!#PC2#` (PZ *and* JWE2) the `CompressedManiData`
struct — Frontier's own segmented quantiser. JWE3 gets `CompressedManiDataPC2`,
an ACL blob. Versions are **PZ 260/276**, **JWE3 262/282** (`version` /
`mani_version`; the old handoff's "260 vs 262" compared `version` only).

The starting position was far better than it looked:

- cobra **round-trips all 7 PZ bundles byte-identically**. The writer was fine.
- `ManisFile.decompress()` decodes **156/156 clips**, zero failures, zero NaNs —
  and it already sets `compression = 0` / `has_list = 0` and fills the sample
  arrays, so a decompressed PZ clip is *already* dtype-0 shaped.
- `ManiInfo` is 288 bytes on PZ, 304 on JWE3, but the generated Python class has
  an **identical attribute set**. The container switch is a context-version
  change plus a fresh `ManisDtypePC2` (the two dtype classes order their bits
  differently — never reuse the old object).
- **No retargeting.** Osteoblast ports the PZ rig verbatim: 143 bones, identical
  names, identical order, and the bind poses are **byte-identical** (0.000000 on
  quats, translations and scales). Track N is the same joint on both sides.

### Why dtype 0 rather than ACL

No ACL blob, no database, no bulk tiers, no limb structure, **no bone-mask
record** — so none of the ACL-side contracts apply. Costs ~7.2x (4.66 MB → 33.7
MB for all 156 clips), which is why the build ships one clip. All 156 convert
and pass every gate; pick with `--clips`.

The Aardvark has `scl_bone_count == 0` on all 156 clips, so the `ShrBones`
phantom-block hazard writes zero bytes — structural, since the schema gates both
scale blocks on `SclBoneCount`.

### Where the code is

- `Osteoblast/core/anim.py` + `Osteoblast/anim.py` (CLI: `inspect` / `run`,
  `--species`, `--clips`, `--sep`, `--drop-floats`).
- `JWE3 Ports/VLAardvark/build_aardvark.py`: `convert_animation()` plus the
  `Animation` component in `visual_prefab()`. Verification runs **before**
  packing and raises.

### The prefab recipe (no motiongraph)

From the shipped JWE2 `MiniExhibitPack` — the only animated-deco precedent. Its
Longisquama ships its **own** dtype-0 bundle in its **own** Scenery OVL with **no
`.ovs.Anim_*` streams** (dtype 0 has no streamed bulk, so it is fully resident):

```lua
Components = {
    ModelSkeleton = { ModelName = '<Asset>' },   -- a skinned mesh needs bones
    Model         = { ModelName = '<Asset>' },
    Animation     = { AnimName  = '<Asset>@<Clip>' },
    Transform     = { },
}
```

- `AnimName` resolves **case-insensitively**: the bundle holds
  `dec_longisquamadeco@idle`, the prefab asks for `DEC_LongisquamaDeco@Idle`.
- The separator is just part of the string. Species use `$`
  (motiongraph-routed); this deco uses `@`. Only prefab and bundle need to agree.
- `target_bone_count` must equal the ms2's bone count.
- Its sibling Compsognathus deco borrows a **vanilla** clip
  (`Compsognathus@StandIdle01`), so both routes work.
- **The loose `.lua` at that mod's root is STALE** — it names `Food_Fish@Loop`
  and never references the deco's own animation. Only the packed `Main.ovl` copy
  has the real wiring. Exactly the packed-vs-loose trap in `CLAUDE.md`.

---

## 2. Three bugs, and why two of them were invisible

In order found. **Only the third was what was actually on screen** — the first
two were real defects that fixed nothing visible.

1. **Block alignment.** `manis.xml` pads a ManiBlock to **8** in the PC2/JWE3
   branch (`uncompressed_pad_PC2 arg="8"`) while the reader hunts the next block
   on a **16**-byte boundary. Measured: 20 of 27 clips exact, then garbage, `eoh`
   64 bytes short, and re-saving inflated the file again. Worked around by
   reusing `manis_uncompress_cmd.py`'s assembler (pad to 8 inside, then to 16
   between blocks) rather than `ManisFile.save()`.

   **No shipped asset can catch this**: `hatcheryexitcamera` is the only vanilla
   JWE3 dtype-0 bundle and both its blocks are already 16-aligned, so arg 8 and
   arg 16 emit an identical file and `vanilla_corpus_check` stays green either
   way. Per `FORMAT_RESEARCH_RULES` that green is not evidence — which is exactly
   why the value survived.

2. **Quaternion hemisphere flips.** `q` and `-q` are the same rotation, so a sign
   flip between consecutive frames is invisible to every offline check, but the
   runtime interpolates the stored quaternions and sends the bone the 360° way
   round. Measured 48 flips across 19 of 143 channels against **0** in the
   working Longisquama clip; the affected bones (`rearHorselink`, `rearLegLwr`,
   `tail1`, `rearToe`, `frontLegLwr`) were exactly the ones visibly spiking.
   Fixed by `unroll_quaternions`, now a gate read back off disk.

   Do **not** also bind-align frame 0: the shipped Longisquama clip has 1 of 18
   channels opposite to bind, so the runtime tolerates it.

3. **`extra_count != float_count` — the one that mangled the model.**
   `extra_count` is **JWE3-only** (`vercond="#PC2#"`), so a PZ source never sets
   it and it defaulted to 0 while 10 float channels were declared. Vanilla rule,
   **215/215** Acro clips: `extra_count == float_count`, dtype 0 and compressed
   alike.

   cobra sizes the scalar section from `float_count`; **the game reads
   `extra_count`**. With 10 declared as 0 the runtime walked the channel-name
   array 40 bytes short and every table after it — `channel_to_bone`,
   `bone_to_channel`, `PosBones`, `OriBones` — shifted. Bones received *other
   bones'* transforms: a rigid but scrambled skeleton, rendering as the mesh torn
   into spikes.

### The lesson worth carrying

**"Correct in Blender, wrong in game" is the signature of a field only one of the
two readers consults.** A Blender playback validates *samples*, not the
container — it correctly ruled out the codec, and then hid bug 3 for three
rounds. When the two disagree, diff the JWE3-only fields first: `extra_count`,
`unk_6/7/8` (ManiInfo), `zero 4` (ManisRoot — 32 bytes on PZ vs 40 on JWE3).

---

## 3. cobra-tools fork changes

Uncommitted at time of writing; the user commits their own work. No Claude
attribution.

- `generated/formats/manis/__init__.py` **and** `source/formats/manis/__init__.py`
  — `ManisFile.save()` now sets `extra_count = float_count`. Nothing ever set it,
  so **every bundle cobra created** carried 0, including
  `plugin/export_manis.py` (it sets `float_count` at line ~315 and stopped).
  Positive test 8 → 0 mismatches; vanilla round trips **identical with and
  without** (verified by stash-and-rerun); corpus gate green.
- `source/formats/manis/bonemask.py` — `build_record()`, see §4.

**`generated/` is what gets imported, not `source/`.** The first version of the
`extra_count` fix went into `source/` and a before/after control showed **zero
effect**. The two copies are not in sync. Always control your edit.

### Still to decide: `uncompressed_pad_PC2` 8 → 16

`manis.xml:451` plus three sites in `generated/formats/manis/structs/ManiBlock.py`.
Left alone because `FORMAT_RESEARCH_RULES` gates schema edits and the corpus
check cannot discriminate. Citation for 16 now exists and is strong:
`manis_uncompress_cmd.py` (game-verified Indoraptor) is effectively 16-aligned,
JWE2's `!#PC2#` branch uses 16, and today's aardvark works with 16-aligned
blocks. Fixing it would let Osteoblast drop its hand-assembly **and** repair
`ManisFile.save()` for the Blender uncompressed exporter, which is the only
remaining half of that bug.

### Not recommended

`Normshort.scale = 16383` (`generated/formats/base/basic.py:259`) against the
game's **16384**. Real — it charges ~1.5 LSB of phantom error to any float
comparison, so compare rotations as integers instead — but it is a shared base
type across many formats and not worth changing for 0.0067°.

---

## 4. Next task: write a JWE3 ACL bundle from scratch

dtype 0 works but is ~7.2x the size and **fully resident** — no LOD streaming,
because the `_L0`/`_L1` bulk tiers only exist for database-backed ACL. A deco
with many clips would sit in memory permanently. Compressed is what vanilla
ships and what every future custom-rig port wants.

**The last structural blocker was closed this session.** Everything needed now
exists:

| piece | status |
|---|---|
| `acl.encode_tracks(values, track_type, sample_rate, bind, wrap)` | rig-agnostic, takes **raw samples** |
| `manis_database_cmd.build_database(...)` | needs only `.track_type` / `.values` / `.sample_rate` per stream plus `headers[i]['wrap_optimized']` — all synthesisable |
| `bin/jwe3_acl_encode.exe`, `bin/jwe3_acl_database.exe` | present |
| `bindpose.read_ms2_bind` / `bind_bytes` / `write_jbind` / `clip_defaults` | present |
| **`bonemask.build_record(num_tracks, bones)`** | **NEW — see below** |
| limb structure | **skip it**: `has_list = 1` means no limb structure, vanilla-attested by 17 shipped Acro clips |
| buffer assembly | written for dtype 0 in `core/anim.py`, carries over |

### `bonemask.build_record` — the gap that was closed

The module could previously only *find* and *edit* a record. Layout, measured:

```
0x00  mask, ceil(num_tracks/64) qwords, bit n = bone n
      zero-filled from the end of the mask up to 0x40
0x40  uint32 num_tracks
0x44  uint32 1
      total 0x48, FIXED whatever the mask width
```

**Vanilla-verified: 208/208 Acrocanthosaurus records (num_tracks 170 and 172,
both 0x48 and 0x50 blob gaps) rebuild BYTE-IDENTICALLY from just
`(num_tracks, posed bones)`.** The 0x48 vs 0x50 distance to the blob is
alignment padding *after* the record, not part of it.

Locate records with `expect_pop = num_animated_rotation + num_constant_rotation`
from `acl_patch.parse_transform_layout`. **Without `expect_pop` you get false
hits** — two clips reported the same offset during this work and sent the
investigation sideways.

A sub-track stored without its mask bit set is **inert in game**. Storing more
than vanilla is otherwise harmless (game-verified 2026-09-02), so for a
from-scratch clip set the bits for every bone you actually animate.

### Suggested build order

1. Synthesise `streams` (simple objects with `track_type` / `values` /
   `sample_rate`) and `headers` (`{'wrap_optimized': bool}`) from the samples
   `core/anim.py` already produces.
2. `build_database(...)` → bound blobs, database bytes, low + medium bulk.
3. Assemble: `preamble + buffer0 (ManiInfo + database) + buffer1 (names) +
   buffer2 (blocks) + low bulk + medium bulk`. `manis_database_cmd.py`'s
   docstring gives the exact layout, and `MANI.py` splits it back into the STATIC
   entry plus `_L0` / `_L1`.
4. ManiInfo: `compression = 1`, `has_list = 1`, and **`extra_count = float_count`**.
5. Emit the bone-mask record per clip with `build_record`.
6. **Write the gates before the first game test.** This session burned three
   in-game round trips on defects that were all measurable offline.

### Gates that actually discriminate

- `eoh == file size`
- every block's length equals the computed layout (`expected_block_size` in
  `core/anim.py`) — a clean parse is NOT a gate, cobra parsed the desynchronised
  align-8 output happily
- `extra_count == float_count`
- **0** quaternion hemisphere flips, read back off disk
- positions and float channels exact; rotations compared as **integers** (the
  16384-vs-16383 scale difference otherwise charges you ~1.5 LSB)
- decode the written ACL back and compare samples against the input
- diff the whole extracted OVL — 1 of 462 files changed is what once ruled an
  edit out of an unrelated bug report

Two gates of my own were false positives this session, both caught by measuring
instead of believing:

- "clips with the same (frames, pos, ori, scl, floats) must have equal block
  size" is **wrong** — `bone_to_channel` is one byte per bone in `min..max`, so
  two clips animating 8 bones each differ by 152 bytes when one spans 105 bones
  and the other 29. Compute the length instead.
- the rotation-error gate, which was measuring cobra's `Normshort` scale rather
  than our output.

### Open questions for the ACL path

- **Does a mod's Scenery OVL grow `.ovs.Anim_L0`/`_L1` streams automatically?**
  dtype 0 needed none. `MANI.py` splits by stream name — an empty name makes
  everything resident. Untested for a database-backed bundle in a mod OVL.
- `manis_database_cmd.py` gets samples by **decoding ACL blobs already present**
  (line ~641), so it cannot be pointed at a dtype-0 or PZ bundle as-is. The
  sample source needs to be pluggable; that is the main refactor.
- `--precision 0.0001` matched vanilla sub-track counts on Acro. Unknown whether
  that transfers to a 143-bone foreign rig.
- `export_splice.py` already does ACL re-encode + splice + mask bits +
  `grow_channels`, all game-verified — but assumes a template bundle. Worth
  checking whether `track_growth` can carry a vanilla bundle to 143 foreign bone
  names before writing a new assembler; it might be nearly free.

---

## 5. Process lessons

**Check the screenshot's timestamp against the install and the game's start
time, every time.** Two of this session's "still broken" reports were shots taken
*before* the build landed — once by 21 seconds. `Get-Process JWE3 | StartTime`
beats guessing. The `jwe3-bridge` MCP can capture the live window directly, which
removes the ambiguity entirely.

**Diff against a working artifact immediately.** The Longisquama deco answered
"how does a mod ship its own animation", "what dtype", "what prefab components",
"does it need Anim streams" and "is the loop seam clean" — and the vanilla Acro
bundles gave `extra_count == float_count` in one query. Both beat theorising.

**Verify the measurement apparatus.** Three separate checks produced false
positives here (block-size gate, rotation-error gate, `find_mask` without
`expect_pop`), and one script printed a hardcoded conclusion that contradicted
its own number. Before reporting a failure, control it: stash the change and
re-run.

**`bash-heredoc-backslashes` is still real.** Use Write/Edit for anything
containing a backslash.
