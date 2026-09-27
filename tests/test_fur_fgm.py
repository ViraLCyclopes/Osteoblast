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

import pytest

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = os.path.dirname(os.path.dirname(OSTEOBLAST))
VLA = os.path.join(KIT, "JWE3 Ports", "VLAardvark")

# VLAardvark is a separate, non-git mod folder beside this repo, so it may simply
# not be there. Import it the skipping way: a bare module-scope `import
# materials` turns its absence into a COLLECTION ERROR, which takes the rest of
# this repo's suite down with it.
if os.path.isdir(VLA) and VLA not in sys.path:
    sys.path.insert(0, VLA)
materials = pytest.importorskip(
    "materials", reason="the VLAardvark mod folder is not present")

PZ_SHELL = os.path.join(VLA, "_source", "aardvark_female_fur_shell.fgm")
needs_source = pytest.mark.skipif(not os.path.isfile(PZ_SHELL),
                                  reason="PZ fur FGMs not present")

# Shaped like the REAL extracted `DinosaurFur/shell.fgm`: the two base slots are
# present as RGBA constants with no dependency, which is the branch that made the
# missing required-slot guard matter.
SHELL_TEMPLATE = """<FgmHeader shader_name="DinosaurFur_Vanilla_Shell" game="Planet Zoo">
\t<textures>
\t\t<textureinfo name="pBaseDiffuseTexture" dtype="FgmDtype.RGBA">
\t\t\t<value><rgba r="127" g="127" b="127" a="255" /></value>
\t\t</textureinfo>
\t\t<textureinfo name="pBaseNormalTexture" dtype="FgmDtype.RGBA">
\t\t\t<value><rgba r="127" g="127" b="255" a="255" /></value>
\t\t</textureinfo>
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

# A PZ fur FGM that names none of the slots FUR_SLOT_SOURCES maps, which is what a
# future animal ported from a differently-authored PZ material looks like.
PZ_UNMAPPABLE = """<FgmHeader shader_name="FurShell" game="Planet Zoo">
\t<textures>
\t\t<textureinfo name="pSomethingElse" dtype="FgmDtype.TEXTURE">
\t\t\t<value><texindex array_index="0" /></value>
\t\t\t<dependency_name>other.psomethingelse.tex</dependency_name>
\t\t</textureinfo>
\t</textures>
</FgmHeader>
"""


def slot(path, name):
    for info in ET.parse(path).getroot().iter("textureinfo"):
        if info.get("name") == name:
            return info
    raise AssertionError(f"no slot {name}")


def template_at(tmp_path, text=SHELL_TEMPLATE):
    path = tmp_path / "shell.fgm"
    path.write_text(text, encoding="utf-8")
    return path


@needs_source
def test_shell_map_is_kept_not_neutralised(tmp_path):
    out = tmp_path / "out.fgm"
    used = materials.write_fur_fgm(template_at(tmp_path), out, PZ_SHELL,
                                   keep={"shell.pshellmap.tex"})
    kept = slot(out, "pShellMap")
    assert kept.findtext("dependency_name") == "shell.pshellmap.tex"
    assert kept.get("dtype") == "FgmDtype.TEXTURE"
    assert "shell.pshellmap.tex" in used


@needs_source
def test_an_unkept_unmappable_dependency_still_becomes_a_constant(tmp_path):
    out = tmp_path / "out.fgm"
    materials.write_fur_fgm(template_at(tmp_path), out, PZ_SHELL,
                            keep={"shell.pshellmap.tex"})
    dropped = slot(out, "pLayered_DiffuseTexture")
    assert dropped.get("dtype") == "FgmDtype.RGBA"
    assert dropped.findtext("dependency_name") in (None, "")


@needs_source
def test_the_base_slots_are_remapped_from_the_pz_fgm(tmp_path):
    out = tmp_path / "out.fgm"
    materials.write_fur_fgm(template_at(tmp_path), out, PZ_SHELL,
                            keep={"shell.pshellmap.tex"})
    ao = slot(out, "pBaseAOTexture")
    # PZ's own pAOTexture dependency, whatever it is named
    pz = materials.pz_dependencies(PZ_SHELL)
    assert ao.findtext("dependency_name") == pz["paotexture"]
    assert ao.get("dtype") == "FgmDtype.TEXTURE"


def test_an_unbindable_base_slot_raises_instead_of_shipping_grey(tmp_path):
    """The failure this guards is silent: nothing is missing from the OVL, a
    BINDING is missing, so the fur just renders the template's flat grey."""
    pz = tmp_path / "pz.fgm"
    pz.write_text(PZ_UNMAPPABLE, encoding="utf-8")
    with pytest.raises(RuntimeError, match="pBaseDiffuseTexture"):
        materials.write_fur_fgm(template_at(tmp_path), tmp_path / "out.fgm", pz,
                                keep={"shell.pshellmap.tex"})


