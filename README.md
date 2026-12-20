# Osteoblast

Osteoblast converts JWE2 (v52), Planet Zoo (v50) and Planet Zoo 2
(local Cobra v56) models to JWE3 (v55). Use a Cobra checkout with PZ2
MS2 and MANIS support and the matching ACL decoder. Select the checkout in
Settings. The game files and decoder are not bundled.

## Planet Zoo workflows

Run `python gui.py` to scan models. Scanning a single PZ1 file lets you pick
the rigged model from a list of posed copies. Animation conversion uses the CLI.

For PZ1 exhibit animals, preserve the straight bind mesh and the original
bone order. Use the animation to produce the pose. For example, from a folder
containing the extracted files, adjust these paths as needed.

```
python convert.py run yellow_anaconda_models.ms2 --source-model yellow_anaconda -o out
python anim.py exhibit yellow_anaconda_idles.banisete6de0c4a.banis --rig yellow_anaconda_models.ms2 --source-model yellow_anaconda --species mypack_snake -o out/mypack_snake.manis
```

Use `--clips pose_03_breathingloop pose_03_flourish` for just the familiar
coil. The MiniExhibitPack version of this workflow is game-verified for
Bavarioboa. A static model's LOD bone limit can be too small for an animated
mesh, so verification checks weighted indices against every LOD.

For PZ2, extract with the Planet Zoo 2 game profile. Raw v54 files are
ambiguous. A supported checkout labels extracted models v56.

```
python convert.py run ostrich_common_f_models.ms2 -o out
python anim.py inspect extracted -v
python anim.py run extracted --species mypack_ostrich -o out
```

PZ2 uses ACL and 256-byte ManiInfo records. The default writer rebuilds
resident JWE3 304-byte records and omits stripped sub-tracks so the rig can
supply their defaults. Use the same skeleton. The PZ1 compressed-output
option `--ms2` does not accept PZ2. Scale channels and PZ2 foliage are
unsupported. Mesh conversion preserves shell layers. Materials, shaders,
prefabs and archive packing remain separate steps.

Tool-verified with the female common ostrich (35 meshes, 118 bones and 181
clips in seven bundles). Playback in JWE3 is unverified. The loop seam count
compares the last and first quaternion signs even for one-shot clips.
Review any clip you intend to repeat in game.

An *osteoblast* is the cell that lays down new bone on an existing scaffold.
This lays down a JWE3 skeleton on geometry from another Cobra game.

## About that version number

JWE3's own OVLs store **54** in the ms2 root — and so does Planet Coaster 2, so
cobra-tools cannot tell the two apart from a loose file. It resolves the clash by
rewriting the version on read: `modules/formats/MS2.py` `get_version()` forces 54
to 55 whenever the OVL's game is JWE3, logging

    WARNING | Bumping ms2 version 54 to 55 to avoid version clash

and 55 is the only value that makes `is_jwe3()` fire. So for a standalone `.ms2`
— which is all this tool ever handles — **55 is the correct target**, and writing
the game's own 54 would be read back as Planet Coaster 2.

Nothing un-bumps on the way in: `Ms2Loader.create()` takes the version straight
from the loose file, so a mod OVL packed from this tool's output carries 55 where
vanilla carries 54. That difference is **game-verified as harmless** — the
Indominus Rex Paddock buildings ship with 55 in all four ms2 files and render and
place correctly. Measured 2026-09-25: vanilla `GST_PhotoPoint` and
`OPS_RangerPost` report 54, the installed Indominus paddock reports 55.

## JWE2 and PZ1 conversion details

**JWE2 → JWE3 is a field rewrite.** Both store geometry in a `ChunkedMesh`, so
the conversion edits version-dependent fields in place.

**Planet Zoo → JWE3 is a rebuild.** PZ uses a different container —
`NewMeshData`, unchunked — so flipping the game and saving fails outright with
`BufferError: Failed writing 'MeshDataWrap.mesh'`. The geometry has to be
re-chunked, which `core/pz.py` does.

The chunking algorithm is *not* reimplemented: `plugin/modules_export/
mesh_chunks.py` in cobra-tools imports only `logging`, so it runs fine outside
Blender. What `core/pz.py` adds is the marshalling the Blender exporter normally
does out of bmesh. That's deliberate for fidelity as much as for dependencies —
a Blender round trip pushes geometry through bmesh, reordering vertices and
recomputing normals and tangents, whereas this preserves the source arrays.

**Vertex counts grow on the PZ path** (about 20% on an Aardvark) and that is
correct: chunking splits vertices at chunk boundaries, exactly as the Blender
exporter does. What must not move is the per-mesh triangle count and the bounding
box, and both are asserted.

