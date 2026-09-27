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

**SUPERSEDED - this section asked the wrong question of the wrong struct.**

`fur_length` cannot be read off a JWE3 mesh at all: `ChunkedMesh.read_verts`
assigns `self.fur_length = 0.0` unconditionally at the end, and only
`MeshData.import_fur_as_weights` (never called on this path) sets it otherwise. It
reads 0.0 on vanilla and on our output alike. `shell_count` is likewise not a
`ChunkedMesh` field - `ms2.xml:632-633` declares `shell_index` and `shell_count`
on `TriChunk`, and `ChunkedMesh.tris`'s setter copies the mesh-level runtime
attribute onto every chunk. So a probe reading either off a reloaded mesh gets a
default and can never disagree with anything.

The earlier `fur_length=None` reading was unloaded buffers; adding the load flags
fixed that and left this second artefact in place, which is how the Task 6 ruling
came to assert two tautologies.

What actually governs fur volume, measured at chunk level on vanilla
Pyroraptor_Female and Therizinosaurus_Female:

| material | shell_index / shell_count |
| --- | --- |
| `_Fur`, `_Feathers`, `_Fur_Fin` | 0 / 0 |
| `_Fur_Shell` | **three meshes**, 0/3, 1/3, 2/3 |

The three shell meshes are the same geometry with the same chunk count; only the
index differs, and the shader takes its displacement from
`shell_index / shell_count`. Both species' shell FGMs set
`pDinosaurFur_OverrideShellCount = -1` ("use the mesh's count"), so **the layer
count is geometry, not an FGM value**. PZ stores the geometry ONCE and says
`ModelFlag.num_shells = 5` instead, so this is a conversion: `replicate_shells`
triples each shell object and recomputes the LOD object ranges.

Do NOT feed the layer count into chunking. `_rechunk` reads `shell_count > 1` to
pick cobra's 8-triangle shell chunks over 60, and vanilla's own shells measure
mean 60.5 / max 64 triangles per chunk - the 8 is a Blender-exporter heuristic
("to avoid flickering") that vanilla contradicts.

### 2d. Three FGMs

| material | shader |
|---|---|
| `aardvark_female_fur` | `DinosaurFur_Vanilla_BaseLayered` |
| `aardvark_female_fur_shell` | `DinosaurFur_Vanilla_Shell` |
| `aardvark_female_fur_fin` | `DinosaurFur_Vanilla_Fin` |

**`_BaseLayered`, not plain `_Base`** - reversing an earlier decision in this spec.
Two measurements settle it:

- **Nothing ships `_Base`.** Across everything extracted it appears in exactly one
  file: its own template inside `DinosaurFur`. Every real species body is
  `_BaseLayered`. Choosing `_Base` would have picked the one fur shader with no
  shipped exercise, which is the opposite of what a vanilla-shaped port wants.
- **It costs nothing.** In the `baselayered` template EVERY texture-ish slot is
  `FgmDtype.RGBA`, including all six `pLayered_*`. And Pyroraptor's own body FGM
  supplies only four real textures - `pBaseAOTexture`, `pBaseDiffuseTexture`,
  `pBaseNormalTexture` and `pLayered_BlendWeights`; its transmission slot and both
  patterning maps are constants. So `_BaseLayered` needs the same three PZ
  textures as `_Base`, with everything else constant.

Per material:

- **body** - PZ's AO / base colour / normal remapped per the slot table;
  `pBaseTransmissionTexture`, both patterning maps and all six `pLayered_*` left
  as constants. Pyroraptor points `pLayered_BlendWeights` at its own
  `pyroraptor.playered_blendweights.tex`; we start with the constant, since we
  have no layer set for it to weight.
- **shell** - same three + `pShellMap` -> `DinosaurFur`'s `shell.pshellmap`.
- **fin** - same three + `pFinAlphaTexture` -> `DinosaurFur`'s
  `fin.pfinalphatexture`.

### 2e. Prefab shape

**SUPERSEDED - the conclusion below is wrong, and shipping it put the live install
in a state the game had already rejected.** Kept because the reasoning is the
instructive part.

VLAD **splits** the two roles across two prefabs, and this section copied half of
one onto the other:

| prefab | base | carries |
| --- | --- | --- |
| `VLAD_AcrocanthosaurusFemale` | `BaseSimpleScenery` | `AssetPackages` + `HitcheckModel` Properties; placeable |
| `..._Visual` | `BLDG_StaticModel` | `AssetPackageLoader` + component stack; **no HitcheckModel** |

The visual is not placeable and is reached through VLAD's own
`VLAD_DinoSkinController.VisualPrefab` - a custom component this mod does not
have. With one prefab doing both jobs, the base must be the one that DECLARES both
Properties, which is `BaseSimpleScenery`. Rooting it on `BLDG_StaticModel` while
still passing an untyped `HitcheckModel` is precisely the combination bisected
against the running game earlier the same day, which logged `Error compiling
prefab` for both prefabs.

