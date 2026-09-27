# Osteoblast handoff — 2026-09-26 (animation session, ACL)

Read `MEMORY.md` (in the memory folder named by the kit's `CLAUDE.md`) first,
then this. Everything below is measured; where something is unproven it says so.

The previous handoff (mesh/material work, two converter bugs, VLAardvark) is
superseded — its "next task" is done. Its process lessons are repeated at the
bottom because they kept being relevant.

**Where this stands.** §1 is game-verified: a PZ clip plays in JWE3 as dtype 0.
§4 is now game-verified too — a from-scratch ACL bundle plays on the same deco,
**but only self-contained**; the database-backed form aborts the game. That
asymmetry is the main thing to carry forward.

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
- `source/formats/manis/bonemask.py` — `build_record()`, then this session
  `build_container()` / `find_container()` / `read_container()`, see §4. Pure
  additions; nothing that reads a file changed.
- `tests/test_manis_bonemask.py` — NEW. The 0x80 container model, 1042 shipped
  clips byte-identical. 215 tests.
- `tests/test_manis_compressed_write.py` — NEW. `ManisFile.save()` reproduces a
  compressed bundle's keys region unless the last clip has a limb structure.
  56 pass, 37 skip (the has_list-3 bundles, by design).

`vanilla_corpus_check.py` after these: matched 6, drifted 0, failed 0.

`bonemask.py` exists only under `source/` — unlike `manis/__init__.py` and
`manis/acl.py`, which are duplicated. Check before you edit:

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

## 4. What shipped: ACL bundles written from scratch

**GAME-VERIFIED 2026-09-26.** A from-scratch JWE3 ACL bundle plays on the
VLAardvark scenery deco. No vanilla donor anywhere in the pipeline.

### It was our writer, not the loader — four invented fields

The database-backed form aborted the game with **0xFDEAD** on this deco, and the
first explanation written down was "the scenery loader cannot mount the anim
streams". That was wrong, and two of the things offered as evidence were not
evidence at all:

- *"No Scenery OVL ships Anim streams"* is **vacuous**: vanilla JWE3 ships no
  animated scenery, so the census could not discriminate either way.
- *Lowercase `anim_l0` vs vanilla `Anim_L0`* is **not** a fault: 139 shipped
  scenery OVLs from working mods carry lowercase `models_l0`, and 392 vanilla
  scenery OVLs stream `Models_L0`.

And the inference was wrong-headed regardless: `VLAnimatedDinosaurDecos` is a
scenery mod that plays **vanilla dinosaur clips**, which are database-backed. It
ships no manis and no streams of its own - the bulk lives in the dinosaur's OVL,
which mounts its own. So a scenery prefab plainly *can* play a database-backed
clip.

**The gate that found the real problem**: `write_bundle` must reproduce
`manis_database_cmd.py` **byte for byte** on the same input. That script is
game-verified but it SPLICES - preamble, ManiInfo array and database position all
come from the original - so everything it does not touch is preserved for free. A
from-scratch writer invents those, and every invented value is a place to
silently disagree with the game. It found four, and **no other check could see
any of them** - every offline gate passed, the bundle round-tripped through the
packer byte-identically, and the samples decoded back correctly:

| field | we wrote | the source had |
|---|---|---|
| dtype `unk` | forced 0 | 1, on 15 of 17 clips |
| container flag (0x7C) | forced 1 | 0, on 5 of 17 clips |
| `sample_rate` | recomputed `(n-1)/duration` | a fixed 30.00029945373535 |
| `wrap_optimized` | hardcoded False | per clip — and the SCALAR blob keeps its own, independent of the transform's |

One rule: **carry what the source has, invent only what it does not.**
`write_bundle` now takes `rates` / `flags` / `wraps`, and `set_acl_dtype` only
touches `compression` and `has_list`. Regression:
`tests/test_manis_acl_writer_matches_known_good.py`.

### The four fixes do NOT explain the crash

Rebuilding the database-backed aardvark with all four fixes in place produces a
file **byte-identical** to the one that aborted. They are no-ops on the
PZ -> JWE3 path: the PZ source's dtype already has `unk = 0`, and there is no
source ACL blob to carry a rate, a flag or a wrap flag from, so every one of them
falls back to the same invented value as before.

So the four defects were real, and they were found by the right method, but
**none of them caused the 0xFDEAD**. That cause is still unknown. The fixes
matter for the JWE3 -> JWE3 rebuild path, where a source's values exist to carry.

Do not read "four bugs fixed" as "the crash is explained" - retesting the
database form would abort again on the same bytes.

### The form is chosen by ENTITY CLASS — and vanilla ships both

| class | form | evidence |
|---|---|---|
| **dinosaur** | database-backed, bulk in `.ovs.anim_l0`/`_l1` | 977/977 vanilla clips; self-contained **crashes on spawn** (`manis_database_cmd.py`, controlled) |
| **animated building / placeable** | **self-contained**, bulk inline | 12/12 vanilla clips across 4 bundles; database-backed **aborts 0xFDEAD** (4 controlled builds) |

Vanilla's feeders and food items are the precedent for anything that is not a
dinosaur. Measured on `FEE_Feeder`, `FEE_Feeder_Classic`, `Food_Fish_01`,
`Food_Carnivore_01`, `Food_Herbivore_01`, `LAG_MarineFeeder`:

    dtype (compression, has_list)  = (1, 1)   the uint 48
    has_database                   = False    SELF-CONTAINED
    compressed_database            = absent
    stream-name field              = ''       EMPTY
    .ovs.Anim_*                    = none     only Models_L0/L1

**That is field-for-field what this mod ships.** A scenery deco with
self-contained clips IS the vanilla pattern, and the 0xFDEAD is fully explained:
it was the dinosaur pattern applied to a non-dinosaur, which vanilla never does.

So `write_bundle(database=True)` is for a dinosaur target — the Blender exporter,
a species port — and `database=False` for anything placeable.

**A correction worth carrying.** An earlier version of this section called the
self-contained build "unprecedented", on a census that found 0 of 977 vanilla
clips self-contained, and two in-game crashes were spent chasing the
database-backed form. **That census sampled `Dinosaurs/` only**; `Content0/Buildings/`
holds the entire precedent and was never looked at. When a census says a
configuration never ships, check the sample covers the class of thing being built.

Feeders differ from this deco harmlessly: `$` rather than `@` as separator, and
they carry a `.motiongraph`. This deco follows JWE2's MiniExhibitPack instead —
`@`, plain `Animation` component, no motiongraph — and that is game-verified.

### How to build it

    python anim.py run <folder-or-manis> -o <out> --species vlaardvark         --clips restloop01 --ms2 <converted JWE3 models.ms2>

or, in VLAardvark, `python build_aardvark.py --acl --install`. `--acl-database`
selects the dinosaur form; without it you get the self-contained one, which is
what scenery needs.

`--ms2` supplies the bind pose ACL uses as its per-track defaults, so it must be
the rig the clips were authored on.

### The database form, for when the target IS a dinosaur

`core/acl.py` also writes the database-backed layout with no vanilla donor.

    python anim.py run <folder-or-manis> -o <out> --species vlaardvark \
        --clips restloop01 --drop-floats --ms2 <converted JWE3 models.ms2>

`--ms2` is the switch: without it the game-verified dtype-0 path runs, with it
the ACL one. The `.ms2` supplies the bind pose ACL uses as its per-track
defaults, so it must be the rig the clips were authored on.

### What it costs, measured

Aardvark `restloop01`, 209 frames, 143 bones:

| | dtype 0 | ACL |
|---|---|---|
| bundle | 603,667 B | **40,579 B** (14.9x smaller) |
| of which streamable bulk | 0 | 17,482 B (`_L0` 9,810 + `_L1` 7,672) |
| worst rotation error | 0.0067° | 0.2297° |
| worst translation error | 0 (exact) | 0.008362 |

**The LOD streams are real, and automatic** — this was the open question. Packing
the staged folder with `ovl_tool_cmd.py new` produces `Test.ovs.anim_l0` and
`Test.ovs.anim_l1` beside the OVL; the dtype-0 pack of the same clip produces
neither and carries all 604 KB resident. Nothing in the bundle asks for this:
`MANI.py` takes the stream base from the bundle's own stream-name field, which a
from-scratch file leaves empty, and falls back to `Anim`.

Round trip through the real packer: `Validating`, `Collecting` and `Extracting`
all succeed, and the extracted bundle is byte-identical to the input except that
the packer fills that stream-name field in with `Anim_L0` — 7 bytes. Every gate
passes again on the extracted copy.

### Three things §4's old plan did not have

1. **`bonemask.build_record` is 0x48 of an 0x80 struct.** The region between a
   block's channel tables and its ACL blob holds THREE masks, not one:

   ```
   0x00  0x18 zero bytes (three qwords the runtime fills at load)
   0x18  translation mask, ceil(num_tracks/64) qwords, zero-filled to 0x20
   0x38  rotation mask     <- the only part build_record covers
   0x58  scale mask
   0x78  uint32 num_tracks
   0x7C  uint32 flag
   ```

   at **align8** after the channel tables, with the blob at **align16** after it
   — which is why the container-to-blob gap is always 0x80 or 0x88 and never
   anything else.

   A writer using `build_record` alone emits no translation mask, so every
   bone's translation is stored in the blob and masked off: a valid file, every
   offline check green, nothing moves in game. Exactly the half-change the
   rotation mask cost eight sessions to find.

   **`bonemask.build_container(num_tracks, rotation, translation, scale, flag)`
   is new, and rebuilds 1042 shipped clips BYTE-IDENTICALLY** across 53 bundles
   and rigs of 142, 170, 172, 175, 206 and 212 bones. `find_container` and
   `read_container` go with it. Regression: `tests/test_manis_bonemask.py`.

   The `flag` is the one field nothing explains. 592 of 605 base-game clips
   carry 1; `baryonyx$partial_mouth01` carries 0 where `dimetrodon$partial_mouth01`
   — same role, same shape — carries 1, so it is not a function of the clip. We
   write 1. Every clip that poses no bone at all is among the zeros, and a
   from-scratch clip never is.

2. **`ManisFile.save()` DOES write a compressed bundle.** `splice.py` says
   re-serialising drops the database, the inter-block data and the bulk, and
   every ACL tool here splices bytes because of it. Two thirds of that is now out
   of date: `CompressedHeaderReader` keeps the database blob verbatim and
   `KeysReader` keeps `inter_block_data`.

   Re-measured over 46 shipped bundles: `save()` reproduces the whole keys region
   byte-identically **unless the last clip carries a limb structure**, where the
   output is a strict prefix ending at `eoh` — those bytes sit past where the
   reader stops and are never read. `has_list = 1` has no limb structure, so the
   limitation cannot bite. Regression: `tests/test_manis_compressed_write.py`.

   So this path does NOT hand-assemble, unlike `core/anim.py`. Only the bulk
   tiers are appended by hand.

3. **An unanimated sub-track must be NaN, not identity.** `core/anim.py`'s
   `decode_bundle` fills tracks no channel writes with an identity quaternion and
   unit scale, because dtype 0 has to write a key for every track. Handing that
   to ACL stores 143 bones of identity rotation and flattens the skeleton.
   `clip_defaults` reads all-NaN as "vanilla stripped this", so `acl.track_samples`
   writes NaN and the runtime substitutes the bone's bind pose, as it does for
   vanilla. The Aardvark animates all 143 bones and so does not exercise this at
   all; `test_unanimated_subtracks_are_stripped_and_unmasked` does.

### The gates, and the one that was a false positive

In `core/acl.py:verify`. A clean parse is not among them — cobra parses a
desynchronised bundle happily, and `KeysReader` logs and *swallows* its own
failures, so `ManisFile.load()` comes back clean on a broken chain.

- every ManiBlock parses (`count_parsed_maniblocks`, not `load()`)
- the database header is readable and the bulk **hash-matches** it — ACL's
  `database_context::initialize` does not validate this, it crashes later
- name-buffer hashes pair with their names
- every transform clip has `has_database = 1` and `trivial_defaults = 0`
- `extra_count == float_count`, dtype `compression/has_list == 1/1`
- **each container's three masks equal what the blob actually stores** — this is
  the gate that catches the missing-translation-mask class of bug
- sub-tracks we meant to strip came back stripped, and vice versa
- rotations within 0.5°, translations within 0.01, decoded back off disk

**The hemisphere-flip gate carried over from dtype 0 was a false positive and
fired on the first run.** ACL's rotation formats drop W and reconstruct it
non-negative, so the decoded sign is the codec's, not ours: shipped clips carry
**962 such "flips" across 213 Acrocanthosaurus clips** against 8 negative-w
samples in total. It now measures the samples handed to the *encoder*, which is
the part that is ours; the angular-error gate compares `|dot|` and is sign-blind
by construction.

### The scale mask is keyed differently, and that was found the hard way

Rotation and translation masks carry what the ACL blob STORES. **Scale carries
what the ManiInfo's `scl_channel_to_bone` DECLARES**, even where ACL then strips
every one of them. Measured 1137/1137 across Acrocanthosaurus, Baryonyx,
Dimetrodon, Spinosaurus, Deinosuchus and the SarcoViral mod, with zero
exceptions, and rotation is the control: it disagrees with the declared set on
1133 of those and follows the blob every time.

Nothing on a scale-free rig can tell the two rules apart, which is why the first
1042 clips measured said nothing about it - Acro and friends have
`has_scale == False` everywhere. **Deinosuchus is the only rig here that carries
scale**, and the first version of this writer derived all three masks from the
blob, so it would have written an empty scale mask on any rig that has one.

Two consequences worth carrying:

- `bonemask.build_record` does not merely omit the translation mask that sits
  before it - on a scale rig it **CLEARS the scale mask**, because it zero-fills
  from the rotation mask to the count pair and 0x58 is in the way. Splicing its
  0x48 bytes over a Deinosuchus container silently disables every scaled bone.
  Use `acl_writer.container_masks` / `bonemask.build_container`.
- This is the AUTHORING convention, verified. Whether the runtime honours the
  scale mask is **untested**: Deinosuchus does not scale bones in game because
  its prefab does not enable `BoneScaling`, so the engine never reads the field
  on the one rig that populates it.

### Where the code lives

The writer is **in cobra-tools**, not Osteoblast:
`source/formats/manis/acl_writer.py` holds the block geometry, the container, the
buffer assembly and the gates, and takes raw samples - it does not care whether
they came from PZ's segmented quantiser, from `acl.decode_file`, or from Blender.
That matters for `plugin/export_manis.py`, which can only write dtype 0 today and
whose gap `bonemask.sync_file` already documents, and for any future Cobra game.

`Osteoblast/core/acl.py` is only the Planet Zoo half: the 260/276 version check,
clip selection, renaming, and `drop_floats`.

## 4b. The Aardvark is now a fur-bearing, dinosaur-staged deco

Shipped after §4, on the same branch. Two changes: the asset OVL moved to
`Dinosaurs/Land/Aardvark/Female/` (which is how every working animated mod stages
it, and how later PZ ports will be), and the PZ fur is **rendered** instead of
dropped. Neither is game-verified yet — the in-game test is the user's to run.

### JWE3 draws one material per mesh; PZ shares a mesh between two

Vanilla Pyroraptor is 20 meshes / 4 materials / 20 objects with **zero** meshes
carrying more than one material. The PZ Aardvark is 15 / 5 / 17 — meshes 1 and 4
each carry `Fur` AND `Fur_Shell`, and the surplus objects *are* that sharing.
`core/pz.deshare_meshes` gives every object its own slot. Blender cannot express
the shared form either (its exporter reads `b_me.materials[0]` and never iterates
slots), so this is the only representable shape, not a workaround.

### A fur shell is THREE replicated meshes — and the fields are on TriChunk

Measured on Pyroraptor_Female and Therizinosaurus_Female:

| material | `shell_index` / `shell_count` |
| --- | --- |
| `_Fur`, `_Feathers`, `_Fur_Fin` | 0 / 0 |
| `_Fur_Shell` | **three meshes**: 0/3, 1/3, 2/3 |

Same geometry, same chunk count, only the index differs. Both species' shell FGMs
set `pDinosaurFur_OverrideShellCount = -1` — "use the mesh's count" — so **the
layer count is geometry**, and the shader gets its displacement from
`shell_index / shell_count`. One mesh at 0/1 renders a single layer flat against
the skin: fur with no volume. `core/pz.replicate_shells` triples each shell object
and recomputes the LOD object ranges, because a LOD is a contiguous *range* of
objects.

**These two fields do not exist on a `ChunkedMesh`.** `ms2.xml:632-633` declares
them on `TriChunk`; `ChunkedMesh.tris`'s setter copies a runtime attribute onto
every chunk on the way in. A probe reading `mesh.shell_count` off a reloaded mesh
gets the default and can never disagree with anything — which is exactly how this
was first "measured" as 0 and ruled correct while the output carried 1 everywhere.
`ChunkedMesh.read_verts` hardcodes `fur_length = 0.0` the same way.

Do **not** feed the layer count into `_rechunk`: it reads `shell_count > 1` to pick
cobra's 8-triangle shell chunks over 60, and vanilla's own shells measure mean
60.5 / max 64 per chunk. The 8 is a Blender-exporter heuristic ("to avoid
flickering") that vanilla contradicts.

### Cross-OVL texture references DO resolve, when the package is declared

The general rule is that textures do not resolve across OVL boundaries — but a
DECLARED asset package is the exception. Vanilla `pyroraptor_fur_shell.fgm` carries
`UnknownHash_1235537169.tex`, and `djb2("shell.pshellmap") == 1235537169`: it
resolves a texture living in `DinosaurFur.ovl`. So the three fur FGMs keep
`shell.pshellmap` and `fin.pfinalphatexture` pointing into that package and reuse
JWE3's own cards, rather than shipping converted PZ ones. Round-tripping our packed
OVL brings both back as those same hashes, which is as close to proof as offline
gets.

`materials.write_fur_fgm` therefore has a *keep* list, and — unlike `write_fgm` —
it needs a required-slot guard more, not less: in the DinosaurFur templates the
base slots are `FgmDtype.RGBA` **constants** with no dependency, so an unmappable
PZ slot leaves the template's flat grey rather than a dangling pointer. Nothing is
missing from the OVL and nothing is logged; the fur just ships grey.

### The prefab base: one prefab doing two jobs must root on `BaseSimpleScenery`

VLAD **splits** the roles — `VLAD_AcrocanthosaurusFemale` is `BaseSimpleScenery`
with `AssetPackages` + `HitcheckModel` Properties and is the placeable one;
`..._Visual` is `BLDG_StaticModel` with the component stack and no HitcheckModel,
reached through VLAD's own `VLAD_DinoSkinController.VisualPrefab`. Copying the
visual's base onto a single placeable prefab while keeping an untyped
`HitcheckModel` Property is the combination the game rejected with `Error
compiling prefab`, and it shipped to the live install for several hours before the
review caught it. `BaseSimpleScenery` declares both Properties; the packages go in
the `AssetPackages` **Property**, which is game-verified for this mod.

The CLAUDE.md note that a non-dinosaur base must list `LandDinosaurCommon` /
`SwatchLibrary` / `DinosaurFur` itself is about WHICH packages are needed, not
about the mechanism that loads them.

### Two offline gates worth keeping

- **Every material the `.ms2` names must have a matching packed FGM entry.** The
  existing census only proved the reverse — that each FGM we *meant* to ship
  landed. A name the model asks for and the OVL lacks resolves to nothing
  silently, the same class as a wrong `ModelName`. Two materials were in that
  state (PZ's capitalisation against lowercase packed entries) the moment the fur
  stopped being dropped.
- **Print the de-share and shell-layer counts.** Both passes are silent when they
  *don't* run — the OVL saves and collects either way.

### Fur status, and where the open work is

Game-verified since: placement, animation, the fur BODY with correct colour and
directional shading, the shell layered three deep as vanilla, vanilla texture
structure, and Blender import on 4.5 and 5.2.

Still open: the **fin cards** render coloured and cut out but read as a ring of
flat quads round the limbs. The state, the full card/tiling matrix and the four
questions to put to the shader are in
**`JWE3 Ports/VLAardvark/FIN_HANDOFF.md`** - read that before touching fur again.
Short version: tuning has hit diminishing returns and the next step is
disassembling `DinosaurFur_Vanilla_Fin`, because the one thing that would explain
everything (does it sample the fin card's RGB as well as its alpha?) cannot be
answered by looking at the model.

Two converter findings from that work, both now gated by tests here:

- **PZ ships degenerate triangles** - 8.2% of the Aardvark's fin, zero on any
  other PZ mesh and zero on vanilla JWE3 fins. They gave the mesh 1,305
  self-edges and non-manifold edges up to 8 faces deep, which hung Blender 5.2
  for minutes entering Edit Mode while vanilla's LARGER fin entered in 0.11s.
  `_drop_degenerate` removes them.
- **Chunk packing**: cobra's chunker cannot cross an island boundary, so fur fin
  cards became one 2-triangle chunk each - 7,786 chunks at median 4 against
  vanilla's ~2,900 at median 45. `_pack_islands` / `_pack_buckets` fix it.

VLAardvark is now its own git repo (it was unversioned); only the two .py sources
are tracked.

### Next

**Nothing here is blocked.** The live install is the working build; the one open
question is parked deliberately, not left dangling.

State as of 2026-09-26:

- **VLAardvark's fur build is installed and offline-verified but NOT game-tested.**
  21 meshes / 92,043 tris, 5 materials all resolving, shell at 0/3 1/3 2/3 per LOD,
  all four OVLs collect. Place a PZ Aardvark and check it appears, animates and has
  visible fur. If the fur is wrong, the escalation order is in the spec's Open
  risks; if the part never appears in the browser, suspect the prefab, not the fur.

- **Installed and game-verified**: VLAardvark ships **38 clips, self-contained
  ACL**, 3,074,542 B, no `.ovs.anim_*` streams. Rebuild it with
  `python build_aardvark.py --acl --all-clips --install`.
- Drop `--all-clips` for the single `restloop01` build (also verified).
- Drop `--acl` for the dtype-0 build (also verified, 13.31 MB for 38 clips).
- **Do NOT add `--acl-database`** — it aborts the game, see the table above.
  It stays in the CLI because it is right for a DINOSAUR target.
- `_install_backup_20260926_174704/` is the pre-ACL install.

Worth doing next, roughly in order of value:

1. **Wire ACL into `plugin/export_manis.py`.** It can still only write dtype 0,
   and `bonemask.sync_file` documents the gap in as many words: "a Blender-exported
   bundle is UNCOMPRESSED (dtype 0) ... the mask step belongs after the ACL
   re-encode". Now there is one, and it is byte-verified against
   `manis_database_cmd.py`. This is what moving the writer into cobra-tools was
   for. A Blender target is a DINOSAUR, so it wants the database-backed form,
   which is the path that already reproduces vanilla exactly.
2. **Port another PZ animal.** The route is proven end to end now; the Aardvark
   was only ever a test vehicle.
3. `--precision` is unset, so ACL's default applies — and that default is what
   Frontier used, since rebuilding a vanilla bundle at it is byte-identical. Only
   worth touching if you want accuracy over streaming on a specific clip.
4. `manis_database_cmd.py` still cannot be pointed at a dtype-0 or PZ bundle: it
   reads its samples by decoding ACL blobs already in the file (line ~641). That
   is why `acl_writer.py` is a separate writer. Making its sample source pluggable
   would let the two converge.

Deliberately NOT next: chasing the 0xFDEAD. Four controlled builds separate it
cleanly, both dumps are identical, and neither the stream name nor the four
writer defects moved it. The next step there is a debugger on the abort site or
`jwe3-bridge` instrumentation to see whether the `anim_l0` archive is ever
mounted — a session of its own, and the payoff is ~2 MB of residency on a deco.

Loose ends for the user: Osteoblast is on branch `acl-from-scratch`, one
fast-forward from `main`. cobra-tools (`virals`) has `source/formats/manis/acl_writer.py`,
`source/formats/manis/bonemask.py` and five new `tests/test_manis_*.py`
uncommitted, per the convention that the user commits their own work there.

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

**A passing assertion is not evidence the field exists.** The §4b shell ruling
asserted `mesh.shell_count == 0` and `mesh.fur_length == 0.0` against a struct that
declares neither, so both read defaults, both passed, and the output meanwhile
carried 1 on every mesh. Adding `read_bytes`/`read_editable` fixed an earlier
apparatus bug on the very same probe and hid this one behind it. **Before trusting
a measurement, grep the schema for the field name** — `ms2.xml` puts
`shell_count` on `TriChunk`, one struct away from where it was being read. A test
that cannot fail is worse than no test: it launders a guess into a recorded fact.

**Ask what the reference mod does with BOTH halves.** The §4b prefab regression
came from copying `VLAD_..._Visual`'s base onto a prefab that also had to be
placeable. VLAD ships three prefabs; reading one of them answered the question
confidently and wrongly.

**`bash-heredoc-backslashes` is still real.** Use Write/Edit for anything
containing a backslash.
