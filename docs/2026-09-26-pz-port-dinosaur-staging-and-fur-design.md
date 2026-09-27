# PZ port: dinosaur-style staging, and the fur shader

Design spec, 2026-09-26. Covers VLAardvark, but the parts that matter are meant
to serve every later Planet Zoo animal port, which is why they land in
`Osteoblast/core/pz.py` rather than in the mod's build script.

## Intent

Two things the user asked for:

1. **Stage the assets the way a dinosaur is staged**, because that is how future
   PZ animal ports will be laid out.
2. **Port the fur shader** - add the `DinosaurFur` asset package and re-author the
   PZ fur FGMs against JWE3's fur stack. Today the build DROPS the fur cards.

**The Aardvark stays a placeable deco.** It is not becoming a species; only the
asset staging becomes dinosaur-shaped. That was settled explicitly, and it fixes
one thing: the animation form stays SELF-CONTAINED, because the consumer is still
a deco. See `HANDOFF.md` section 4 - the database-backed form aborts the game with
0xFDEAD on a deco, and vanilla's own feeders and food items are self-contained
(12/12 clips).

Success looks like: the Aardvark still places and still plays its animation, with
visible fur, from a `Dinosaurs/Land/` asset layout.

## What is already settled by measurement

Recorded here so the implementation does not re-derive it.

### Fur is three materials, one per mesh

| | meshes | materials | objects | meshes with >1 material |
|---|---|---|---|---|
| JWE3 Pyroraptor_Female | 20 | 4 | 20 | **0** |
| PZ Aardvark_Female | 15 | 5 | 17 | **2** (meshes 1 and 4) |

JWE3 is strictly one material per mesh. PZ puts `Fur` and `Fur_Shell` on the SAME
mesh - the shell is the same surface re-rendered displaced, so both materials
cover the same faces. The surplus objects (17 over 15) ARE those two shared
meshes.

**Blender cannot express multi-material meshes either**:
`plugin/modules_export/geometry.py:57` reads `b_me.materials[0]` and raises if
slot 0 is empty; it never iterates slots. So duplicating the mesh is not a
workaround for an addon limitation - it is the only representable form, and it is
what vanilla does.

### The JWE3 fur FGM contract

From `DinosaurFur.ovl` (`Content0/Shared/Materials/SharedMaterials/DinosaurFur/`),
which ships a template FGM per fur shader - `base`, `baselayered`, `shell`, `fin`,
`hair`, `feathers` - plus shared textures:

| material | textures |
|---|---|
| `DinosaurFur_Vanilla_Base` | 4 base slots + 2 patterning |
| `DinosaurFur_Vanilla_Shell` | 4 base + 2 patterning + `pShellMap` |
| `DinosaurFur_Vanilla_Fin` | 4 base + 2 patterning + `pFinAlphaTexture` |
| `DinosaurFur_Vanilla_BaseLayered` | the above **+ 6 `pLayered_*`** |

**In the templates the 4 base slots and both patterning slots are
`FgmDtype.RGBA` - constants, not textures.** Only `pShellMap` and
`pFinAlphaTexture` are `FgmDtype.TEXTURE`. So the two
`pPatterning_*GradientMap`s need nothing sourced, shipped or synthesised; leaving
them constant is what the shared template itself does.

### Slot mapping PZ -> JWE3

| PZ | JWE3 | note |
|---|---|---|
| `pShellMap` | `pShellMap` | identical name |
| `pFinAlphaTexture` | `pFinAlphaTexture` | identical name |
| `pBaseColourAndMaskTexture` | `pBaseDiffuseTexture` | remap |
| `pNormalTexture` | `pBaseNormalTexture` | remap |
| `pAOTexture` | `pBaseAOTexture` | remap |
| `pTransmittanceTexture` (RGBA) | `pBaseTransmissionTexture` (RGBA) | constant both sides |

PZ's morph set (`pAlbino*`/`pMelanistic*`/`pPiebald*`/`pMarking*`/`pScarClut`/
`pBaldnessScar*`) has no JWE3 slots and is dropped. Keep the source textures -
see [[jwe3-animated-dino-deco-clone]] for the skin-set route that eventually
wants them.

### Cross-OVL texture references DO resolve, when the package is declared

