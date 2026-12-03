# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the colour-tinted icons Blenda 4D shows in its own columns (a developer tool, not part of the add-on).

    python3 tools/tint_icons.py [--size 64] [--blender /path/to/Blender]

What it does:
  1. Asks a headless Blender (factory settings, scratch config) which icons the create column and the Object Manager
     use, group by group (it reads bars.GROUPS after every feature module has registered), so buttons added by any
     module are picked up. Without a Blender it uses the table FALLBACK below.
  2. Downloads each of those icons' SVG from Blender's own source (release/datafiles/icons_svg, the release branch in
     BRANCH), replaces the white fill with the group's colour (opacity attributes are kept) and rasterises it with
     rsvg-convert to blenda4d/icons/<icon name>__<group>.png.
  3. Copies the tool column's large tool icons (Blender's datafiles/icons/*.dat triangle files from the installed
     Blender) with their accent colour changed to the column's colour, to blenda4d/icons/<tool icon>__<group>.dat.
  4. Draws the three axis letters for the command palette (X, Y, Z with a coloured bar under each), and the Object
     Manager's visibility dots (grey: as the parent, green: always shown, red: hidden).
Re-runnable: files are rewritten in place; files no longer used are removed. Downloads are cached in the system temp folder.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "blenda4d", "icons")
CACHE = os.path.join(tempfile.gettempdir(), "blenda4d_icon_cache")
BRANCH = "blender-v5.2-release"
SVG_URL = "https://projects.blender.org/blender/blender/raw/branch/{branch}/release/datafiles/icons_svg/{name}.svg"
BLENDER = "/Applications/Blender.app/Contents/MacOS/Blender"
RSVG = shutil.which("rsvg-convert") or "/opt/homebrew/bin/rsvg-convert"

# The colour hierarchy (sampled from the private layout's columns). Groups not listed keep Blender's plain icons.
COLOURS = {
    "shapes": "#6fd3d9", "splines": "#6fd3d9", "text": "#6fd3d9",           # things you build from: cyan
    "polygon": "#93b1b4",                                                 # editable polygon objects: muted grey-cyan
    "generators": "#8fd36a", "volume": "#8fd36a",                         # objects that make geometry: green
    "deformers": "#a690e6", "effectors": "#a690e6",                       # objects that change others: violet
    "moclone": "#ee9cc8", "fields": "#ee9cc8",                            # cloning and fields: pink
    "null": "#c8cfe8", "environment": "#c8cfe8", "camera": "#c8cfe8", "lights": "#c8cfe8",   # scene: pale lavender
    "spline_tools": "#f5b355",                                            # tool column accents: orange
    "model": "#f5b355",                                                   # the Modeling tab's commands: orange
    "mesh_tools": "#b3b3b3",                                              # tool column accents: grey
}
AXIS = {"x": "#e0605f", "y": "#7fcb6f", "z": "#5f88d8"}
LETTER = "#d1d1d1"

# Object Manager: plain Blender object types that get a group colour (primitives and module kinds come from GROUPS).
OM_TYPES = {"MESH": "polygon", "CURVE": "splines", "FONT": "text", "EMPTY": "null", "LIGHT": "lights", "CAMERA": "camera",
            "META": "generators", "VOLUME": "volume"}

# The tool column (bars.MODES_TOOLS): which tool icons get which accent colour. Others stay Blender's own.
TOOLS = {"ops.curve.pen": "spline_tools", "ops.curve.draw": "spline_tools", "ops.mesh.knife_tool": "spline_tools",
         "ops.gpencil.draw": "spline_tools", "ops.view3d.ruler": "spline_tools",
         "ops.mesh.extrude_region_move": "mesh_tools", "ops.mesh.inset": "mesh_tools", "ops.mesh.bevel": "mesh_tools",
         "ops.mesh.polybuild_hover": "mesh_tools", "ops.mesh.loopcut_slide": "mesh_tools"}
TOOL_ACCENT = (117, 255, 175)      # the accent colour Blender's tool icons use

# the Render Queue's toolbar (render_queue.py): Start in green, Remove in red
QUEUE = {"play": ("play", "#6fd36a"), "x": ("panel_close", "#e0605f")}     # name: (Blender's SVG, colour)
QUEUE["done"] = ("checkmark", "#6fd36a")                                      # the Render Queue's finished job
QUEUE_DOTS = {"rendering": "#f2c744", "failed": "#e2463b", "waiting": "#8c8c8c"}   # its other results, as plain dots

# the Modeling tab's commands (modeltools.py): Blender icons in the "model" colour
MODEL = ("snap_face", "linked", "automerge_on", "automerge_off", "fullscreen_exit", "mod_subsurf", "mod_decim", "mod_triangulate", "mesh_grid")

FALLBACK = {   # used only when no Blender is found
    "null": ["EMPTY_AXIS", "OUTLINER_OB_EMPTY"], "splines": ["CURVE_BEZCURVE", "CURVE_BEZCIRCLE"],
    "shapes": ["MESH_CUBE", "MESH_UVSPHERE"], "text": ["OUTLINER_OB_FONT"], "generators": ["MOD_SUBSURF"],
    "deformers": ["MOD_SIMPLEDEFORM"], "moclone": ["MOD_ARRAY"], "camera": ["OUTLINER_OB_CAMERA"], "lights": ["LIGHT_POINT"],
}

_ASK = r'''
import sys, json
sys.path.insert(0, ROOT)
import blenda4d
from blenda4d import bars, kinds, managers
bars.register()
kinds.register()
uses = {}
for group, members in bars.GROUPS.items():
    for m in members:
        uses.setdefault(group, set()).add(m[1])
for k, icon in managers.PRIM_ICON.items():
    uses.setdefault("shapes", set()).add(icon)
for t, group in OM_TYPES.items():
    uses.setdefault(group, set()).add(managers.TYPE_ICON[t])
for icon in ("LIGHT_POINT", "LIGHT_SUN", "LIGHT_SPOT", "LIGHT_AREA", "LIGHT"):
    uses.setdefault("lights", set()).add(icon)
json.dump({g: sorted(i for i in s if i and i != "NONE") for g, s in uses.items()}, open(OUTFILE, "w"))
'''


def ask_blender(blender):
    with tempfile.TemporaryDirectory() as tmp:
        outfile = os.path.join(tmp, "uses.json")
        script = os.path.join(tmp, "ask.py")
        with open(script, "w") as f:
            f.write(f"ROOT = {ROOT!r}\nOUTFILE = {outfile!r}\nOM_TYPES = {OM_TYPES!r}\n" + _ASK)
        env = dict(os.environ, BLENDER_USER_CONFIG=os.path.join(tmp, "cfg"), BLENDER_USER_SCRIPTS=os.path.join(tmp, "scripts"))
        subprocess.run([blender, "-b", "--factory-startup", "--python", script], env=env, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        if not os.path.exists(outfile):
            return None
        with open(outfile) as f:
            return json.load(f)


def svg_source(name):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name + ".svg")
    if not os.path.exists(path):
        url = SVG_URL.format(branch=BRANCH, name=name)
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                data = r.read()
        except Exception:
            try:
                with urllib.request.urlopen(url.replace("branch/" + BRANCH, "branch/main"), timeout=30) as r:
                    data = r.read()
            except Exception:
                return None
        if not data.lstrip().startswith(b"<svg"):
            return None
        with open(path, "wb") as f:
            f.write(data)
    with open(path, encoding="utf-8") as f:
        return f.read()


_WHITE = re.compile(r'(fill\s*[:=]\s*"?)(#fff(?:fff)?|white)\b', re.I)


def tint_svg(svg, colour):
    return _WHITE.sub(lambda m: m.group(1) + colour, svg)


def rasterise(svg_text, out_png, size):
    with tempfile.NamedTemporaryFile("w", suffix=".svg", delete=False) as f:
        f.write(svg_text)
        tmp = f.name
    try:
        subprocess.run([RSVG, "-w", str(size), "-h", str(size), "--keep-aspect-ratio", "-o", out_png, tmp], check=True)
    finally:
        os.unlink(tmp)


def recolour_dat(path, out, accent):
    """Write a copy of one of Blender's tool icon files with its accent colour replaced (loaded at run time with
    bpy.app.icons.new_triangles_from_file, so it is drawn as crisp triangles at the tool column's size)."""
    with open(path, "rb") as f:
        d = bytearray(f.read())
    if d[:3] != b"VCO":
        return False
    n = (len(d) - 8) // 18
    rgb = bytes(int(accent[i:i + 2], 16) for i in (1, 3, 5))
    for c in range(8 + n * 6, 8 + n * 18, 4):
        if tuple(d[c:c + 3]) == TOOL_ACCENT:
            d[c:c + 3] = rgb
    with open(out, "wb") as f:
        f.write(d)
    return True


def dat_to_svg(path, accent):
    """One of Blender's tool icon files (triangles with a colour per corner) as an SVG, accent colour replaced."""
    with open(path, "rb") as f:
        d = f.read()
    if d[:3] != b"VCO":
        return None
    n = (len(d) - 8) // 18
    coords = d[8:8 + n * 6]
    cols = d[8 + n * 6:8 + n * 18]
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" shape-rendering="geometricPrecision">']
    for t in range(n):
        pts = [(coords[t * 6 + 2 * k], 255 - coords[t * 6 + 2 * k + 1]) for k in range(3)]
        r, g, b, a = cols[t * 12:t * 12 + 4]
        if (r, g, b) == TOOL_ACCENT and accent:
            r, g, b = (int(accent[i:i + 2], 16) for i in (1, 3, 5))
        p = " ".join(f"{x},{y}" for x, y in pts)
        # a hairline stroke in the same colour closes the seams between neighbouring triangles
        parts.append(f'<polygon points="{p}" fill="rgb({r},{g},{b})" stroke="rgb({r},{g},{b})" stroke-width="0.6" '
                     f'stroke-linejoin="round" fill-opacity="{a / 255:.3f}" stroke-opacity="{a / 255:.3f}"/>')
    parts.append("</svg>")
    return "\n".join(parts)


# Blenda's own drawings, in place of a Blender icon: the Sky is a dome (Blender's world icon is a globe)
OWN = {"world__environment": (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><defs><linearGradient id="g" x1="0.2" y1="0" x2="0.9" y2="1">'
    '<stop offset="0" stop-color="{c}" stop-opacity="0.55"/><stop offset="1" stop-color="{c}" stop-opacity="0.05"/></linearGradient>'
    '</defs><g fill="none" stroke="{c}" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M1.6 10.6 A6.4 6.6 0 0 1 14.4 10.6 A6.4 2.2 0 0 1 1.6 10.6 Z" fill="url(#g)" stroke="none"/>'
    '<path d="M1.6 10.6 A6.4 6.6 0 0 1 14.4 10.6" stroke-width="1.15"/>'
    '<path d="M1.6 10.6 A6.4 2.2 0 0 0 14.4 10.6" stroke-width="1.15"/>'
    '<path d="M1.6 10.6 A6.4 2.2 0 0 1 14.4 10.6" stroke-width="0.6" stroke-opacity="0.55"/>'
    '<path d="M8 4 C4.9 5.4 4.2 9 4.6 12.4 M8 4 C11.1 5.4 11.8 9 11.4 12.4" stroke-width="0.75" stroke-opacity="0.85"/>'
    '</g></svg>'),
       # Cyc Wall: a studio backdrop, a floor that bends up into a wall (Blender's grid icon said nothing about it)
       "mesh_grid__shapes": (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><defs><linearGradient id="g" x1="0" y1="1" x2="0.3" y2="0">'
    '<stop offset="0" stop-color="{c}" stop-opacity="0.5"/><stop offset="1" stop-color="{c}" stop-opacity="0.08"/></linearGradient>'
    '</defs><g fill="none" stroke="{c}" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M1.3 14.6 L4.1 10.9 Q5.6 8.9 5.6 6.4 V1.4 H14.7 V6.4 Q14.7 8.9 13.2 10.9 L10.4 14.6 Z" fill="url(#g)" stroke="none"/>'
    '<path d="M1.3 14.6 L4.1 10.9 Q5.6 8.9 5.6 6.4 V1.4" stroke-width="1.15"/>'
    '<path d="M10.4 14.6 L13.2 10.9 Q14.7 8.9 14.7 6.4 V1.4" stroke-width="1.15"/>'
    '<path d="M1.3 14.6 H10.4 M5.6 1.4 H14.7" stroke-width="1.15"/>'
    '<path d="M2.75 12.7 H11.85 M4.6 9.6 H13.7 M5.6 5.2 H14.7" stroke-width="0.6" stroke-opacity="0.6"/>'
    '</g></svg>'),
       # Teapot: the Utah teapot side on, spout to the right (the slot is Blender's monkey icon, never shown)
       "mesh_monkey__shapes": (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><defs><linearGradient id="g" x1="0.2" y1="0" x2="0.8" y2="1">'
    '<stop offset="0" stop-color="{c}" stop-opacity="0.55"/><stop offset="1" stop-color="{c}" stop-opacity="0.08"/></linearGradient>'
    '</defs><g fill="none" stroke="{c}" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M4.3 6.4 Q3.2 9.6 4.6 12.2 Q5.4 13.6 8 13.6 Q10.6 13.6 11.4 12.2 Q12.8 9.6 11.7 6.4 Z" fill="url(#g)" stroke="none"/>'
    '<path d="M4.3 6.4 Q3.2 9.6 4.6 12.2 Q5.4 13.6 8 13.6 Q10.6 13.6 11.4 12.2 Q12.8 9.6 11.7 6.4 Z" stroke-width="1.15"/>'
    '<path d="M4.9 6.4 Q5.6 4.5 8 4.5 Q10.4 4.5 11.1 6.4" stroke-width="1.0"/>'
    '<path d="M7.1 4.4 Q7.1 3 8 3 Q8.9 3 8.9 4.4" stroke-width="0.9"/>'
    '<path d="M4.1 7.6 Q1.2 7.2 1.3 9.4 Q1.5 11.3 4.2 11.4" stroke-width="1.0"/>'
    '<path d="M12.1 10.4 Q13.6 9.8 14.1 6.6 L15 5.9" stroke-width="1.0"/>'
    '<path d="M4 9.4 H12" stroke-width="0.6" stroke-opacity="0.6"/>'
    '</g></svg>'),
       # Text: a capital T (Blender's text icon is a lower-case a)
       "outliner_ob_font__text": (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path fill="{c}" d="M2 1.6 H14 V5.2 H12.9 '
    'Q12.7 3.4 11 3.3 H9 V12.6 Q9 13.4 10.4 13.5 V14.4 H5.6 V13.5 Q7 13.4 7 12.6 V3.3 H5 Q3.3 3.4 3.1 5.2 H2 Z"/></svg>')}
LETTERS = {   # simple stroked capitals on a 16 x 16 grid, a coloured bar under each
    "x": "M4 1.5 L12 11.5 M12 1.5 L4 11.5", "y": "M4 1.5 L8 7 L12 1.5 M8 7 L8 11.5", "z": "M4 1.5 L12 1.5 L4 11.5 L12 11.5"}


DOTS = {"default": "#8c8c8c", "on": "#45c85a", "off": "#e2463b"}   # the Object Manager's visibility dots


def dots_svg(top, bottom):
    """Two dots on top of each other, as in an Object Manager row: the viewport's above, the render's below."""
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
            f'<circle cx="8" cy="4.6" r="2.4" fill="{top}"/><circle cx="8" cy="11.4" r="2.4" fill="{bottom}"/></svg>')


def queue_dot_svg(colour):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="4.2" fill="{colour}"/></svg>'


# The Layer Manager's switches (layers_ui.py), our own drawings on a 16 x 16 grid in its measured style: thin light-grey
# line icons (#9a9a9a) on the dark rows; a switch that is off is dimmed, View and Render turn red and get a slash, and
# Solo and Locked light up orange when they are on (their off state is the plain grey).
LAY_GREY, LAY_DIM, LAY_RED, LAY_ORANGE = "#9a9a9a", "#4e4e4e", "#e0605a", "#f0a33a"
_LAY_GLYPH = {
    "solo": '<circle cx="8" cy="8" r="6" fill="{f}" stroke="{c}" stroke-width="1.2"/>'
            '<path d="M10.2 5.6 Q9.6 4.6 8 4.6 Q5.8 4.6 5.8 6.3 Q5.8 7.6 8 8 Q10.3 8.4 10.3 9.8 Q10.3 11.4 8 11.4 '
            'Q6.3 11.4 5.7 10.3" fill="none" stroke="{t}" stroke-width="1.3" stroke-linecap="round"/>',
    "view": '<path d="M1.2 8 Q8 1.8 14.8 8 Q8 14.2 1.2 8 Z" fill="none" stroke="{c}" stroke-width="1.3" '
            'stroke-linejoin="round"/><circle cx="8" cy="8" r="2.4" fill="{c}"/>',
    "render": '<rect x="2" y="6.2" width="12" height="7.6" rx="0.8" fill="{c}"/>'
              '<path d="M2 4.6 L13.4 2.2 L13.8 3.9 L2.4 6.3 Z" fill="{c}"/>'
              '<path d="M5 3.9 L6.4 5.6 M8.6 3.1 L10 4.8" stroke="#2a2a2a" stroke-width="0.9"/>',
    "manager": '<path d="M3 2 V13 M3 6 H7 M3 10.5 H7" fill="none" stroke="{c}" stroke-width="1.3"/>'
               '<rect x="8" y="4.8" width="6" height="2.4" fill="{c}"/><rect x="8" y="9.3" width="6" height="2.4" '
               'fill="{c}"/><rect x="1.6" y="1" width="3" height="2.4" fill="{c}"/>',
    "locked_off": '<rect x="3" y="7.4" width="10" height="7" rx="0.8" fill="none" stroke="{c}" stroke-width="1.3"/>'
                  '<path d="M5.4 7.4 V5 Q5.4 2.2 8 2.2 Q10.4 2.2 10.6 4.4" fill="none" stroke="{c}" '
                  'stroke-width="1.3" stroke-linecap="round"/>',
    "locked_on": '<rect x="3" y="7.4" width="10" height="7" rx="0.8" fill="{c}"/>'
                 '<path d="M5.4 7.4 V5 Q5.4 2.2 8 2.2 Q10.6 2.2 10.6 5 V7.4" fill="none" stroke="{c}" '
                 'stroke-width="1.3"/>',
    "animation": '<rect x="3.5" y="1.5" width="9" height="13" fill="{c}"/>'
                 + "".join(f'<rect x="{x}" y="{y}" width="1.4" height="1.5" fill="#2a2a2a"/>'
                           for x in (4.1, 10.5) for y in (2.5, 5.3, 8.1, 10.9)),
    "generators": '<rect x="1.8" y="5.6" width="6.6" height="6.6" fill="none" stroke="{c}" stroke-width="1.3"/>'
                  '<rect x="7.6" y="3.8" width="6.6" height="6.6" fill="{c}"/>',
    "deformers": '<path d="M2.4 13.6 Q2.4 5 10 3 L13.6 2.4 L14 5.6 L10.6 6.4 Q5.8 7.8 5.8 13.6 Z" fill="{c}"/>',
    "expressions": '<path d="M6 2 Q3.6 2 3.6 4.4 V6.6 Q3.6 8 2 8 Q3.6 8 3.6 9.4 V11.6 Q3.6 14 6 14 '
                   'M10 2 Q12.4 2 12.4 4.4 V6.6 Q12.4 8 14 8 Q12.4 8 12.4 9.4 V11.6 Q12.4 14 10 14" '
                   'fill="none" stroke="{c}" stroke-width="1.3"/>',
    "xref": '<g fill="none" stroke="{c}" stroke-width="1.3"><rect x="1.4" y="6.2" width="8" height="4.6" rx="2.3" '
            'transform="rotate(-40 5.4 8.5)"/><rect x="6.6" y="5.2" width="8" height="4.6" rx="2.3" '
            'transform="rotate(-40 10.6 7.5)"/></g>',
    "new": '<path d="M8 2.5 V13.5 M2.5 8 H13.5" stroke="{c}" stroke-width="1.6" stroke-linecap="round"/>',
    "delete": '<path d="M3 4.2 H13 M6.2 4.2 V2.6 H9.8 V4.2" fill="none" stroke="{c}" stroke-width="1.3"/>'
              '<path d="M4.2 5.6 H11.8 L11.2 14 H4.8 Z" fill="none" stroke="{c}" stroke-width="1.3" '
              'stroke-linejoin="round"/><path d="M6.6 7.4 V12 M9.4 7.4 V12" stroke="{c}" stroke-width="1.1"/>',
}
SLASH = '<path d="M2.4 13.6 L13.6 2.4" stroke="{c}" stroke-width="1.6" stroke-linecap="round"/>'


def layer_icons():
    """name -> SVG text of every Layer Manager icon (lay_<switch>_<on|off>__layers, lay_new, lay_delete)."""
    wrap = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">{}</svg>'
    out = {}
    for key in ("solo", "view", "render", "manager", "locked", "animation", "generators", "deformers",
                "expressions", "xref"):
        for on in (True, False):
            if key == "solo":
                body = _LAY_GLYPH["solo"].format(f=LAY_ORANGE if on else "none", c=LAY_ORANGE if on else LAY_GREY,
                                                 t="#2a2a2a" if on else LAY_GREY)
            elif key == "locked":
                body = _LAY_GLYPH["locked_on" if on else "locked_off"].format(c=LAY_ORANGE if on else LAY_GREY)
            elif key in ("view", "render"):
                c = LAY_GREY if on else LAY_RED
                body = _LAY_GLYPH[key].format(c=c) + ("" if on else SLASH.format(c=c))
            else:
                body = _LAY_GLYPH[key].format(c=LAY_GREY if on else LAY_DIM)
            out[f"lay_{key}_{'on' if on else 'off'}__layers"] = wrap.format(body)
    out["lay_new__layers"] = wrap.format(_LAY_GLYPH["new"].format(c="#c8c8c8"))
    out["lay_delete__layers"] = wrap.format(_LAY_GLYPH["delete"].format(c="#c8c8c8"))
    return out


KEEP = {"phong__om.png"}             # drawn by hand (the Object Manager's Phong tag, from the private kit's own icons): kept as is


def letter_svg(axis):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="{LETTERS[axis]}" fill="none" '
            f'stroke="{LETTER}" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<rect x="3.5" y="13.6" width="9" height="1.4" rx="0.4" fill="{AXIS[axis]}"/></svg>')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", type=int, default=64)
    ap.add_argument("--blender", default=BLENDER)
    ap.add_argument("--only", choices=("layers",), help="draw only this set (nothing is downloaded or removed)")
    args = ap.parse_args()
    if args.only == "layers":
        for name, svg in layer_icons().items():
            rasterise(svg, os.path.join(OUT, name + ".png"), args.size)
        print(f"{len(layer_icons())} layer icons in {OUT}")
        return 0
    uses = ask_blender(args.blender) if os.path.exists(args.blender) else None
    if uses is None:
        print("no Blender answer; using the fallback table")
        uses = FALLBACK
    os.makedirs(OUT, exist_ok=True)
    uses = dict(uses, model=list(MODEL))
    made, missing = set(), []
    for group, icons in sorted(uses.items()):
        colour = COLOURS.get(group)
        if not colour:
            continue
        for icon in icons:
            svg = svg_source(icon.lower())
            if svg is None:
                missing.append(icon)
                continue
            name = f"{icon.lower()}__{group}.png"
            rasterise(tint_svg(svg, colour), os.path.join(OUT, name), args.size)
            made.add(name)
    dat_dir = os.path.join(os.path.dirname(os.path.dirname(args.blender)), "Resources")
    dat_dir = next((os.path.join(dat_dir, v, "datafiles", "icons") for v in sorted(os.listdir(dat_dir))
                    if os.path.isdir(os.path.join(dat_dir, v, "datafiles", "icons"))), None) if os.path.isdir(dat_dir) else None
    for tool, group in TOOLS.items():
        src = os.path.join(dat_dir, tool + ".dat") if dat_dir else ""
        if not os.path.exists(src):
            missing.append(tool)
            continue
        name = f"{tool}__{group}.dat"
        if recolour_dat(src, os.path.join(OUT, name), COLOURS[group]):
            made.add(name)
    for own, svg in OWN.items():
        rasterise(svg.replace("{c}", COLOURS[own.partition("__")[2]]), os.path.join(OUT, own + ".png"), args.size)
        made.add(own + ".png")
    for icon, (source, colour) in QUEUE.items():
        svg = svg_source(source)
        if svg is None:
            missing.append(icon)
            continue
        name = f"{icon}__queue.png"
        rasterise(tint_svg(svg, colour), os.path.join(OUT, name), args.size)
        made.add(name)
    for state, colour in QUEUE_DOTS.items():
        name = f"{state}__queue.png"
        rasterise(queue_dot_svg(colour), os.path.join(OUT, name), args.size)
        made.add(name)
    for axis in AXIS:
        name = f"axis_{axis}__axis.png"
        rasterise(letter_svg(axis), os.path.join(OUT, name), args.size)
        made.add(name)
    for top, c1 in DOTS.items():
        for bottom, c2 in DOTS.items():
            name = f"dots_{top}_{bottom}__om.png"
            rasterise(dots_svg(c1, c2), os.path.join(OUT, name), args.size)
            made.add(name)
    for name, svg in layer_icons().items():
        rasterise(svg, os.path.join(OUT, name + ".png"), args.size)
        made.add(name + ".png")
    made |= KEEP
    for f in os.listdir(OUT):
        if f.endswith((".png", ".dat")) and f not in made:
            os.unlink(os.path.join(OUT, f))
    print(f"{len(made)} icons in {OUT}")
    if missing:
        print("not found (plain Blender icon is used):", ", ".join(sorted(set(missing))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
