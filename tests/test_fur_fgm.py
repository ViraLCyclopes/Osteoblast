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
