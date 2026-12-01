# SPDX-License-Identifier: GPL-3.0-or-later
"""Nulls in their Display Color, as in C4D.

Blender draws an Empty (Blenda's Null) in the theme's colour whatever the object's colour is, so the Display Color on
a Null's Basic page showed nowhere. While Blenda mode is on, each Null whose Display Color is not white is drawn
again over Blender's lines, in that colour, with the same shape and size. A selected Null keeps Blender's own
selection colour, and X-Ray draws it in front as Blender does."""
import math

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

_handle = [None]
_SEG = 32


def _circle(a, b, r=1.0, c=(0.0, 0.0, 0.0)):
    """Line pairs of a circle in the plane of axes a and b (0 = X, 1 = Y, 2 = Z)."""
    out = []
    for i in range(_SEG):
        for k in (i, i + 1):
            t = 2 * math.pi * k / _SEG
            p = list(c)
            p[a] += r * math.cos(t)
            p[b] += r * math.sin(t)
            out.append(tuple(p))
    return out


def _shape(kind):
    """Line pairs of an Empty's display shape at size 1 (Blender's own shapes)."""
    if kind == "PLAIN_AXES":
        return [(-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1)]
    if kind == "ARROWS":
        return [(0, 0, 0), (1, 0, 0), (0, 0, 0), (0, 1, 0), (0, 0, 0), (0, 0, 1)]
    if kind == "SINGLE_ARROW":
        return [(0, 0, 0), (0, 0, 1)]
    if kind == "CIRCLE":
        return _circle(0, 1)
    if kind == "CUBE":
        c = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        return [p for a in c for b in c if a < b and sum(u != v for u, v in zip(a, b)) == 1 for p in (a, b)]
    if kind == "SPHERE":
        return _circle(0, 1) + _circle(0, 2) + _circle(1, 2)
    if kind == "CONE":                                   # Blender's cone: an 8-sided base at Y = 0, tip at Y = 2
        ring = [(math.cos(2 * math.pi * i / 8), 0.0, math.sin(2 * math.pi * i / 8)) for i in range(8)]
        return [p for i in range(8) for p in (ring[i], ring[(i + 1) % 8], ring[i], (0.0, 2.0, 0.0))]
    return []


_SHAPES = {}


def _colored(ob):
    c = ob.color
    return any(abs(v - 1.0) > 1e-3 for v in c[:3])


def _draw():
    ctx = bpy.context
    vl = ctx.view_layer
    space = ctx.space_data
    if vl is None or space is None or not getattr(space, "overlay", None) or not space.overlay.show_overlays:
        return
    if not space.overlay.show_extras:
        return
    sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    region = ctx.region
    sh.uniform_float("viewportSize", (region.width, region.height))
    sh.uniform_float("lineWidth", 1.2 * ctx.preferences.system.ui_line_width_factor
                     if hasattr(ctx.preferences.system, "ui_line_width_factor") else 1.2)
    gpu.state.blend_set("ALPHA")
    for ob in vl.objects:
        if ob.type != "EMPTY" or ob.empty_display_type == "IMAGE" or not _colored(ob):
            continue
        if ob.select_get() or not ob.visible_get():
            continue
        lines = _SHAPES.get(ob.empty_display_type)
        if lines is None:
            lines = _SHAPES[ob.empty_display_type] = _shape(ob.empty_display_type)
        if not lines:
            continue
        mw = ob.matrix_world
        s = ob.empty_display_size
        pts = [mw @ (Vector(p) * s) for p in lines]
        gpu.state.depth_test_set("NONE" if ob.show_in_front else "LESS_EQUAL")
        sh.uniform_float("color", (*ob.color[:3], 1.0))
        batch_for_shader(sh, "LINES", {"pos": pts}).draw(sh)
    gpu.state.depth_test_set("NONE")
    gpu.state.blend_set("NONE")


def register():
    if _handle[0] is None:
        _handle[0] = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")


def unregister():
    if _handle[0] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle[0], "WINDOW")
        _handle[0] = None
