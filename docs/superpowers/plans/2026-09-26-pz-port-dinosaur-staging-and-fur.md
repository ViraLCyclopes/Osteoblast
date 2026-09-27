# PZ port: dinosaur staging + fur shader — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stage VLAardvark's assets the way a JWE3 dinosaur is staged, and render the PZ fur instead of dropping it.

**Architecture:** Two independently installable phases. Phase 1 moves the asset OVL to a `Dinosaurs/Land/` path and repoints the asset package — no material or geometry change. Phase 2 adds a generic "de-share meshes" pass to the PZ converter (JWE3 requires one material per mesh; PZ puts `Fur` and `Fur_Shell` on the same mesh), stops dropping the fur cards, authors three FGMs on JWE3's fur shaders, and switches the prefab to the shape a shipped working mod uses.

**Tech Stack:** Python 3.11, cobra-tools (local fork at `Cobra Dev/cobra-tools-master`, branch `virals`), pytest, cobra's `ovl_tool_cmd.py`. FGMs are XML.

**Spec:** `docs/2026-09-26-pz-port-dinosaur-staging-and-fur-design.md`

## Global Constraints

- Use `python`, never `python3` — `python3` hits the Windows Store stub and fails.
- cobra-tools is ONLY `D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\Cobra Dev\cobra-tools-master`. The plain `Main Mod Kit\cobra-tools-master` copy is stale and corrupts JWE3 OVLs.
- Never inject into the live game install. Build to `Build/`, verify, then `--install`.
- Any OVL containing `.tex` needs `--update-aux` on `new`/`inject`; the failure is silent.
- Gate on `Collecting succeeded`, not on a successful write.
- Do not add `Co-Authored-By` trailers to commits (memory: `no-claude-attribution-in-commits`).
- Animation stays SELF-CONTAINED (`database=False`). Database-backed aborts the game on a deco — 0xFDEAD, 4 controlled builds.
- Base colour must be `BC1_UNORM_SRGB`, not PZ's `BC7_UNORM_SRGB`, or the model renders BLACK.
- Material names are load-bearing: the Blender addon keys fur off the suffixes `_fur`, `_fur_shell`, `_fur_fin`. Do not rename them.
- Prefab `.lua` house style: match PropTool exactly (header block, full local preamble, tabs inside `return {`, key order Prefab/Components/Children/Properties, trailing commas).
- Close any SQLite viewer before building; the generator rebuilds the mod FDBs.

## Review Focus

Five things the spec implies that no task's own happy path exercises. Each has a test added to the task that owns the code.

1. **A mesh referenced by three or more objects.** The spec only measured two (`Fur` + `Fur_Shell`). A future PZ animal could share three ways; de-share must handle n, not 2. → Task 1.
2. **A model with no shared meshes at all.** Every other PZ animal. De-share must be a no-op that does not reorder meshes or renumber objects. → Task 1.
3. **An ms2 with several `model_infos`.** `plan`/`captured` are per-`model_info`; de-share must not let indices cross between them. → Task 2.
4. **An FGM slot pointing at a texture we deliberately do NOT ship.** `write_fgm` currently neutralises every unmappable dependency, which would silently wipe `pShellMap`/`pFinAlphaTexture` pointing into `DinosaurFur`. Keep-list vs neutralise must be explicit. → Task 4.
5. **LOD object ranges after de-share.** Object count is unchanged, so `first/last_object_index` must be untouched; a de-share that renumbered objects would silently break LOD ranges. → Task 2.

---

### Task 1: `deshare_meshes` — give every object its own mesh

**Files:**
- Modify: `core/pz.py` (add one function near `plan_filter`, around line 266)
- Test: `tests/test_pz_deshare.py` (create)

**Interfaces:**
- Consumes: the plan dict shape produced by `plan_filter` — keys `materials`, `objects`, `meshes`, `lods`, plus the `dropped_*` counters. `plan["meshes"]` is a list of ORIGINAL mesh indices in first-use order; `plan["objects"]` is a list of `(material_index, mesh_slot)` where `mesh_slot` indexes into `plan["meshes"]`.
- Produces: `deshare_meshes(plan) -> tuple[dict, list[int]]` — a NEW plan dict, and `source_slots`, a list the same length as the new `plan["meshes"]` giving the OLD mesh slot each new slot copies from. Task 2 uses `source_slots` to re-index `captured`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_pz_deshare.py`:

```python
"""JWE3 draws one material per mesh; PZ shares a mesh between materials.

Measured 2026-09-26: vanilla Pyroraptor_Female has 20 meshes, 4 materials and 20
objects, with ZERO meshes carrying more than one material. The PZ Aardvark has 15
meshes, 5 materials and 17 objects - meshes 1 and 4 each carry both
`Aardvark_Female_Fur` and `Aardvark_Female_Fur_Shell`. The surplus objects ARE
those shared meshes. Blender cannot express the shared form either: its exporter
reads `b_me.materials[0]` and never iterates slots.
"""
import os
import sys

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if OSTEOBLAST not in sys.path:
    sys.path.insert(0, OSTEOBLAST)

from core.pz import deshare_meshes


def plan(objects, meshes, lods=None, materials=None):
    return {
        "materials": materials or [("A", 0), ("B", 263)],
        "objects": list(objects),
        "meshes": list(meshes),
        "lods": lods if lods is not None else [],
        "dropped_materials": 0, "dropped_objects": 0,
        "dropped_lods": 0, "dropped_meshes": 0,
    }