## Why the conversion is not just a version bump

JWE3 changed three things inside the model, so the geometry is decoded, every
version-dependent field is rebuilt, and all four mesh buffers are regenerated:

* the **bone-parent field width** (ubyte to ushort);
* the **vertex flag bit positions**;
* the **TriChunk bounds and index metadata**.

Writing a JWE3 header over v52 buffers produces a file that validates as an
archive and renders no custom geometry in game.

## The two failures that are silent

Both of these round-trip through cobra-tools looking perfect and are wrong in
game. Neither logs anything.

**The root sentinel widens with the field: 255 becomes 65535.** `ms2.xml`
declares parents as ubyte until v52 and ushort from v53, and its comment still
says "255 = root" for *both* — which is wrong for v53 and up. Carry 255 across
and JWE3 parents every root bone to bone index 255, then resolves the bogus
chain as a 180 degree roll. A building comes out upside down.

**Collision-only models keep JWE2's empty-AABB initialiser** (min +9999 / max
-9999, which derives a ~13 km radius). JWE3 tests placement against that volume
instead of treating it as empty, so the building refuses to place.

Both are game-verified through the Indominus Rex Paddock port, which this code
was extracted from.

## Why a clean round trip is not evidence

cobra-tools' own importer accepts 255 and 65535 alike, so reading a converted
file back and getting a valid model proves nothing about the sentinel. Every
conversion is therefore re-read from disk and the file on disk is *asserted*
against:

* version is 55 (cobra's JWE3 marker);
* model, buffer and mesh counts are unchanged;
* per-mesh vertex and triangle counts are unchanged;
* no bone anywhere still holds 255;
* no collision-only model still holds non-zero bounds.

Any of those failing raises rather than writing a quietly broken model.

## Setup

Nothing is hardcoded to one machine. cobra-tools is detected in the kit
(`Cobra Dev/cobra-tools-master`) or beside the tool, and the games are found
through Steam's own `libraryfolders.vdf`. Overrides are remembered in
`settings.json` beside the tool.

The kit keeps several cobra-tools copies and only one is current — the others
are stale and will corrupt JWE3 model archives — so the authoritative path is
tried first rather than taking whichever turns up.

cobra-tools itself: <https://github.com/OpenNaja/cobra-tools>

## Usage

    python gui.py                              # pick files, inspect, convert

Or from the command line, on a file or a whole folder tree:

    python convert.py inspect <file-or-folder>
    python convert.py run     <file-or-folder> -o <output folder>

The source game is detected per file, so a folder may mix JWE2 and PZ models.

`inspect` is read-only and reports what would change — version, model count,
how many bones still hold 255, how many collision volumes are wrong:

    file                                        ver  models  stale255  badBounds
    bldg_i_rex_paddock_concept_.ms2             52   1       7         0   <- convertible
    bldg_i_rex_paddock_concept_navigation_.ms2  52   1       1         1   <- convertible

`run` converts and verifies. Files already at 55 are skipped, not rewritten.

## Status

**JWE2 path — game-verified** for the Indominus Rex Paddock buildings: they
render upright and place correctly in JWE3. That is the whole of the evidence; it
has not been exercised over a broad range of JWE2 models.

**Planet Zoo path — data-verified only, NOT yet game-verified.** On the PZ
Aardvark (15 meshes, 143 bones) the output re-reads as v55 `ChunkedMesh` with all
15 per-mesh triangle counts identical and the bounding box unmoved to 4 decimal
places. That proves the geometry survived the rebuild; it does not prove the game
renders it. See the exhibit workflow above for subsequent in-game tests.

**Animations are in scope after all**, and this is a transcode, not a version
bump: PZ (260/276) uses Frontier's own segmented quantiser, JWE3 (262/282) uses
ACL. `anim.py` decodes one and re-emits the other, in either of two codecs.

- **dtype 0** — default. Every key uncompressed. **GAME-VERIFIED**: the Aardvark's
  `restloop01` plays on a JWE3 scenery deco. Fully resident, and ~7.2x the size.
- **ACL** — `--ms2 <converted JWE3 model.ms2>`. What vanilla ships. Measured 14.9x
  smaller than dtype 0 on the same clip (604 KB → 40.6 KB), and packing grows the
  `.ovs.anim_l0`/`_l1` LOD streams so most of the remainder streams rather than
  resides. Every offline gate passes and it survives a pack/extract round trip.
  **Not yet run in game.**

No retargeting is involved: the ported rig is the PZ rig verbatim, so track N is
the same joint on both sides. See `HANDOFF.md` §4.

Convert, then look at the result in game before shipping it.
