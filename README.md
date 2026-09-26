# Osteoblast

Converts a JWE2 (MS2 **v52**) model into a native JWE3 (**v55**) one.

An *osteoblast* is the cell that lays down new bone on an existing scaffold.
This lays down a JWE3 skeleton on JWE2 geometry.

## Why this is not a header bump

JWE3 changed three things inside the model, so the geometry is decoded, every
version-dependent field is rebuilt, and all four mesh buffers are regenerated:

* the **bone-parent field width** (ubyte to ushort);
* the **vertex flag bit positions**;
* the **TriChunk bounds and index metadata**.

Writing a v55 header over v52 buffers produces a file that validates as an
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

* version is v55;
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

`inspect` is read-only and reports what would change — version, model count,
how many bones still hold 255, how many collision volumes are wrong:

    file                                        ver  models  stale255  badBounds
    bldg_i_rex_paddock_concept_.ms2             52   1       7         0   <- convertible
    bldg_i_rex_paddock_concept_navigation_.ms2  52   1       1         1   <- convertible

`run` converts and verifies. Files already at v55 are skipped, not rewritten.

## Status

The conversion is **game-verified** for the Indominus Rex Paddock buildings:
they render upright and place correctly in JWE3. That is the whole of the
evidence — it has not been exercised over a broad range of JWE2 models, and
rigged or animated meshes in particular are untested. Convert, then look at the
result in game before shipping it.