def test_a_shared_mesh_is_duplicated_once_per_object():
    # two objects on mesh slot 0 (original mesh 7), one on slot 1 (original 9)
    out, sources = deshare_meshes(plan(
        objects=[(0, 0), (1, 0), (0, 1)], meshes=[7, 9]))
    assert len(out["meshes"]) == len(out["objects"]) == 3
    assert [m for _mat, m in out["objects"]] == [0, 1, 2]
    assert out["meshes"] == [7, 7, 9]
    assert sources == [0, 0, 1]
    # materials are untouched
    assert [mat for mat, _m in out["objects"]] == [0, 1, 0]


def test_no_sharing_is_a_no_op_on_order():
    original = plan(objects=[(0, 0), (1, 1)], meshes=[3, 5])
    out, sources = deshare_meshes(original)
    assert out["meshes"] == [3, 5]
    assert out["objects"] == [(0, 0), (1, 1)]
    assert sources == [0, 1]


def test_three_way_sharing():
    out, sources = deshare_meshes(plan(
        objects=[(0, 0), (1, 0), (0, 0)], meshes=[4]))
    assert out["meshes"] == [4, 4, 4]
    assert [m for _mat, m in out["objects"]] == [0, 1, 2]
    assert sources == [0, 0, 0]


def test_lods_are_untouched_because_object_count_is_unchanged():
    lods = [{"distance": 0.0, "stream_index": 0, "bone_index": 0,
             "first_object_index": 0, "last_object_index": 3}]
    out, _sources = deshare_meshes(plan(
        objects=[(0, 0), (1, 0), (0, 1)], meshes=[7, 9], lods=lods))
    assert out["lods"] == lods
    assert len(out["objects"]) == 3


def test_the_input_plan_is_not_mutated():
    original = plan(objects=[(0, 0), (1, 0)], meshes=[7])
    before_objects = list(original["objects"])
    before_meshes = list(original["meshes"])
    deshare_meshes(original)
    assert original["objects"] == before_objects
    assert original["meshes"] == before_meshes
```

- [ ] **Step 2: Run the test and watch it fail**

Run: `cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE 3 Luas\Osteoblast" && python -m pytest tests/test_pz_deshare.py -q`
Expected: FAIL — `ImportError: cannot import name 'deshare_meshes' from 'core.pz'`

- [ ] **Step 3: Implement it**

Add to `core/pz.py`, immediately after `plan_filter` ends (before `def dedupe_materials`):

```python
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
```

- [ ] **Step 4: Run the test and watch it pass**

Run: `python -m pytest tests/test_pz_deshare.py -q`
Expected: PASS, 5 passed

- [ ] **Step 5: Commit**

```bash
git add core/pz.py tests/test_pz_deshare.py
git commit -m "Add deshare_meshes: JWE3 draws one material per mesh

PZ puts Fur and Fur_Shell on the same mesh (Aardvark: 15 meshes, 17 objects);
JWE3 never does (Pyroraptor: 20 meshes, 20 objects, zero shared). Blender's
exporter also reads material slot 0 only, so the duplicate is the only
representable shape rather than a workaround."
```

---

### Task 2: wire de-share into `convert()`

**Files:**
- Modify: `core/pz.py` — `convert()` around lines 470-495
- Test: `tests/test_pz_deshare.py` (add to it)

**Interfaces:**
- Consumes: `deshare_meshes(plan) -> (plan, source_slots)` from Task 1.
- Produces: `convert()` returns its existing report dict plus a new key `"deshared_meshes"` — an int, how many extra mesh slots the pass added (0 when nothing was shared).

**Why this is not just a call:** `convert()` only builds a plan when `drop_materials` is truthy (`if drop_materials:` at ~line 472). Task 4 empties `DROP_MATERIALS`, so without this change no plan exists, `apply_filter` never runs, and de-share cannot happen. The plan must be built unconditionally.

Also: `captured` is built from `chosen = [wrappers[i] for i in plan["meshes"]]`, so `captured[k]` is indexed by mesh SLOT. After de-share it must be re-indexed through `source_slots`, and each duplicate must be a separate dict so `_rechunk` cannot have one mesh's mutation land on another.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_pz_deshare.py`:

```python
import pytest

KIT = os.path.dirname(os.path.dirname(OSTEOBLAST))
COBRA = os.path.join(KIT, "Cobra Dev", "cobra-tools-master")
PZ_MS2 = os.path.join(KIT, "JWE3 Ports", "VLAardvark", "_source",
                      "aardvark_female_.ms2")

needs_source = pytest.mark.skipif(
    not (os.path.isfile(PZ_MS2) and os.path.isdir(COBRA)),
    reason="PZ source .ms2 or cobra-tools not present")


@needs_source
def test_converting_the_aardvark_leaves_one_mesh_per_object(tmp_path):
    """The real model, end to end: 15 meshes / 17 objects in, 17 / 17 out."""
    from core import pz

    out = str(tmp_path / "models.ms2")
    report = pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    assert report["deshared_meshes"] == 2

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File
    ms2 = Ms2File()
    ms2.load(out)
    for model_info in ms2.model_infos:
        model = model_info.model
        assert len(model.meshes) == len(model.objects), "one mesh per object"
        by_mesh = {}
        for obj in model.objects:
            by_mesh.setdefault(int(obj.mesh_index), []).append(int(obj.material_index))
        assert all(len(v) == 1 for v in by_mesh.values()), \
            f"a mesh is still shared: {by_mesh}"


@needs_source
def test_deshare_does_not_cross_model_infos(tmp_path):
    """Indices are per model_info; a duplicate must not leak between them."""
    from core import pz

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File
    ms2 = Ms2File()
    ms2.load(out)
    for model_info in ms2.model_infos:
        model = model_info.model
        for obj in model.objects:
            assert 0 <= int(obj.mesh_index) < len(model.meshes)
            assert 0 <= int(obj.material_index) < len(model.materials)


@needs_source
def test_lod_object_ranges_survive_deshare(tmp_path):
    from core import pz

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")
    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File
    ms2 = Ms2File()
    ms2.load(out)
    for model_info in ms2.model_infos:
        model = model_info.model
        for lod in model.lods:
            first, last = int(lod.first_object_index), int(lod.last_object_index)
            assert 0 <= first <= last <= len(model.objects)
```