So the packages stay in the `AssetPackages` **Property**. That form is
game-verified for this mod - both install backups predating the change carry it
and the mod placed and animated - and it takes the three shared fur packages just
as happily. The CLAUDE.md note that a non-dinosaur base must list the commons
itself is about WHICH packages are needed, not about the mechanism that loads them.

The original text follows.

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

1. **Whether `_BaseLayered` needs the `DinosaurMaterial*` stack.** Both
   Pyroraptor and VLAD carry it, and its `Resource` names (`<Species>_Layers`,
   `_VariantSet_01`, `_PatternSet_01`, `_Effects`) come from a species package we
   do not have for the Aardvark. The plan starts WITHOUT the stack, on the
   grounds that every `pLayered_*` slot is a constant so there is nothing for a
   layer set to resolve against. If the fur renders black, flat or untextured,
   the escalation order is: (a) add the stack with our own layer/variant/pattern
   resources, (b) add it pointing at a vanilla species' resources and declare
   that species' package. VLAD proves (b)-shaped setups work. Keep
   `--borrow-materials` as the bisector.

   **An earlier version of this spec called "animation + dinosaur materials +
   the commons on a non-dinosaur base" the main risk, on the grounds that vanilla
   never combines them. That was wrong** - `VLAD_AcrocanthosaurusFemale_Visual`
   does exactly that and ships working (see below). The claim came from a grep
   filtered to patterns that could not have matched an `Animation` component; the
   mod is called VLAnimatedDinosaurDecos.
2. Whether the fur cards read correctly at all on a deco.
3. ~~Base colour must be re-encoded `BC1_UNORM_SRGB`, not PZ's `BC7_UNORM_SRGB`,
   or the model renders BLACK.~~ **DISPROVEN** - a census of vanilla
   `BLDG_Classic_Materials.ovl` is 17 `BC7_UNORM_SRGB` against 2 `BC1_UNORM_SRGB`,
   and the black model that produced this claim was black for an unrelated reason.
   `FORMAT_REMAP` is deliberately empty; BC1 is 4 bpp with 1-bit alpha, so the
   remap was discarding base-colour detail for nothing.
4. **Our chunks carry `cone_apex = 0` where vanilla populates it** (147 of
   Pyroraptor's 306 body chunks are non-zero). This is a pre-existing gap in the
   whole port pipeline, not a fur regression - the two builds that were
   game-verified to render also shipped zeros - and cobra cannot currently produce
   it for JWE3 anyway: `ChunkedMesh.update_chunk_bounds` only writes the apex when
   `flag == 13`, and every vanilla JWE3 mesh measures `ChunkedModelFlag: 0`. It is
   a per-chunk sort origin for alpha-blended geometry, so if the fur shell pops or
   sorts wrongly against the body while opaque surfaces look fine, start here.

## Out of scope

- Turning the Aardvark into a species (FDB rows, motiongraph, lifecycle).
- The PZ colour-morph set, i.e. skin sets.
- The `DinosaurMaterial*` component stack and its layer/variant/pattern resources (see risk 1 - added only if needed).
- Locating PZ's own shared shell map and fin alpha - JWE3's are reused instead.

## Deferred cleanups (from the whole-branch review, graded Minor)

None of these blocks the in-game test; all were measured and judged not worth a
fix pass. Carried here from the plan ledger so they outlive it.

1. **`convert()` is no longer a no-op for a model with nothing to drop.** Planning
   became unconditional (the de-share pass needs a plan), so `plan_filter` /
   `apply_filter` now run for every model - reordering meshes into first-use order,
   dropping any mesh no object references, and recomputing LOD ranges from a
   cursor, where previously nothing was touched. Unreachable for the Aardvark,
   which always has sharing, and the counts are printed. Expect it to surface on a
   PZ model whose objects reference meshes out of ascending order, or that carries
   an unreferenced mesh or an empty LOD.
2. **An orphan roughness texture ships.** `aardvark_female` is staged twice:
   `stage_material` pulls in `aardvark_female_fur.proughnesspackedtexture` and its
   four PNGs, then `write_fur_fgm` overwrites that FGM with a template that has no
   roughness slot. The `.tex` and PNGs stay in the OVL, referenced by nothing, and
   `neutralise_roughness_blue` flattens a `_B.png` for no purpose.
3. **`DINOSAURFUR_KEEP` does double duty** as `write_fur_fgm`'s default keep list
   and as the packed-entry census's exclusion list, so passing a custom `keep`
   would silently stop the census matching. Derive the exclusion from the keep
   actually used.
4. **The shell-FGM test reads a build artefact** rather than driving
   `write_fur_fgm`, so it only has teeth after a build - and `recreate(GENERATED)`
   wipes that directory each run. Feed it the extracted template into `tmp_path`
   like its siblings.
5. **Our fin carries ~5x vanilla's chunk count** (3552 vs 680 on LOD0; mean 6.5
   triangles per chunk against vanilla's 31.8, which is near-uniform at max 32).
   No evidence it is wrong - recorded as a measurement, not a defect.