@needs_source
def test_a_renamed_shell_map_raises_instead_of_being_neutralised(tmp_path):
    """A JWE3 patch that renames `shell.pshellmap` must not fail silently.

    Without this, the renamed dependency simply misses the keep list, falls into
    the neutralise branch and the fur loses its card layout with nothing logged.
    """
    renamed = SHELL_TEMPLATE.replace("shell.pshellmap.tex",
                                     "shell.pshellmapv2.tex")
    with pytest.raises(RuntimeError, match="pShellMap"):
        materials.write_fur_fgm(template_at(tmp_path, renamed),
                                tmp_path / "out.fgm", PZ_SHELL,
                                keep={"shell.pshellmap.tex"})


def test_the_fur_slot_map_covers_the_three_base_slots():
    assert materials.FUR_SLOT_SOURCES == {
        "pBaseDiffuseTexture": "pbasecolourandmasktexture",
        "pBaseNormalTexture": "pnormaltexture",
        "pBaseAOTexture": "paotexture",
    }


def test_the_keep_list_names_the_two_dinosaurfur_textures():
    assert materials.DINOSAURFUR_KEEP == {
        "shell.pshellmap.tex", "fin.pfinalphatexture.tex"}


LAYERED_TEMPLATE = """<FgmHeader shader_name="DinosaurFur_Vanilla_BaseLayered" game="Planet Zoo">
\t<textures>
\t\t<textureinfo name="pBaseDiffuseTexture" dtype="FgmDtype.RGBA">
\t\t\t<value><rgba r="127" g="127" b="127" a="255" /></value>
\t\t</textureinfo>
\t\t<textureinfo name="pBaseNormalTexture" dtype="FgmDtype.RGBA">
\t\t\t<value><rgba r="127" g="127" b="255" a="255" /></value>
\t\t</textureinfo>
\t\t<textureinfo name="pBaseAOTexture" dtype="FgmDtype.TEXTURE">
\t\t\t<value><texindex array_index="0" /></value>
\t\t\t<dependency_name>donor.pbaseaotexture.tex</dependency_name>
\t\t</textureinfo>
\t\t<textureinfo name="pLayered_BlendWeights" dtype="FgmDtype.RGBA">
\t\t\t<value><rgba r="0" g="0" b="0" a="0" /></value>
\t\t</textureinfo>
\t</textures>
\t<attributes>
\t\t<attribinfo name="pLayered_LayerCount" dtype="FgmDtype.INT">
\t\t\t<value>0</value>
\t\t</attribinfo>
\t</attributes>
</FgmHeader>
"""


@needs_source
def test_a_layered_shader_with_no_layer_set_raises(tmp_path):
    """GAME-OBSERVED 2026-09-27: this shipped and the fur body rendered BLACK.

    `DinosaurFur_Vanilla_BaseLayered` composites a LAYER SET over the base.
    Vanilla Pyroraptor binds `pLayered_BlendWeights` to a real array texture and
    sets `pLayered_LayerCount = 8` / `BlendWeightBatchCount = 4`. DinosaurFur's
    bare template is a skeleton: LayerCount 0, blend weights a constant. With no
    layers there is nothing to composite and the surface renders black, silently -
    the OVL packs, collects and round-trips clean.

    A deco has no species layer set, so the right shader is the non-layered
    `DinosaurFur_Vanilla_Base`. This guard exists so reaching for the layered one
    fails loudly at build time instead.
    """
    template = tmp_path / "baselayered.fgm"
    template.write_text(LAYERED_TEMPLATE, encoding="utf-8")
    with pytest.raises(RuntimeError, match="pLayered_LayerCount|layer set"):
        materials.write_fur_fgm(template, tmp_path / "out.fgm", PZ_SHELL,
                                keep={"shell.pshellmap.tex"})