- [ ] **Step 2: Run it and watch it fail**

Run: `python -m pytest tests/test_pz_deshare.py -q -k aardvark`
Expected: FAIL with `KeyError: 'deshared_meshes'`

- [ ] **Step 3: Implement — always plan, then de-share**

In `core/pz.py`, `convert()`. Replace this block (currently ~line 471):

```python
    plans = {}
    if drop_materials:
        for model_info in model.model_infos:
            plan = plan_filter(model_info, set(drop_materials))
            plans[id(model_info)] = plan
            for key in filtered:
                filtered[key] += plan[key]
```

with:

```python
    # Plan UNCONDITIONALLY, even with nothing to drop: the de-share pass below
    # works on the plan, and `apply_filter` is what writes the resized arrays.
    # Gating this on `drop_materials` meant that a build which drops nothing got
    # no plan, no apply_filter and therefore no de-share.
    plans = {}
    sources = {}
    deshared = 0
    for model_info in model.model_infos:
        plan = plan_filter(model_info, set(drop_materials or ()))
        for key in filtered:
            filtered[key] += plan[key]
        before = len(plan["meshes"])
        plan, source_slots = deshare_meshes(plan)
        deshared += len(plan["meshes"]) - before
        plans[id(model_info)] = plan
        sources[id(model_info)] = source_slots
```

Then replace the capture loop (currently ~line 479):

```python
    captured = []
    owners = []
    for model_info in model.model_infos:
        plan = plans.get(id(model_info))
        wrappers = list(model_info.model.meshes)
        chosen = ([wrappers[i] for i in plan["meshes"]] if plan else wrappers)
        for wrapper in chosen:
            captured.append(_capture(wrapper.mesh, model_info,
                                     dynamic_id=api["DYNAMIC_ID"]))
            owners.append(model_info)
```

with:

```python
    captured = []
    owners = []
    for model_info in model.model_infos:
        plan = plans[id(model_info)]
        source_slots = sources[id(model_info)]
        wrappers = list(model_info.model.meshes)
        # Capture each ORIGINAL mesh once, then hand out one dict per new slot.
        # `plan["meshes"]` is post-de-share, so it may name the same original
        # mesh several times; capturing per slot would read the same buffers
        # repeatedly, and SHARING one dict would let `_rechunk` mutate another
        # slot's geometry.
        once = {}
        for slot, original in enumerate(plan["meshes"]):
            if source_slots[slot] not in once:
                once[source_slots[slot]] = _capture(
                    wrappers[original].mesh, model_info,
                    dynamic_id=api["DYNAMIC_ID"])
            captured.append(dict(once[source_slots[slot]]))
            owners.append(model_info)
```

And in the `apply_filter` loop just below, drop the `if plan:` guard since a plan now always exists:

```python
    for model_info in model.model_infos:
        apply_filter(model_info, plans[id(model_info)])
```

Finally add the count to the returned report. Find the `report.update(...)` / return near line 597 and add `"deshared_meshes": deshared` to the dict it builds.

- [ ] **Step 4: Run it and watch it pass**

Run: `python -m pytest tests/test_pz_deshare.py -q`
Expected: PASS, 8 passed

- [ ] **Step 5: Regression — the existing converter tests still pass**

Run: `python -m pytest tests/ -q`
Expected: PASS, no failures. If `tests/test_acl.py` fails here, the change broke something unrelated — stop and use superpowers:systematic-debugging.

- [ ] **Step 6: Commit**

```bash
git add core/pz.py tests/test_pz_deshare.py
git commit -m "Run the de-share pass in convert(), and always build a plan

convert() only planned when drop_materials was truthy, so a build that drops
nothing got no plan, no apply_filter and no de-share. Plans unconditionally now.

captured is indexed by mesh SLOT and a de-shared plan names the same original
mesh more than once, so each slot gets its own dict - sharing one would let
_rechunk mutate another slot's geometry."
```

---

### Task 3: Phase 1 — restage to a dinosaur-shaped path

**Files:**
- Modify: `../../JWE3 Ports/VLAardvark/build_aardvark.py` — the `ASSET`/path constants, `assetpkg()`, and the `pack()` destination

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: the asset OVL at `Build/VLAardvark/Dinosaurs/Land/Aardvark/Female/Aardvark_Female.ovl`, and an `.assetpkg` whose `asset_path` is `ovldata\VLAardvark\Dinosaurs\Land\Aardvark\Female\Aardvark_Female`.

This is independently installable: no material or geometry change, so a failure is attributable to the move alone.

- [ ] **Step 1: Add the new path constants**

In `build_aardvark.py`, beside the existing `ASSET = "VLAardvark"`:

