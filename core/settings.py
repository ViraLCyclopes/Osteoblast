"""Where cobra-tools lives, and where models are read from and written to.

Nothing is hardcoded to one machine: cobra-tools is looked for in the kit and
beside the tool, and anything detected wrongly can be overridden and is
remembered in `settings.json`.
"""

from __future__ import annotations

import json
import os
import re

SETTINGS_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "settings.json"
)

COBRA_HELP = (
    "cobra-tools not found.\n\n"
    "It is the toolset that reads and writes Cobra engine files; this\n"
    "converter drives its MS2 reader/writer rather than reimplementing them.\n\n"
    "Point Settings at a checkout - the folder holding ovl_tool_cmd.py.\n"
    "Get it from https://github.com/OpenNaja/cobra-tools"
)


def _kit_root() -> str:
    """.../Main Mod Kit, assuming this tool sits in JWE 3 Luas/Osteoblast."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.dirname(os.path.dirname(here))


def detect_cobra() -> str | None:
    """A cobra-tools checkout, preferring the kit's authoritative one.

    The kit keeps several copies and only one is current; the others are stale
    and will corrupt JWE3 model archives, so the authoritative path is tried
    first rather than taking whichever turns up.
    """
    kit = _kit_root()
    candidates = [
        os.path.join(kit, "Cobra Dev", "cobra-tools-master"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "cobra-tools"),
    ]
    for candidate in candidates:
        candidate = os.path.abspath(candidate)
        if os.path.isfile(os.path.join(candidate, "ovl_tool_cmd.py")):
            return candidate
    return None


def steam_libraries() -> list[str]:
    roots = [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Steam"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Steam"),
    ]
    found: list[str] = []
    for root in roots:
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        if os.path.exists(vdf):
            try:
                text = open(vdf, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            for match in re.finditer(r'"path"\s*"([^"]+)"', text):
                path = match.group(1).replace("\\\\", "\\")
                if path not in found:
                    found.append(path)
    for root in roots:
        if os.path.isdir(root) and root not in found:
            found.append(root)
    return found


def detect_game(folder: str) -> str | None:
    for library in steam_libraries():
        candidate = os.path.join(library, "steamapps", "common", folder)
        if os.path.isdir(candidate):
            return candidate
    return None


class Settings:
    def __init__(self) -> None:
        self.cobra_dir: str | None = None
        self.jwe2_root: str | None = None
        self.jwe3_root: str | None = None
        self.last_input: str | None = None
        self.last_output: str | None = None
        self.load()

    def load(self) -> None:
        stored: dict = {}
        if os.path.exists(SETTINGS_FILE):
            try:
                stored = json.load(open(SETTINGS_FILE, encoding="utf-8"))
            except (OSError, ValueError):
                stored = {}
        self.cobra_dir = stored.get("cobra_dir") or detect_cobra()
        self.jwe2_root = stored.get("jwe2_root") or detect_game("Jurassic World Evolution 2")
        self.jwe3_root = stored.get("jwe3_root") or detect_game("Jurassic World Evolution 3")
        self.last_input = stored.get("last_input")
        self.last_output = stored.get("last_output")

    def save(self) -> None:
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as handle:
                json.dump({
                    "cobra_dir": self.cobra_dir,
                    "jwe2_root": self.jwe2_root,
                    "jwe3_root": self.jwe3_root,
                    "last_input": self.last_input,
                    "last_output": self.last_output,
                }, handle, indent=2)
        except OSError:
            pass

    def problems(self) -> list[str]:
        issues: list[str] = []
        if not self.cobra_dir or not os.path.isfile(
                os.path.join(self.cobra_dir, "ovl_tool_cmd.py")):
            issues.append(COBRA_HELP)
        return issues


SETTINGS = Settings()