This corrects `jwe3-cross-ovl-texture-resolution` as it was being applied.

Vanilla `pyroraptor_fur_shell.fgm` has
`<dependency_name>UnknownHash_1235537169.tex</dependency_name>`, and
`djb2("shell.pshellmap") == 1235537169` - i.e. it points at
`shell.pshellmap.tex` inside **DinosaurFur.ovl**, a different OVL, and it renders
in game. Same for `pFinAlphaTexture` -> `fin.pfinalphatexture`
(`djb2 == 1186382452`).

So `UnknownHash_*` in an extracted FGM is simply what a cross-OVL shared-texture
reference looks like when you extract the consumer alone. The rule is **declared
asset package, not same OVL** - which is exactly why a non-dinosaur base must list
`DinosaurFur` itself. **The hash is djb2 over the name WITHOUT the extension.**

Consequence: the fur FGMs point at `DinosaurFur`'s `shell.pshellmap` and
`fin.pfinalphatexture`. Nothing is copied or shipped.

**DECIDED: reuse JWE3's shell map and fin alpha, not PZ's.** The fur FGMs point at
`DinosaurFur`'s `shell.pshellmap` and `fin.pfinalphatexture`, exactly as
Pyroraptor does. Nothing is copied or shipped, and the two textures cost us
nothing.

PZ's own equivalents (`djb2 4148520757` shell, `3480982125` fin) were not located
- not in `Aardvark_Female.ovl`, `AnimalCommon.ovl`, or PZ's `Content0/Main.ovl`.
That search is CLOSED BY DECISION, not left as a gap: the hashes are recorded
here if a later port ever wants PZ's originals. Two probes into it produced
apparatus artefacts rather than data (`OvlFile` defaults to game "Planet Coaster
2" and fails its texture pass unless `game` is set; and an `ext`-based filter
reported zero textures owned by an OVL that owns 195 files) - if you do resume
it, fix the apparatus first.

### The addon's fur convention constrains material names

`plugin/utils/shell.py`:

    FUR_FIN   = "_fur_fin"     -> 0 extra UV layers
    FUR       = "_fur"         -> 1 extra UV layer
    FUR_SHELL = "_fur_shell"   -> 1 extra UV layer
    FUR_VGROUPS = {fur_length: 0.5, fur_width: 0.187508, fur_clump: 0.5}

Material names are load-bearing, and the Aardvark's already match
(`aardvark_female_fur`, `_fur_shell`, `_fur_fin`). Export packs
`fur_length`/`fur_width`/`fur_clump` per vertex; import builds a particle system
from `mesh.fur_length`.

## Phase 1 - dinosaur-style staging

Mechanical, and independently installable so a failure here is attributable.

- Asset OVL moves from `Build/<Mod>/Scenery/VLAardvark/VLAardvark.ovl` to
  `Build/<Mod>/Dinosaurs/Land/Aardvark/Female/Aardvark_Female.ovl`.
- `.assetpkg` `asset_path` follows it.
- The prefab's package list names the new package.
- Animation unchanged: self-contained, no `.ovs.anim_*`.

Verified offline by the existing gates - packed-entry census and
`Collecting succeeded` on round-trip.

## Phase 2 - fur

### 2a. De-share meshes (`core/pz.py`)

New pass, before chunking: **any mesh referenced by more than one object is
duplicated, one copy per object, and each object repointed at its own copy.**
Aardvark 15 -> 17 meshes. Generic; every future PZ animal gets it.

Gates: `len(meshes) == len(objects)`; no mesh reachable from two objects;
total triangle count unchanged; per-material triangle counts unchanged.

### 2b. Stop dropping the cards

`DROP_MATERIALS` becomes empty. Shell (`blend_mode` 263) and Fin (6) return.

### 2c. Fur vertex data

Verify with mesh buffers LOADED whether the PZ source supplies
`fur_length`/`fur_width`/`fur_clump` and the extra UV layer that `_fur` and
`_fur_shell` require. If absent, fall back to `FUR_VGROUPS` defaults.

An earlier probe reported `fur_length=None` on both PZ Aardvark AND vanilla
Pyroraptor - that was the buffers not being loaded, not missing data. Do not
repeat that reading.