```python
# Dinosaur-shaped staging. Vanilla and every working mod that ships animation
# put the asset OVL under Dinosaurs/Land/<Name>/<Sex>/ - SarcosuchusViral,
# ChaosEffectUltimsaurus and CapiIndo all do. Future PZ animal ports will be
# staged this way, so the Aardvark moves now while the mod is small.
ASSET = "Aardvark_Female"                  # OVL basename AND asset package name
ASSET_DIR = ("Dinosaurs", "Land", "Aardvark", "Female")
```

- [ ] **Step 2: Point the assetpkg at it**

Replace `assetpkg()`:

```python
def assetpkg() -> str:
    return (
        '<AssetpkgRoot game="%s">\n'
        '\t<asset_path>ovldata\\%s\\%s\\%s</asset_path>\n'
        '</AssetpkgRoot>\n'
        % (GAME, MOD, "\\".join(ASSET_DIR), ASSET))
```

- [ ] **Step 3: Pack to the new location**

Find the `pack(scenery_src, pack_root / "Scenery" / ASSET / ("%s.ovl" % ASSET))` call in `main()` and change it to:

```python
    pack(scenery_src, pack_root.joinpath(*ASSET_DIR) / ("%s.ovl" % ASSET))
```

Update the matching key in the `expected` dict in `main()` the same way, so the packed-entry census still checks the right file:

```python
        pack_root.joinpath(*ASSET_DIR) / ("%s.ovl" % ASSET):
            {"models.ms2", "%s.mdl2" % MODEL.lower(), ANIM_BUNDLE.lower()}
            | material_entries,
```

- [ ] **Step 4: Build and read the gates**

Run: `cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE3 Ports\VLAardvark" && python build_aardvark.py --acl --all-clips`
Expected: every `packed ... N entries` line with no `MISSING`, then four `round trip ... collects` lines, then `SUCCESS`. The asset OVL line should now name `Aardvark_Female.ovl`.

- [ ] **Step 5: Confirm the file landed where intended**

Run: `ls "Build/VLAardvark/Dinosaurs/Land/Aardvark/Female/"`
Expected: `Aardvark_Female.ovl` and one `*.aux`. No `Scenery/` directory under `Build/VLAardvark/`.

- [ ] **Step 6: Commit**

```bash
git -C "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE 3 Luas\Osteoblast" commit --allow-empty -m "Phase 1 checkpoint: VLAardvark restaged to a Dinosaurs/Land path

VLAardvark is not a git repo, so this records the checkpoint in Osteoblast."
```

---

### Task 4: the three fur FGMs, and stop dropping the cards

**Files:**
- Modify: `../../JWE3 Ports/VLAardvark/materials.py` — add a fur slot map, a dependency keep-list, and a fur staging entry point
- Modify: `../../JWE3 Ports/VLAardvark/build_aardvark.py` — empty `DROP_MATERIALS`, stage the three fur materials
- Test: `../../JWE3 Ports/VLAardvark/../../JWE 3 Luas/Osteoblast/tests/test_fur_fgm.py` (create in Osteoblast's tests dir)

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `materials.write_fur_fgm(template, destination, pz_fgm, keep) -> list[str]` — writes one JWE3 fur FGM, returns the dependency names used. `keep` is a set of dependency names to leave alone rather than neutralise.

**The trap:** `write_fgm` neutralises EVERY dependency it cannot map (`UNKNOWN_HASH_NEUTRAL`), on the stated grounds that textures do not resolve across OVL boundaries. That is wrong for fur. Vanilla `pyroraptor_fur_shell.fgm` carries `UnknownHash_1235537169.tex`, and `djb2("shell.pshellmap") == 1235537169` — it points at `shell.pshellmap` inside `DinosaurFur.ovl`, a DIFFERENT OVL, and renders. The rule is *declared asset package*, not same OVL. So `pShellMap` and `pFinAlphaTexture` must be KEPT pointing at `DinosaurFur`'s textures, not neutralised.

- [ ] **Step 1: Write the failing test**

Create `tests/test_fur_fgm.py` in Osteoblast:

```python
"""The fur FGMs must keep the two DinosaurFur dependencies, not neutralise them.

`write_fgm` neutralises every dependency it cannot map, because textures do not
resolve across OVL boundaries. That rule does not apply to a DECLARED asset
package: vanilla `pyroraptor_fur_shell.fgm` carries `UnknownHash_1235537169.tex`
and `djb2("shell.pshellmap") == 1235537169`, i.e. it resolves a texture inside
DinosaurFur.ovl and renders. Neutralising those two slots would silently produce
fur with no card layout and no fin alpha.
"""
import os
import sys
import xml.etree.ElementTree as ET

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = os.path.dirname(os.path.dirname(OSTEOBLAST))
VLA = os.path.join(KIT, "JWE3 Ports", "VLAardvark")
sys.path.insert(0, VLA)

import pytest

import materials

PZ_SHELL = os.path.join(VLA, "_source", "aardvark_female_fur_shell.fgm")
needs_source = pytest.mark.skipif(not os.path.isfile(PZ_SHELL),
                                  reason="PZ fur FGMs not present")

SHELL_TEMPLATE = """<FgmHeader shader_name="DinosaurFur_Vanilla_Shell" game="Planet Zoo">
\t<textures>
\t\t<textureinfo name="pBaseAOTexture" dtype="FgmDtype.TEXTURE">
\t\t\t<value><texindex array_index="0" /></value>
\t\t\t<dependency_name>donor.pbaseaotexture.tex</dependency_name>
\t\t</textureinfo>
\t\t<textureinfo name="pShellMap" dtype="FgmDtype.TEXTURE">
\t\t\t<value><texindex array_index="0" /></value>
\t\t\t<dependency_name>shell.pshellmap.tex</dependency_name>
\t\t</textureinfo>
\t\t<textureinfo name="pLayered_DiffuseTexture" dtype="FgmDtype.TEXTURE">
\t\t\t<value><texindex array_index="0" /></value>
\t\t\t<dependency_name>UnknownHash_999.tex</dependency_name>
\t\t</textureinfo>
\t</textures>
</FgmHeader>
"""


def slot(path, name):
    for info in ET.parse(path).getroot().iter("textureinfo"):
        if info.get("name") == name:
            return info
    raise AssertionError(f"no slot {name}")


@needs_source
def test_shell_map_is_kept_not_neutralised(tmp_path):
    template = tmp_path / "shell.fgm"
    template.write_text(SHELL_TEMPLATE, encoding="utf-8")
    out = tmp_path / "out.fgm"
    used = materials.write_fur_fgm(template, out, PZ_SHELL,
                                   keep={"shell.pshellmap.tex"})
    kept = slot(out, "pShellMap")
    assert kept.findtext("dependency_name") == "shell.pshellmap.tex"
    assert kept.get("dtype") == "FgmDtype.TEXTURE"
    assert "shell.pshellmap.tex" in used


@needs_source
def test_an_unkept_unmappable_dependency_still_becomes_a_constant(tmp_path):
    template = tmp_path / "shell.fgm"
    template.write_text(SHELL_TEMPLATE, encoding="utf-8")
    out = tmp_path / "out.fgm"
    materials.write_fur_fgm(template, out, PZ_SHELL,
                            keep={"shell.pshellmap.tex"})
    dropped = slot(out, "pLayered_DiffuseTexture")
    assert dropped.get("dtype") == "FgmDtype.RGBA"
    assert dropped.findtext("dependency_name") in (None, "")


@needs_source
def test_the_base_slots_are_remapped_from_the_pz_fgm(tmp_path):
    template = tmp_path / "shell.fgm"
    template.write_text(SHELL_TEMPLATE, encoding="utf-8")
    out = tmp_path / "out.fgm"
    materials.write_fur_fgm(template, out, PZ_SHELL,
                            keep={"shell.pshellmap.tex"})
    ao = slot(out, "pBaseAOTexture")
    # PZ's own pAOTexture dependency, whatever it is named
    pz = materials.pz_dependencies(PZ_SHELL)
    assert ao.findtext("dependency_name") == pz["paotexture"]
    assert ao.get("dtype") == "FgmDtype.TEXTURE"


def test_the_fur_slot_map_covers_the_four_base_slots():
    assert materials.FUR_SLOT_SOURCES == {
        "pBaseDiffuseTexture": "pbasecolourandmasktexture",
        "pBaseNormalTexture": "pnormaltexture",
        "pBaseAOTexture": "paotexture",
    }


def test_the_keep_list_names_the_two_dinosaurfur_textures():
    assert materials.DINOSAURFUR_KEEP == {
        "shell.pshellmap.tex", "fin.pfinalphatexture.tex"}
```

- [ ] **Step 2: Run it and watch it fail**

Run: `cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE 3 Luas\Osteoblast" && python -m pytest tests/test_fur_fgm.py -q`
Expected: FAIL — `AttributeError: module 'materials' has no attribute 'FUR_SLOT_SOURCES'`

- [ ] **Step 3: Implement in `materials.py`**

Add beside `SLOT_SOURCES`:

```python
# The fur stack's own slot map.  JWE3's fur shaders name the base slots
# differently from the scenery shader, and PZ's `pTransmittanceTexture` is an
# RGBA CONSTANT on both sides, so only three real textures carry across.
#
# Measured off vanilla `pyroraptor_fur.fgm`: a real species body supplies only
# `pBaseAOTexture`, `pBaseDiffuseTexture`, `pBaseNormalTexture` and
# `pLayered_BlendWeights`.  Its transmission slot and BOTH patterning gradient
# maps are constants, and in `DinosaurFur`'s own templates every texture-ish slot
# including all six `pLayered_*` is `FgmDtype.RGBA`.  So everything not listed
# here is left as the template's constant.
FUR_SLOT_SOURCES = {
    "pBaseDiffuseTexture": "pbasecolourandmasktexture",
    "pBaseNormalTexture": "pnormaltexture",
    "pBaseAOTexture": "paotexture",
}

# Dependencies to KEEP rather than neutralise.
#
# These live in `DinosaurFur.ovl`, not in ours, and that is fine: vanilla
# `pyroraptor_fur_shell.fgm` carries `UnknownHash_1235537169.tex` and
# `djb2("shell.pshellmap") == 1235537169`, so it resolves a texture in a
# DIFFERENT OVL and renders in game.  The rule is DECLARED ASSET PACKAGE, not
# same OVL - which is why the prefab must list `DinosaurFur`.  Neutralising these
# would leave the fur with no card layout and no fin alpha, silently.
DINOSAURFUR_KEEP = {"shell.pshellmap.tex", "fin.pfinalphatexture.tex"}
```

Add the writer beside `write_fgm`:

```python
def write_fur_fgm(template: Path, destination: Path, pz_fgm: Path,
                  keep: set[str] | None = None) -> list[str]:
    """Write one JWE3 fur FGM from a `DinosaurFur` template.

    Same shape as `write_fgm`, with two differences: it uses `FUR_SLOT_SOURCES`,
    and a dependency named in `keep` is left pointing where the template points
    instead of being neutralised - see `DINOSAURFUR_KEEP`.
    """
    keep = keep if keep is not None else DINOSAURFUR_KEEP
    root = ET.parse(template).getroot()
    root.set("game", GAME)
    sources = pz_dependencies(pz_fgm)
    used: list[str] = []

    for info in root.iter("textureinfo"):
        name = info.get("name", "")
        pz_slot = FUR_SLOT_SOURCES.get(name)
        dependency = sources.get(pz_slot.lower()) if pz_slot else None
        if dependency:
            _set_texture(info, dependency)
            used.append(dependency)
            continue
        existing = info.findtext("dependency_name") or ""
        if existing in keep:
            used.append(existing)
            continue
        if existing:
            _set_rgba(info, UNKNOWN_HASH_NEUTRAL)

    destination.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(destination, encoding="utf-8", xml_declaration=False)
    return used
```

- [ ] **Step 4: Run it and watch it pass**

Run: `python -m pytest tests/test_fur_fgm.py -q`
Expected: PASS, 5 passed

- [ ] **Step 5: Stop dropping the cards, and stage the fur**

In `build_aardvark.py`, replace the `DROP_MATERIALS` assignment with:

```python
# Nothing is dropped any more.  `FurBase` is the ANIMAL - measured at 0.99 of the
# model's volume against Skin's 0.31 - and Shell (blend_mode 263) and Fin (6) are
# the cards that make it look like fur.  They are now authored against JWE3's own
# fur shaders rather than deferred.
DROP_MATERIALS: set[str] = set()

# The fur materials, their JWE3 shader, and the DinosaurFur template to start
# from.  `_BaseLayered`, not plain `_Base`: across everything extracted `_Base`
# appears in exactly one file, its own template, while every real species body is
# `_BaseLayered` - and it costs nothing, because every `pLayered_*` slot is a
# constant.
FUR_MATERIALS = (
    ("aardvark_female_fur", "baselayered"),
    ("aardvark_female_fur_shell", "shell"),
    ("aardvark_female_fur_fin", "fin"),
)
DINOSAURFUR_OVL = (r"C:\Program Files (x86)\Steam\steamapps\common"
                   r"\Jurassic World Evolution 3\Win64\ovldata\Content0\Shared"
                   r"\Materials\SharedMaterials\DinosaurFur\DinosaurFur.ovl")
```

Then in `main()`, after the existing material staging loop, add the fur pass. Extract the DinosaurFur templates once and write one FGM per fur material:

```python
    fur_dir = GENERATED / "_dinosaurfur"
    # extract_donor pulls the WHOLE donor OVL into out_dir and short-circuits if
    # the named file is already there, so asking for each template by name is
    # cheap and says plainly which three we depend on.
    for _prefix, template_stem in FUR_MATERIALS:
        materials.extract_donor(COBRA, Path(DINOSAURFUR_OVL), fur_dir,
                                "%s.fgm" % template_stem)
    for prefix, template_stem in FUR_MATERIALS:
        pz_fgm = PZ_MATERIAL_SOURCE / ("%s.fgm" % prefix)
        deps = materials.write_fur_fgm(
            fur_dir / ("%s.fgm" % template_stem),
            scenery_src / ("%s.fgm" % prefix), pz_fgm)
        material_entries.add("%s.fgm" % prefix)
        material_entries.update(d for d in deps
                                if d not in materials.DINOSAURFUR_KEEP)
        print("fur material %-30s -> %s.fgm, %d dependencies"
              % (prefix, prefix, len(deps)))
```

Note the census deliberately does NOT expect `DINOSAURFUR_KEEP` entries in our OVL — they ship in `DinosaurFur`.

- [ ] **Step 6: Build and read the gates**

Run: `cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE3 Ports\VLAardvark" && python build_aardvark.py --acl --all-clips`
Expected: three `fur material ...` lines; `packed Aardvark_Female.ovl` with no `MISSING`; four `round trip ... collects`; `SUCCESS`. The model report should now show 0 dropped materials and 0 dropped meshes.

- [ ] **Step 7: Commit**

```bash
git -C "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE 3 Luas\Osteoblast" add tests/test_fur_fgm.py
git -C "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE 3 Luas\Osteoblast" commit -m "Author the three fur FGMs against JWE3's fur shaders

_BaseLayered / _Shell / _Fin, with only three real textures carried from PZ -
everything else is a constant in DinosaurFur's own templates, including all six
pLayered_* slots.

write_fgm neutralises every dependency it cannot map, which would have wiped
pShellMap and pFinAlphaTexture. Those point into DinosaurFur.ovl and that
resolves: vanilla pyroraptor_fur_shell.fgm carries UnknownHash_1235537169 and
djb2(shell.pshellmap) == 1235537169. The rule is declared asset package, not
same OVL, so they are kept."
```

---

### Task 5: the prefab shape

**Files:**
- Modify: `../../JWE3 Ports/VLAardvark/build_aardvark.py` — `visual_prefab()` and `ASSET_PACKAGES`

**Interfaces:**
- Consumes: `ASSET` / `ASSET_DIR` from Task 3.
- Produces: a visual prefab rooted on `BLDG_StaticModel` carrying `AssetPackageProvider` + `AssetPackageLoader`.

Copied from `VLAD_AcrocanthosaurusFemale_Visual`, a shipped working mod that is an animated deco with dinosaur materials and the shared commons — the exact combination this port needs.

- [ ] **Step 1: Replace the visual prefab body**

In `visual_prefab()`, replace the `return {` table with:

```python
    packages = "\n".join("\t\t\t\t'%s'," % p for p in ASSET_PACKAGES)
    return HEADER.format(file=VISUAL, name=VISUAL) + """
-- PropTool uses GetRoot to build the inject the prefabs in ACSE
{name}.GetRoot = function()
    -- Your prefab information goes in here
    return {{
	Prefab = 'BLDG_StaticModel',
	Components = {{
		Transform = {{

		}},
		AssetPackageProvider = {{
			LoaderPath = '.'
		}},
		AssetPackageLoader = {{
			PackageNames = {{
{packages}
			}}
		}},
		ModelSkeleton = {{
			ModelName = '{model}'
		}},
		Model = {{
			ModelName = '{model}'
		}},
		Animation = {{
			AnimName = '{anim}',
			RandomiseStartProp = true
		}},
	}},
	Children = {{

	}},
	Properties = {{
		HitcheckModel = {{
			Default = '{hitcheck}'
		}},
	}}
	}}
end
""".format(name=VISUAL, model=MODEL, packages=packages,
           hitcheck=HITCHECK_MODEL, anim=ANIM_NAME) + FOOTER.format(name=VISUAL)
```

- [ ] **Step 2: Add the dinosaur commons to the package list**

Replace the `ASSET_PACKAGES` assignment:

```python
# Our own package, then the three shared ones a DinosaurFur_* material needs.
# A non-dinosaur base inherits none of them - real dinosaurs get them from the
# DinosaurCore chain - so they are listed here, exactly as
# VLAD_AcrocanthosaurusFemale_Visual does.
ASSET_PACKAGES = (HITCHECK_PACKAGE, ASSET,
                  "LandDinosaurCommon", "SwatchLibrary", "DinosaurFur")
```

- [ ] **Step 3: Gate on the luacheck pass and the packed census**

Run: `cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE3 Ports\VLAardvark" && python build_aardvark.py --acl --all-clips`
Expected: `lua syntax: OK - 4 file(s)`; `packed Main.ovl 4 entries` with no `MISSING`; `SUCCESS`. A luacheck failure here means the prefab table is malformed — `ovl_tool` would otherwise drop the `.lua` silently and still report success.

- [ ] **Step 4: Confirm the prefab really changed base**

Run: `grep -E "Prefab =|AssetPackageLoader|DinosaurFur|RandomiseStartProp" "_generated/Main/vlaardvark.lua"`
Expected: `Prefab = 'BLDG_StaticModel'`, an `AssetPackageLoader` line, `'DinosaurFur',`, and `RandomiseStartProp = true`.

- [ ] **Step 5: Commit**

```bash
git -C "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE 3 Luas\Osteoblast" commit --allow-empty -m "Phase 2 checkpoint: prefab on BLDG_StaticModel with AssetPackageLoader

Copied from VLAD_AcrocanthosaurusFemale_Visual - a shipped working mod that is
an animated deco carrying dinosaur materials and the shared commons. Packages
load through the AssetPackageLoader COMPONENT plus AssetPackageProvider, not the
AssetPackages PROPERTY that BaseSimpleScenery used."
```

---

### Task 6: fur vertex data (spec 2c)

**Files:**
- Modify: `core/pz.py` — `_capture` (~line 77) and the rebuild loop (~line 549), only if the measurement says data is there to carry
- Test: `tests/test_pz_deshare.py` (add to it)

**Interfaces:**
- Consumes: `convert()` from Task 2.
- Produces: no new API. Guarantees `shell_count` survives conversion, and that any per-vertex fur data PZ supplies is carried rather than silently zeroed.

**Why this is its own task:** the Blender addon treats `_fur` and `_fur_shell`
materials as needing one extra UV layer, and packs `fur_length`, `fur_width`,
`fur_clump` per vertex (`plugin/utils/shell.py`, `FUR_VGROUPS`). If the converter
drops that, the shell may render at zero length — invisible fur that looks like a
material bug. `_capture` already lifts `shell_count`; whether it needs to lift
more is a measurement, not an assumption.

- [ ] **Step 1: Measure what the PZ source actually has, with buffers LOADED**

```bash
cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\Cobra Dev\cobra-tools-master"
python -c "
import sys; sys.path.insert(0,'.')
from generated.formats.ms2 import Ms2File
p=r'D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE3 Ports\VLAardvark\_sourceardvark_female_.ms2'
m=Ms2File(); m.load(p, read_bytes=True, read_editable=True)
mo=m.model_infos[0].model
mats=[str(x.name) for x in mo.materials]
for o in mo.objects:
    me=getattr(mo.meshes[int(o.mesh_index)],'mesh',None)
    n=mats[int(o.material_index)]
    if 'fur' not in n.lower(): continue
    print(n, 'shell_count=', getattr(me,'shell_count',None),
          'fur_length=', type(getattr(me,'fur_length',None)).__name__,
          'uvs=', getattr(getattr(me,'uvs',None),'shape',None))
"
```

Read the output and record it in the commit message. **`read_bytes=True,
read_editable=True` is the point of this step** — an earlier probe without them
reported `fur_length=None` on the PZ Aardvark AND on vanilla Pyroraptor, which was
the buffers being unloaded, not missing data. If this run also shows `None`
everywhere including a vanilla model, the apparatus is still wrong; fix it before
concluding anything.

- [ ] **Step 2: Write the failing test**

Append to `tests/test_pz_deshare.py`:

```python
@needs_source
def test_shell_count_survives_conversion(tmp_path):
    """shell_count is how many times the shell surface is re-rendered.

    `_capture` already lifts it and the rebuild sets it, so this pins it against
    a regression: a zeroed shell_count is fur that renders as nothing, and
    nothing is logged.
    """
    from core import pz

    sys.path.insert(0, COBRA)
    from generated.formats.ms2 import Ms2File

    before = Ms2File()
    before.load(PZ_MS2, read_bytes=True, read_editable=True)
    src_counts = sorted(
        int(getattr(getattr(w, "mesh", w), "shell_count", 0))
        for w in before.model_infos[0].model.meshes)

    out = str(tmp_path / "models.ms2")
    pz.convert(PZ_MS2, out, cobra_dir=COBRA, model_name="aardvark_female")

    after = Ms2File()
    after.load(out, read_bytes=True, read_editable=True)
    got_counts = sorted(
        int(getattr(getattr(w, "mesh", w), "shell_count", 0))
        for w in after.model_infos[0].model.meshes)

    # de-share duplicates meshes, so the multiset grows - but every value that
    # appears in the output must have come from the input, and any non-zero
    # shell count in the source must still be present.
    assert set(got_counts) <= set(src_counts)
    assert [c for c in src_counts if c] == [] or any(got_counts)
```

- [ ] **Step 3: Run it and watch it fail or pass**

Run: `cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE 3 Luas\Osteoblast" && python -m pytest tests/test_pz_deshare.py -q -k shell_count`

If it PASSES, `shell_count` already carries and there is nothing to implement —
record that and skip to Step 5. If it FAILS, `_capture`/the rebuild is losing it;
go to Step 4.

- [ ] **Step 4: Carry whatever Step 1 showed is present and Step 3 showed is lost**

Only the fields Step 1 actually found. For each, add it to the dict `_capture`
returns and set it on the rebuilt mesh in the `for (wrapper, _), data in
zip(pairs, captured)` loop beside the existing `mesh.shell_count = data["shell_count"]`.
Re-run Step 3 until it passes.

If Step 1 showed PZ carries no per-vertex fur data at all, do not invent any: the
addon's `FUR_VGROUPS` defaults (`fur_length` 0.5, `fur_width` 0.187508,
`fur_clump` 0.5) are what a Blender author would get, and a first port can ship
without them. Record that decision.