### 2d. Three FGMs

| material | shader |
|---|---|
| `aardvark_female_fur` | `DinosaurFur_Vanilla_Base` |
| `aardvark_female_fur_shell` | `DinosaurFur_Vanilla_Shell` |
| `aardvark_female_fur_fin` | `DinosaurFur_Vanilla_Fin` |

Four base textures remapped per the table above; patterning left as RGBA
constants; `pShellMap` and `pFinAlphaTexture` pointed at `DinosaurFur`'s.

**Plain `_Base`, not `_BaseLayered`** - the layered variant costs 6 `pLayered_*`
textures plus the swatch/variant system to buy colour morphs this port does not
use. YAGNI.

### 2e. Prefab shape

Copy `VLAD_AcrocanthosaurusFemale_Visual`, which is a SHIPPED WORKING mod doing
exactly what this port needs - an animated deco with dinosaur materials and the
shared commons:

    Prefab = 'BLDG_StaticModel'
    AssetPackageProvider = { LoaderPath = '.' }
    AssetPackageLoader   = { PackageNames = {
        <our own package>, 'LandDinosaurCommon', 'SwatchLibrary', 'DinosaurFur' } }
    ModelSkeleton = { ModelName = <asset> }
    Model         = { ModelName = { __property = 'ModelName' } }
    Animation     = { AnimName = <clip>, RandomiseStartProp = true }

Two things this settles:

- **The packages load through the `AssetPackageLoader` COMPONENT, with
  `AssetPackageProvider`** - not through the `AssetPackages` PROPERTY that this
  mod's current `BaseSimpleScenery` prefab uses. That is the mechanism the
  CLAUDE.md note means when it says a non-dinosaur base must list the commons
  itself.
- `Animation` on a deco happily plays a `$`-separated clip name
  (`Acrocanthosaurus$StandIdle01`), so the `@` this mod uses is a convention, not
  a requirement.

**This changes the prefab's BASE**, from `BaseSimpleScenery` to
`BLDG_StaticModel`, and the current base is game-verified with animation. So the
prefab change belongs in phase 2 and must be bisectable: if the fur build fails,
re-test with the fur materials swapped out but the new base kept, to separate a
base/package fault from a material fault.

We do NOT copy VLAD's `DinosaurMaterialLayering/Variation/Patterning/Effects` -
those serve the layered dinosaur materials and their `Resource` names come from a
species package we do not have.

## Gates

Offline, before any install:

- `len(meshes) == len(objects)`, no mesh with more than one material
- triangle counts preserved, per material
- every FGM dependency either present in the packed OVL or owned by a declared
  package
- the packed-entry census already in `build_aardvark.py`
- `Validating succeeded` AND `Collecting succeeded` on round-trip - the
  `--update-aux` failure is silent

## Open risks

1. Whether `_Base`/`_Shell` render **without** the `DinosaurMaterial*` stack.
   VLAD carries that stack because its materials are the layered dinosaur ones
   (`Acrocanthosaurus_Layers` etc.); the plain fur shaders have no `pLayered_*`
   slots, so they should not need it. Unproven either way - if the fur renders
   black or flat, adding the stack is the first thing to try. Keep
   `--borrow-materials` as the bisector.

   **An earlier version of this spec called "animation + dinosaur materials +
   the commons on a non-dinosaur base" the main risk, on the grounds that vanilla
   never combines them. That was wrong** - `VLAD_AcrocanthosaurusFemale_Visual`
   does exactly that and ships working (see below). The claim came from a grep
   filtered to patterns that could not have matched an `Animation` component; the
   mod is called VLAnimatedDinosaurDecos.
2. Whether the fur cards read correctly at all on a deco.
3. Base colour must be re-encoded `BC1_UNORM_SRGB`, not PZ's `BC7_UNORM_SRGB`, or
   the model renders BLACK - already handled in `materials.py`, but the fur FGMs
   are new code paths and must not regress it.

## Out of scope

- Turning the Aardvark into a species (FDB rows, motiongraph, lifecycle).
- The PZ colour-morph set, i.e. skin sets.
- `_BaseLayered` and the swatch/variant/patterning stack.
- Locating PZ's own shared shell map and fin alpha - JWE3's are reused instead.