- [ ] **Step 5: Full suite**

Run: `python -m pytest tests/ -q`
Expected: PASS, no failures.

- [ ] **Step 6: Commit**

```bash
git add core/pz.py tests/test_pz_deshare.py
git commit -m "Pin fur vertex data through the conversion

<paste what Step 1 measured, and whether anything had to be carried>

The addon packs fur_length/fur_width/fur_clump per vertex and treats _fur and
_fur_shell as needing an extra UV layer, so losing that would render the shell at
zero length - invisible fur that reads as a material bug."
```

---

### Task 7: install and verify in game

**Files:** none modified — this task runs the build and reads its output.

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Confirm the game is closed**

Run: `tasklist | grep -ci JWE3`
Expected: `0`. The installer refuses a running game, and a half-deleted live mod has cost a recovery before.

- [ ] **Step 2: Back up the live mod**

```bash
LIVE="C:/Program Files (x86)/Steam/steamapps/common/Jurassic World Evolution 3/Win64/ovldata"
cp -r "$LIVE/VLAardvark" "D:/JWE2 Stuff/Cobra Tool Versions/Main Mod Kit/JWE3 Ports/VLAardvark/_install_backup_$(date +%Y%m%d_%H%M%S)"
```

- [ ] **Step 3: Build and install**

Run: `cd "D:\JWE2 Stuff\Cobra Tool Versions\Main Mod Kit\JWE3 Ports\VLAardvark" && python build_aardvark.py --acl --all-clips --install`
Expected: `SUCCESS` and `installed to ...`.

- [ ] **Step 4: Verify what landed**

Run: `find "$LIVE/VLAardvark" -type f | sed "s|.*/VLAardvark/||" | sort`
Expected: `Dinosaurs/Land/Aardvark/Female/Aardvark_Female.ovl` plus one `.aux`; NO `Scenery/` directory; NO `.ovs.anim_*` (animation is self-contained).

- [ ] **Step 5: Re-gate the installed animation bundle**

Extract the installed asset OVL and run the ACL gates against the bundle that is actually on disk:

```bash
cd "D:/JWE2 Stuff/Cobra Tool Versions/Main Mod Kit/Cobra Dev/cobra-tools-master"
python ovl_tool_cmd.py extract "$LIVE/VLAardvark/Dinosaurs/Land/Aardvark/Female/Aardvark_Female.ovl" -o /tmp/check -g "Jurassic World Evolution 3"
```

Expected: `Validating succeeded` AND `Collecting succeeded`, zero `ERROR` lines. A missing `--update-aux` shows up here and nowhere else.

- [ ] **Step 6: In-game test**

Launch the game, place a **PZ Aardvark**.

Expected: it places, plays `restloop01`, and has visible fur.

If the fur renders BLACK, flat or untextured, escalate in this order and re-test one change at a time:
1. Add the `DinosaurMaterial*` component stack to the visual prefab with our own layer/variant/pattern resources.
2. Add it pointing at a vanilla species' resources and declare that species' package too — `VLAD` proves that shape works.
3. Run with `--borrow-materials` to separate a material fault from a base/package fault.

If it does not place or does not animate at all, the fault is the new base or the package list, not the materials — rebuild with `--borrow-materials` to confirm.

- [ ] **Step 7: Record the result**

Update `HANDOFF.md` with what the game did, and the spec's risk 1 with whether `_BaseLayered` needed the `DinosaurMaterial*` stack. Commit.
