# SPDX-License-Identifier: GPL-3.0-or-later
"""The Layer Manager, drawn in the Attribute Manager's area when its Layers tab is picked (Window > Layer Manager,
Shift+F4).

Top to bottom: a menu bar (Layers, Edit, View), a toolbar (+ makes a layer, the bin on the right deletes the selected
ones), a heading (Name, then one letter per switch), then the layers as a tree: a fold box, the colour swatch, the name
and the switches S V R M L A G D E X (layers.SWITCHES says what each does).

Clicks:
  name           selects (Shift: a range, Ctrl/Cmd: one more or one less); double-click renames in place
  swatch         double-click picks the colour
  switch         flips it; Ctrl/Cmd-click sets the layers under it too; drag across the rows to set them all alike
  empty space    double-click makes a new layer
  drag a name    onto another layer: under it; below the list: to the top; onto the Object Manager or the viewport:
                 the object under the pointer goes on the layer (Ctrl/Cmd: with everything under it)
  drag objects   from the Object Manager onto a layer: they go on it (Ctrl/Cmd: with their children)
  right-click    the layer commands; Delete or Backspace deletes the selected layers
Engine: layers.py. Icons: tools/tint_icons.py (LAYER_ICONS). Colours come from the theme."""
import json
import time

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import inline_edit, roles, layers as L


class State:
    def __init__(self):
        self.hits = []
        self.scroll = 0
        self.top = 0
        self.edit = None              # renaming in place: {"uid", "text", ...}
        self.anchor = 0               # the layer a Shift-click range starts from
        self.color_uid = 0            # the layer whose colour the colour picker shows
        self.drop = None              # (kind, uid) while something is dragged over the manager


S = State()
_handles, _keymaps = [], []
_tex = {}


# --- theme, sizes, drawing -----------------------------------------------------------------------------------------

def _s():
    return bpy.context.preferences.system.ui_scale


def _fs():
    return 12 * _s()


def _theme():
    th = bpy.context.preferences.themes[0]
    ui = th.user_interface
    back = tuple(th.properties.space.back) + (1.0,)
    dark = tuple(max(0.0, c - 0.03) for c in back[:3]) + (1.0,)
    edge = tuple(max(0.0, c - 0.05) for c in back[:3]) + (1.0,)
    text = tuple(ui.wcol_regular.text) + (1.0,)
    dim = tuple(c * 0.55 + b * 0.45 for c, b in zip(text[:3], back[:3])) + (1.0,)
    button = tuple(ui.wcol_tool.inner)
    return {"back": back, "tree": dark, "edge": edge, "text": text, "dim": dim, "button": (*button[:3], 1.0),
            "stripe": (0.02, 0.02, 0.02, 1.0)}


SELECTED_NAME = (1.0, 0.769, 0.18, 1.0)        # the selected layers' names: the Object Manager's selection colour
DROP = (1.0, 0.77, 0.18, 1.0)


def _draw(kind, pts, color):
    sh = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    sh.bind()
    sh.uniform_float("color", color)
    batch_for_shader(sh, kind, {"pos": pts}).draw(sh)
    gpu.state.blend_set("NONE")


def _rect(x0, y0, x1, y1, color):
    _draw("TRI_FAN", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], color)


def _frame(x0, y0, x1, y1, color):
    _draw("LINE_LOOP", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], color)


def _text(x, y, text, color, size=None):
    blf.size(0, size or _fs())
    blf.color(0, *color)
    blf.position(0, x, y, 0)
    blf.draw(0, text)


def _width(text, size=None):
    blf.size(0, size or _fs())
    return blf.dimensions(0, text)[0]


def _clip(text, width):
    if _width(text) <= width:
        return text
    while text and _width(text + "...") > width:
        text = text[:-1]
    return text + "..." if text else ""


def _hit(box, action):
    S.hits.append((box, action))


def _texture(name):
    """A GPU texture of one of Blenda's icons (blenda4d/icons/<name>.png), or None."""
    if name in _tex:
        return _tex[name]
    tex = None
    try:
        import numpy as np
        from . import icons
        p = icons._load().get(name)
        if p is not None:
            w, h = p.image_size
            a = np.empty(w * h * 4, np.float32)
            p.image_pixels_float.foreach_get(a)
            tex = gpu.types.GPUTexture((w, h), format="RGBA16F", data=gpu.types.Buffer("FLOAT", w * h * 4, a))
    except Exception:
        tex = None
    _tex[name] = tex
    return tex


def _icon(name, cx, cy, size, fallback=None, color=None):
    tex = _texture(name)
    if tex is None:
        if fallback:
            _text(cx - _width(fallback, 11 * _s()) / 2, cy - 4 * _s(), fallback, color or (0.6, 0.6, 0.6, 1), 11 * _s())
        return
    h = size / 2
    sh = gpu.shader.from_builtin("IMAGE")
    gpu.state.blend_set("ALPHA")
    sh.bind()
    sh.uniform_sampler("image", tex)
    batch_for_shader(sh, "TRI_FAN", {"pos": [(cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h)],
                                     "texCoord": [(0, 0), (1, 0), (1, 1), (0, 1)]}).draw(sh)
    gpu.state.blend_set("NONE")


def _box(x, cy, s, opened, c):
    h = 4 * s
    _frame(x - h, cy - h, x + h, cy + h, (0.58, 0.58, 0.58, 1.0))
    _rect(x - 2.5 * s, cy - 0.5 * s, x + 2.5 * s, cy + 0.5 * s, c["text"])
    if not opened:
        _rect(x - 0.5 * s, cy - 2.5 * s, x + 0.5 * s, cy + 2.5 * s, c["text"])


# --- layout --------------------------------------------------------------------------------------------------------

MENUS = (("Layers", "BLENDA4D_MT_lm_layers"), ("Edit", "BLENDA4D_MT_lm_edit"), ("View", "BLENDA4D_MT_lm_view"))
ROW, CELL, INDENT = 20, 20, 14


def shown_switches(scene):
    show = scene.b4d_layer_show
    return [sw for sw in L.SWITCHES if sw[1] in show]


def shows(area):
    return area is not None and roles.role(area) == "ATTRIBUTES" and \
        getattr(bpy.context.window_manager, "b4d_right_tab", "") == "LAYERS"


def top_of(region):
    return region.height - int((20 + 14) * _s())


def _name_x(d):
    return (24 + INDENT * d) * _s()


def _menu_bar(w, top, c):
    s = _s()
    bar = 24 * s
    _rect(0, top - bar, w, top, c["back"])
    x = 8 * s
    for name, menu in MENUS:
        tw = _width(name)
        _text(x, top - bar / 2 - 0.35 * _fs(), name, c["text"])
        _hit((x - 6 * s, top - bar, x + tw + 6 * s, top), ("menu", menu))
        x += tw + 16 * s
    _rect(0, top - bar - 1 * s, w, top - bar, c["edge"])
    return top - bar - 1 * s


def _toolbar(w, top, c):
    s = _s()
    band = 30 * s
    _rect(0, top - band, w, top, c["back"])
    y0, y1 = top - band + 3 * s, top - 3 * s
    for cmd, x in (("new", 6 * s), ("delete", w - 32 * s)):
        _rect(x, y0, x + 26 * s, y1, c["button"])
        _icon("lay_new__layers" if cmd == "new" else "lay_delete__layers", x + 13 * s, (y0 + y1) / 2, 18 * s,
              "+" if cmd == "new" else "x", c["text"])
        _hit((x, y0, x + 26 * s, y1), ("tool", cmd))
    _rect(0, top - band - 1 * s, w, top - band, c["edge"])
    return top - band - 1 * s


def _col_x(scene, w):
    """Where the switch columns start: past the longest name, keeping them on screen."""
    s = _s()
    rows = L.tree(scene)
    need = max([_name_x(d) + 18 * s + _width(l.name) for l, d in rows] + [80 * s]) + 14 * s
    cols = len(shown_switches(scene)) * CELL * s
    return max(60 * s, min(need, w - cols - 4 * s))


def _heading(scene, w, top, c, cx0):
    s = _s()
    hh = 18 * s
    _rect(0, top - hh, w, top, c["back"])
    _text(8 * s, top - hh / 2 - 0.35 * _fs(), "Name", c["dim"])
    for i, (key, letter, label, tip) in enumerate(shown_switches(scene)):
        x = cx0 + (i + 0.5) * CELL * s
        _text(x - _width(letter) / 2, top - hh / 2 - 0.35 * _fs(), letter, c["dim"])
        _hit((x - CELL * s / 2, top - hh, x + CELL * s / 2, top), ("head", key))
    return top - hh


def _tree(scene, w, top, c, cx0):
    s = _s()
    rh = ROW * s
    rows = L.tree(scene)
    fit = max(1, int(top / rh))
    S.scroll = max(0, min(S.scroll, max(0, len(rows) - fit)))
    y = top
    sws = shown_switches(scene)
    for i, (lay, d) in list(enumerate(rows))[S.scroll:S.scroll + fit]:
        y0 = y - rh
        cy = (y0 + y) / 2
        if i % 2:                                       # alternating rows, as in the Object Manager
            gpu.state.blend_set("ADDITIVE")
            sh = gpu.shader.from_builtin("UNIFORM_COLOR")
            sh.bind()
            sh.uniform_float("color", c["stripe"])
            batch_for_shader(sh, "TRI_FAN", {"pos": [(0, y0), (w, y0), (w, y), (0, y)]}).draw(sh)
            gpu.state.blend_set("NONE")
        if S.drop == ("layer", lay.uid):
            _frame(1 * s, y0 + 1 * s, w - 1 * s, y - 1 * s, DROP)
        nx = _name_x(d)
        if d:                                           # dotted line to the parent's box, as in the Object Manager
            px = _name_x(d - 1) - 8 * s
            _rect(px, cy, nx - 14 * s, cy + 1 * s, (0.33, 0.33, 0.33, 1.0))
        if L.children(scene, lay.uid):
            _box(nx - 8 * s, cy, s, lay.open, c)
            _hit((nx - 15 * s, y0, nx - 1 * s, y), ("fold", lay.uid))
        _rect(nx, cy - 6 * s, nx + 12 * s, cy + 6 * s, (*lay.color, 1.0))     # the swatch
        _hit((nx - 1 * s, y0, nx + 13 * s, y), ("swatch", lay.uid))
        tx = nx + 18 * s
        if S.edit is not None and S.edit["uid"] == lay.uid:
            inline_edit.draw_field(S.edit, tx - 4 * s, y0 + 2 * s, cx0 - 2 * s, y - 2 * s, tx, _fs(), s)
        else:
            _text(tx, cy - 0.35 * _fs(), _clip(lay.name, cx0 - tx - 4 * s),
                  SELECTED_NAME if lay.select else c["text"])
        _hit((tx - 4 * s, y0, cx0, y), ("name", lay.uid))
        for k, (key, letter, label, tip) in enumerate(sws):
            x = cx0 + (k + 0.5) * CELL * s
            on = getattr(lay, key)
            _icon(f"lay_{key}_{'on' if on else 'off'}__layers", x, cy, 16 * s, letter,
                  (0.9, 0.6, 0.2, 1) if on and key in ("solo", "locked") else c["text"] if on else c["dim"])
            _hit((x - CELL * s / 2, y0, x + CELL * s / 2, y), ("switch", (lay.uid, key)))
        y = y0
    if S.drop == ("top", 0):
        _rect(0, y - 2 * s, w, y, DROP)
    _hit((0, 0, w, y), ("empty", None))


def _draw_all():
    context = bpy.context
    if not shows(context.area) or context.region.type != "WINDOW":
        return
    scene = context.scene
    if not hasattr(scene, "b4d_layers"):
        return
    region = context.region
    s, w = _s(), region.width
    c = _theme()
    S.hits = []
    h = top_of(region)
    S.top = h
    _rect(0, 0, w, h, c["tree"])
    y = _menu_bar(w, h, c)
    y = _toolbar(w, y, c)
    cx0 = _col_x(scene, w)
    y = _heading(scene, w, y, c, cx0)
    _tree(scene, w, y, c, cx0)
    if not len(L.items(scene)):
        _text(10 * s, y - 34 * s, "Double-click here or click + for a new layer", c["dim"])
    _draw_tip(region)


def redraw():
    L.redraw()


# --- hover tips ----------------------------------------------------------------------------------------------------

_tip = {}


def tip_for(action, scene):
    if action is None:
        return None
    kind, arg = action
    sw = {k: (label, tip) for k, _l, label, tip in L.SWITCHES}
    if kind in ("switch", "head"):
        key = arg[1] if kind == "switch" else arg
        label, tip = sw[key]
        more = "  Ctrl/Cmd-click: the layers under it too. Drag down the column to set more layers." if kind == "switch" else ""
        return label, tip + "." + more
    return {"tool": ("New Layer", "Make a new layer") if arg == "new" else ("Delete", "Delete the selected layers"),
            "swatch": ("Color", "Double-click to pick the layer's colour"),
            "name": ("Layer", "Click to select, double-click to rename. Drag onto another layer to put it under it, or "
                              "onto objects in the Object Manager or the viewport to put them on this layer"),
            "fold": ("Fold", "Show or hide the layers under this one"),
            "empty": ("New Layer", "Double-click to make a new layer"),
            "menu": None}.get(kind)


def _set_tip(context, action, x, y):
    if action != _tip.get("action"):
        _tip.clear()
        if action is not None:
            _tip.update(action=action, x=x, y=y, t=time.monotonic())
            bpy.app.timers.register(_tip_tick, first_interval=0.55)
        redraw()


def _tip_tick():
    redraw()
    return None


def _draw_tip(region):
    if not _tip or time.monotonic() - _tip.get("t", 0) < 0.5:
        return
    t = tip_for(_tip.get("action"), bpy.context.scene)
    if not t:
        return
    s = _s()
    title, body = t
    words, lines, line = body.split(), [], ""
    for wd in words:
        if line and _width(line + " " + wd, 11 * s) > 300 * s:
            lines.append(line)
            line = wd
        else:
            line = (line + " " + wd).strip()
    lines.append(line)
    hgt = (20 + 15 * len(lines)) * s
    wid = max([_width(l, 11 * s) for l in lines] + [_width(title, 12 * s)]) + 16 * s
    x = min(_tip["x"] + 12 * s, region.width - wid - 4 * s)
    y = max(hgt + 4 * s, _tip["y"] - 16 * s)
    _rect(x, y - hgt, x + wid, y, (0.11, 0.11, 0.11, 0.97))
    _frame(x, y - hgt, x + wid, y, (0.3, 0.3, 0.3, 1.0))
    _text(x + 8 * s, y - 15 * s, title, (1, 1, 1, 1), 12 * s)
    for i, l in enumerate(lines):
        _text(x + 8 * s, y - (31 + 15 * i) * s, l, (0.88, 0.88, 0.88, 1), 11 * s)


# --- clicks --------------------------------------------------------------------------------------------------------

def _at(x, y):
    for box, action in reversed(S.hits):
        if box[0] <= x <= box[2] and box[1] <= y <= box[3]:
            return action
    return None


_last = [None, 0.0]


def _double(action, event):
    now = time.monotonic()
    dbl = event.value == "DOUBLE_CLICK" or (_last[0] == action and now - _last[1] < 0.45)
    _last[0], _last[1] = (None, 0.0) if dbl else (action, now)
    return dbl


def _select(scene, uid, event):
    rows = [l for l, _d in L.tree(scene)]
    lay = L.find(scene, uid)
    if lay is None:
        return
    if event.shift and S.anchor:
        uids = [l.uid for l in rows]
        if S.anchor in uids:
            a, b = sorted((uids.index(S.anchor), uids.index(uid)))
            for i, l in enumerate(rows):
                l.select = a <= i <= b
            return
    if event.ctrl or event.oskey:
        lay.select = not lay.select
    else:
        for l in L.items(scene):
            l.select = l.uid == uid
    S.anchor = uid


def _push(msg):
    try:
        bpy.ops.ed.undo_push(message=msg)              # an edit made from inside a click is no undo step on its own
    except RuntimeError:
        pass


def _new_layer(context):
    scene = context.scene
    lay = L.new(scene)
    for l in L.items(scene):
        l.select = l.uid == lay.uid
    S.anchor = lay.uid
    _push("New Layer")
    return lay


class BLENDA4D_OT_lm_click(bpy.types.Operator):
    bl_idname = "blenda4d.lm_click"
    bl_label = "Layer Manager Click"
    bl_description = "A click in the Layer Manager"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not shows(context.area):
            return {"PASS_THROUGH"}
        x, y = event.mouse_region_x, event.mouse_region_y
        if y > S.top:
            return {"PASS_THROUGH"}
        action = _at(x, y)
        _tip.clear()
        if action is None:
            return {"PASS_THROUGH"}
        scene = context.scene
        kind, arg = action
        self.what, self.start = action, (event.mouse_x, event.mouse_y)
        if kind == "menu":
            context.window_manager.modal_handler_add(self)       # opens when the button is let go
            return {"RUNNING_MODAL"}
        if kind == "tool":
            if arg == "new":
                _new_layer(context)
            else:
                bpy.ops.blenda4d.layer_delete()
            redraw()
            return {"FINISHED"}
        if kind == "fold":
            lay = L.find(scene, arg)
            if lay is not None:
                lay.open = not lay.open
            redraw()
            return {"FINISHED"}
        if kind == "swatch":
            if _double(action, event):
                S.color_uid = arg
                bpy.ops.wm.call_panel(name="BLENDA4D_PT_layer_color", keep_open=True)
            return {"FINISHED"}
        if kind == "empty":
            if _double(action, event):
                _new_layer(context)
            elif not (event.shift or event.ctrl or event.oskey):
                for l in L.items(scene):
                    l.select = False
            redraw()
            return {"FINISHED"}
        if kind == "switch":
            uid, key = arg
            lay = L.find(scene, uid)
            if lay is None:
                return {"CANCELLED"}
            self.value = not getattr(lay, key)
            self.key = key
            self.done = {uid}
            L.set_switch(scene, uid, key, self.value, branch=event.ctrl or event.oskey)
            context.window_manager.modal_handler_add(self)       # a drag down the column sets the rows it passes
            redraw()
            return {"RUNNING_MODAL"}
        if kind == "name":
            if _double(action, event):
                bpy.ops.blenda4d.lm_rename_inline("INVOKE_DEFAULT", uid=arg)
                return {"FINISHED"}
            lay = L.find(scene, arg)
            if lay is not None and not lay.select:
                _select(scene, arg, event)
                self.selected_now = True
            else:
                self.selected_now = False
            self.event_mods = (event.shift, event.ctrl or event.oskey)
            self.dragging = False
            context.window_manager.modal_handler_add(self)
            redraw()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def modal(self, context, event):
        kind, arg = self.what
        scene = context.scene
        if kind == "menu":
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                bpy.ops.wm.call_menu(name=arg)
                return {"FINISHED"}
            return {"RUNNING_MODAL"} if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"} else {"CANCELLED"}
        if kind == "switch":
            if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
                a = _at(event.mouse_x - context.region.x, event.mouse_y - context.region.y)
                if a is not None and a[0] == "switch" and a[1][1] == self.key and a[1][0] not in self.done:
                    self.done.add(a[1][0])
                    L.set_switch(scene, a[1][0], self.key, self.value)
                    redraw()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE" or event.type in {"ESC", "RIGHTMOUSE"}:
                _push("Layer Switch")
                return {"FINISHED"}
            return {"RUNNING_MODAL"}
        # a layer's name: a click selects, a drag carries the layer somewhere
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            if not self.dragging and max(abs(event.mouse_x - self.start[0]), abs(event.mouse_y - self.start[1])) > 5 * _s():
                self.dragging = True
                context.window.cursor_modal_set("HAND")
            if self.dragging:
                S.drop = self._target(context, event)[0]
                redraw()
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if self.dragging:
                context.window.cursor_modal_restore()
                self._drop(context, event)
                S.drop = None
            elif not self.selected_now:
                class E:
                    shift, ctrl, oskey = self.event_mods[0], self.event_mods[1], False
                _select(scene, arg, E)
            redraw()
            return {"FINISHED"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            if self.dragging:
                context.window.cursor_modal_restore()
            S.drop = None
            redraw()
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}

    def _target(self, context, event):
        """(drop mark for this manager, what to do) for where the dragged layer is let go."""
        for area in context.window.screen.areas:
            if not (area.x <= event.mouse_x < area.x + area.width and area.y <= event.mouse_y < area.y + area.height):
                continue
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if region is None:
                continue
            if shows(area):
                a = _at(event.mouse_x - region.x, event.mouse_y - region.y)
                if a is not None and a[0] in ("name", "swatch", "switch", "fold"):
                    uid = a[1][0] if a[0] == "switch" else a[1]
                    return ("layer", uid), ("parent", uid)
                if a is not None and a[0] == "empty":
                    return ("top", 0), ("parent", 0)
                return None, None
            if roles.role(area) == "OBJECTS":
                from . import managers
                with context.temp_override(area=area, region=region):
                    rows = managers.visible_rows(context)
                    i = managers.row_at(context, region, event.mouse_y)
                return None, (("object", rows[i][0].name) if 0 <= i < len(rows) else None)
            if area.type == "VIEW_3D":
                return None, ("view", (area, region))
        return None, None

    def _drop(self, context, event):
        scene = context.scene
        _mark, what = self._target(context, event)
        if what is None:
            return
        uid = self.what[1]
        kids = event.ctrl or event.oskey
        if what[0] == "parent":
            moving = [l.uid for l in L.selected(scene)] or [uid]
            if what[1] in moving:
                return
            L.reparent(scene, moving, what[1])
            _push("Move Layer")
        elif what[0] == "object":
            ob = bpy.data.objects.get(what[1])
            if ob is not None:
                L.assign([ob], uid, kids=kids)
                _push("Add to Layer")
        elif what[0] == "view":
            ob = _object_in_view(context, *what[1], event)
            if ob is not None:
                L.assign([ob], uid, kids=kids)
                _push("Add to Layer")


def _object_in_view(context, area, region, event):
    from bpy_extras import view3d_utils
    rv3d = area.spaces.active.region_3d
    co = (event.mouse_x - region.x, event.mouse_y - region.y)
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, co)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, co)
    hit, _loc, _n, _i, ob, _m = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, direction)
    return ob.original if hit and ob is not None else None


class BLENDA4D_OT_lm_rename_inline(bpy.types.Operator):
    """Rename a layer in its row: Enter or a click elsewhere keeps the name, Esc puts the old one back"""
    bl_idname = "blenda4d.lm_rename_inline"
    bl_label = "Rename Layer"
    bl_description = "Type a new name for the layer in its row"
    bl_options = {"INTERNAL"}
    uid: bpy.props.IntProperty(options={"SKIP_SAVE"})

    def invoke(self, context, event):
        lay = L.find(context.scene, self.uid)
        if lay is None:
            return {"CANCELLED"}
        S.edit = dict(inline_edit.start(lay.name), uid=lay.uid)
        context.window_manager.modal_handler_add(self)
        redraw()
        return {"RUNNING_MODAL"}

    def _done(self, context, keep):
        e, S.edit = S.edit, None
        lay = L.find(context.scene, e["uid"]) if e else None
        if keep and lay is not None and e["text"].strip() and e["text"].strip() != lay.name:
            lay.name = e["text"].strip()
            _push("Rename Layer")
        redraw()

    def modal(self, context, event):
        e = S.edit
        if e is None:
            return {"CANCELLED"}
        t, k = event.type, event.value
        if t in {"TIMER", "TIMER_REPORT", "WINDOW_DEACTIVATE"}:
            return {"PASS_THROUGH"}
        r = _manager_region(context)
        got = inline_edit.mouse(e, event, event.mouse_x - (r.x if r else 0), event.mouse_y - (r.y if r else 0)) \
            if r is not None else inline_edit.mouse(e, event, -10 ** 6, -10 ** 6)
        if got == "used":
            redraw()
            return {"RUNNING_MODAL"}
        if got == "outside":
            self._done(context, True)
            return {"FINISHED", "PASS_THROUGH"}
        if t in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if k != "PRESS":
            return {"RUNNING_MODAL"}
        done = inline_edit.key(e, event)
        if done == "keep":
            self._done(context, True)
            return {"FINISHED"}
        if done == "cancel":
            self._done(context, False)
            return {"CANCELLED"}
        redraw()
        return {"RUNNING_MODAL"}


def _manager_region(context):
    for a in context.window.screen.areas:
        if shows(a):
            return next((r for r in a.regions if r.type == "WINDOW"), None)
    return None


class BLENDA4D_OT_lm_hover(bpy.types.Operator):
    bl_idname = "blenda4d.lm_hover"
    bl_label = "Layer Manager Hover"
    bl_description = "Shows what the part of the Layer Manager under the pointer does"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not shows(context.area) or event.mouse_region_y > S.top:
            if _tip:
                _tip.clear()
                redraw()
            return {"PASS_THROUGH"}
        _set_tip(context, _at(event.mouse_region_x, event.mouse_region_y), event.mouse_region_x, event.mouse_region_y)
        return {"PASS_THROUGH"}


class BLENDA4D_OT_lm_context(bpy.types.Operator):
    bl_idname = "blenda4d.lm_context"
    bl_label = "Layer Manager Menu"
    bl_description = "Right-click in the Layer Manager"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not shows(context.area) or event.mouse_region_y > S.top:
            return {"PASS_THROUGH"}
        a = _at(event.mouse_region_x, event.mouse_region_y)
        _tip.clear()                                    # the hover tip does not stay over the menu
        redraw()
        if a is not None and a[0] in ("name", "swatch"):
            lay = L.find(context.scene, a[1])
            if lay is not None and not lay.select:
                for l in L.items(context.scene):
                    l.select = l.uid == lay.uid
        bpy.ops.wm.call_menu(name="BLENDA4D_MT_lm_context")
        return {"FINISHED"}


class BLENDA4D_OT_lm_key(bpy.types.Operator):
    bl_idname = "blenda4d.lm_key"
    bl_label = "Delete Layers"
    bl_description = "Delete the selected layers"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not shows(context.area) or S.edit is not None:
            return {"PASS_THROUGH"}
        return bpy.ops.blenda4d.layer_delete()


class BLENDA4D_OT_lm_wheel(bpy.types.Operator):
    bl_idname = "blenda4d.lm_wheel"
    bl_label = "Layer Manager Scroll"
    bl_description = "Scroll the Layer Manager"
    bl_options = {"INTERNAL"}
    amount: bpy.props.IntProperty()

    def invoke(self, context, event):
        if not shows(context.area) or event.mouse_region_y > S.top:
            return {"PASS_THROUGH"}
        S.scroll += self.amount
        redraw()
        return {"FINISHED"}


# --- commands ------------------------------------------------------------------------------------------------------

def _targets(context):
    """The objects a layer command works on: the Object Manager's chip row, else the selection."""
    name = context.window_manager.b4d_layer_for
    ob = bpy.data.objects.get(name) if name else None
    if ob is not None and not ob.select_get():
        return [ob]
    return list(context.selected_objects) or ([ob] if ob is not None else []) or \
        ([context.view_layer.objects.active] if context.view_layer.objects.active else [])


class BLENDA4D_OT_layer_new(bpy.types.Operator):
    bl_idname = "blenda4d.layer_new"
    bl_label = "New Layer"
    bl_description = "Make a new layer with a colour of its own (double-click in the Layer Manager does the same)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        lay = L.new(context.scene)
        for l in L.items(context.scene):
            l.select = l.uid == lay.uid
        return {"FINISHED"}


class BLENDA4D_OT_layer_new_from_selection(bpy.types.Operator):
    bl_idname = "blenda4d.layer_new_from_selection"
    bl_label = "New Layer from Object Selection"
    bl_description = "Make a new layer and put the selected objects on it"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        lay = L.new(context.scene)
        L.assign(context.selected_objects, lay.uid)
        for l in L.items(context.scene):
            l.select = l.uid == lay.uid
        return {"FINISHED"}


class BLENDA4D_OT_layer_add_new(bpy.types.Operator):
    bl_idname = "blenda4d.layer_add_new"
    bl_label = "Add to New Layer"
    bl_description = "Make a new layer and put the selected objects on it"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        obs = _targets(context)
        lay = L.new(context.scene)
        L.assign(obs, lay.uid)
        context.window_manager.b4d_layer_for = ""
        return {"FINISHED"}


class BLENDA4D_OT_layer_assign(bpy.types.Operator):
    bl_idname = "blenda4d.layer_assign"
    bl_label = "Add to Layer"
    bl_description = "Put the selected objects on this layer"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    uid: bpy.props.IntProperty(options={"SKIP_SAVE"})
    material: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        if self.material:
            mat = bpy.data.materials.get(self.material)
            if mat is not None:
                L.assign([mat], self.uid)
            return {"FINISHED"}
        L.assign(_targets(context), self.uid)
        context.window_manager.b4d_layer_for = ""
        return {"FINISHED"}


class BLENDA4D_OT_layer_remove_from(bpy.types.Operator):
    bl_idname = "blenda4d.layer_remove_from"
    bl_label = "Remove from Layer"
    bl_description = "Take the selected objects off their layer"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        L.assign(_targets(context), 0)
        context.window_manager.b4d_layer_for = ""
        return {"FINISHED"}


class BLENDA4D_OT_layer_add_objects(bpy.types.Operator):
    bl_idname = "blenda4d.layer_add_objects"
    bl_label = "Add Objects to Layer"
    bl_description = "Put the selected objects on the selected layer (the first one, when several are selected)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(L.selected(context.scene))

    def execute(self, context):
        lay = [l for l, _d in L.tree(context.scene, folded=False) if l.select][0]
        L.assign(context.selected_objects, lay.uid)
        return {"FINISHED"}


class BLENDA4D_OT_layer_merge(bpy.types.Operator):
    bl_idname = "blenda4d.layer_merge"
    bl_label = "Merge Layers"
    bl_description = "Put everything on the selected layers on one new layer and delete the old ones"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return len(L.selected(context.scene)) > 1

    def execute(self, context):
        uids = [l.uid for l, _d in L.tree(context.scene, folded=False) if l.select]
        lay = L.merge(context.scene, uids)
        if lay is not None:
            lay.select = True
        return {"FINISHED"}


class BLENDA4D_OT_layer_delete(bpy.types.Operator):
    bl_idname = "blenda4d.layer_delete"
    bl_label = "Delete"
    bl_description = "Delete the selected layers (and the layers under them). Their objects and materials stay, on no layer"
    bl_options = {"REGISTER", "UNDO"}
    what: bpy.props.EnumProperty(items=(("SELECTED", "Delete", ""), ("UNUSED", "Delete Unused Layers", ""),
                                        ("ALL", "Delete All", "")), options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        return {"UNUSED": "Delete every layer that has nothing on it",
                "ALL": "Delete every layer. Objects and materials stay, on no layer"}.get(props.what, cls.bl_description)

    def execute(self, context):
        scene = context.scene
        uids = {"SELECTED": [l.uid for l in L.selected(scene)], "UNUSED": L.unused(scene),
                "ALL": [l.uid for l in L.items(scene)]}[self.what]
        if not uids:
            return {"CANCELLED"}
        L.delete(scene, uids)
        return {"FINISHED"}


class BLENDA4D_OT_layer_select(bpy.types.Operator):
    bl_idname = "blenda4d.layer_select"
    bl_label = "Select Layers"
    bl_description = "Select all layers, none, or the others"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    action: bpy.props.EnumProperty(items=(("ALL", "Select All", "Select every layer"),
                                          ("NONE", "Deselect All", "Select no layer"),
                                          ("INVERT", "Invert Selection", "Select the layers that are not selected, "
                                                                         "and only those")), options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        return dict((a[0], a[2]) for a in cls.__annotations__["action"].keywords["items"]).get(props.action, "")

    def execute(self, context):
        for l in L.items(context.scene):
            l.select = {"ALL": True, "NONE": False, "INVERT": not l.select}[self.action]
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_layer_select_items(bpy.types.Operator):
    bl_idname = "blenda4d.layer_select_items"
    bl_label = "Select from Layer"
    bl_description = "Select every object on the selected layers"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(L.selected(context.scene))

    def execute(self, context):
        uids = {l.uid for l in L.selected(context.scene)}
        for o in context.view_layer.objects:
            o.select_set(False)
        last = None
        for o in context.view_layer.objects:
            if o.b4d_layer in uids and not o.hide_select:
                try:
                    o.select_set(True)
                    last = o
                except RuntimeError:
                    pass
        if last is not None:
            context.view_layer.objects.active = last
        return {"FINISHED"}


class BLENDA4D_OT_layer_fold(bpy.types.Operator):
    bl_idname = "blenda4d.layer_fold"
    bl_label = "Fold"
    bl_description = "Open or close every layer's branch"
    bl_options = {"INTERNAL"}
    open: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        return "Open every layer's branch" if props.open else "Close every layer's branch"

    def execute(self, context):
        for l in L.items(context.scene):
            l.open = self.open
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_layer_show_switch(bpy.types.Operator):
    bl_idname = "blenda4d.layer_show_switch"
    bl_label = "Show Switch"
    bl_description = "Show or hide this switch's column in the Layer Manager"
    bl_options = {"INTERNAL"}
    letter: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        scene = context.scene
        cur = scene.b4d_layer_show
        scene.b4d_layer_show = "".join(sw[1] for sw in L.SWITCHES if (sw[1] in cur) != (sw[1] == self.letter))
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_layer_preset(bpy.types.Operator):
    bl_idname = "blenda4d.layer_preset"
    bl_label = "Layers Preset"
    bl_description = "Save the layers and their switches to a file, or add the layers of a saved file to this scene"
    bl_options = {"REGISTER", "UNDO"}
    save: bpy.props.BoolProperty(options={"SKIP_SAVE"})
    filepath: bpy.props.StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})

    @classmethod
    def description(cls, context, props):
        return ("Save the layers, their colours and their switches to a file, to bring into other scenes"
                if props.save else "Add the layers of a saved layers file to this scene's layers")

    def invoke(self, context, event):
        if not self.filepath:
            self.filepath = "layers.json"
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        path = bpy.path.abspath(self.filepath)
        try:
            if self.save:
                if not path.lower().endswith(".json"):
                    path += ".json"
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(L.preset_dump(context.scene), f, indent=1)
                self.report({"INFO"}, f"Saved {len(L.items(context.scene))} layers")
            else:
                with open(path, encoding="utf-8") as f:
                    n = L.preset_merge(context.scene, json.load(f))
                self.report({"INFO"}, f"Added {n} layers")
        except (OSError, ValueError) as ex:
            self.report({"ERROR"}, str(ex))
            return {"CANCELLED"}
        return {"FINISHED"}


class BLENDA4D_OT_layer_variation(bpy.types.Operator):
    bl_idname = "blenda4d.layer_variation"
    bl_label = "Variation Assignment"
    bl_description = "Let a variation keep its own colour and switches for the selected layers"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    uid: bpy.props.IntProperty(options={"SKIP_SAVE"})
    remove: bpy.props.EnumProperty(items=(("NO", "Add", ""), ("CURRENT", "Remove from Current Variation", ""),
                                          ("ALL", "Remove from All Variations", "")), options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        return {"CURRENT": "The variation shown no longer keeps its own switches for the selected layers: they come "
                           "from the variation above it",
                "ALL": "No variation keeps its own switches for the selected layers any more"}.get(
            props.remove, cls.bl_description)

    @classmethod
    def poll(cls, context):
        return bool(L.selected(context.scene)) and hasattr(context.scene, "b4d_variations")

    def execute(self, context):
        from . import variations as V
        scene = context.scene
        pairs = L.switch_paths(scene, L.selected(scene))
        if self.remove == "NO":
            V.add_changes(scene, self.uid, pairs)
        else:
            keys = [V.make_key(i, p) for i, p in pairs]
            uid = scene.b4d_var_active if self.remove == "CURRENT" else V.DEFAULT
            if self.remove == "CURRENT" and uid == V.DEFAULT:
                return {"CANCELLED"}
            V.remove_change(scene, uid, keys)
        return {"FINISHED"}


class BLENDA4D_OT_show_layers(bpy.types.Operator):
    bl_idname = "blenda4d.show_layers"
    bl_label = "Layer Manager"
    bl_description = "Show the Layer Manager, in the tab beside the Attribute Manager"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        wm = context.window_manager
        wm.b4d_right_tab = "ATTRIBUTES" if wm.b4d_right_tab == "LAYERS" and self.toggle else "LAYERS"
        redraw()
        return {"FINISHED"}

    toggle: bpy.props.BoolProperty(options={"SKIP_SAVE"})


# --- menus ---------------------------------------------------------------------------------------------------------

class BLENDA4D_MT_layer_pick(bpy.types.Menu):
    """Add to Layer: every layer with its colour, a new one, or none"""
    bl_idname = "BLENDA4D_MT_layer_pick"
    bl_label = "Layer"

    def draw(self, context):
        lay = self.layout
        lay.operator_context = "EXEC_DEFAULT"
        for l, d in L.tree(context.scene, folded=False):
            op = lay.operator("blenda4d.layer_assign", text="    " * d + l.name, icon_value=L.chip_icon(l.color))
            op.uid = l.uid
        if len(L.items(context.scene)):
            lay.separator()
        lay.operator("blenda4d.layer_add_new", icon="ADD")
        lay.operator("blenda4d.layer_remove_from", icon="X")


class BLENDA4D_MT_material_layer(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_material_layer"
    bl_label = "Add to Layer"

    def draw(self, context):
        lay = self.layout
        name = context.window_manager.b4d_material
        for l, d in L.tree(context.scene, folded=False):
            op = lay.operator("blenda4d.layer_assign", text="    " * d + l.name, icon_value=L.chip_icon(l.color))
            op.uid, op.material = l.uid, name
        if len(L.items(context.scene)):
            lay.separator()
        op = lay.operator("blenda4d.layer_assign", text="Remove from Layer", icon="X")
        op.uid, op.material = 0, name


class BLENDA4D_MT_lm_layers(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_lm_layers"
    bl_label = "Layers"

    def draw(self, context):
        lay = self.layout
        lay.operator("blenda4d.layer_new", icon="ADD")
        lay.operator("blenda4d.layer_new_from_selection", icon="ADD")
        lay.operator("blenda4d.layer_merge", icon="AUTOMERGE_ON")
        lay.operator("blenda4d.layer_add_objects", icon="OBJECT_DATA")
        lay.separator()
        lay.operator("blenda4d.layer_preset", text="Merge Layers Preset...", icon="IMPORT").save = False
        lay.operator("blenda4d.layer_preset", text="Save Layers Preset as...", icon="EXPORT").save = True


class BLENDA4D_MT_lm_variations(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_lm_variations"
    bl_label = "Variation Assignment"

    def draw(self, context):
        lay = self.layout
        scene = context.scene
        vs = [v for v in getattr(scene, "b4d_variations", ())][1:]
        if not vs:
            lay.label(text="No variations yet")
        for v in vs:
            lay.operator("blenda4d.layer_variation", text=v.name).uid = v.uid


class BLENDA4D_MT_lm_edit(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_lm_edit"
    bl_label = "Edit"

    def draw(self, context):
        lay = self.layout
        lay.operator("ed.undo", icon="LOOP_BACK")
        lay.operator("ed.redo", icon="LOOP_FORWARDS")
        lay.separator()
        lay.operator("blenda4d.layer_delete", text="Delete", icon="TRASH").what = "SELECTED"
        lay.operator("blenda4d.layer_delete", text="Delete Unused Layers").what = "UNUSED"
        lay.operator("blenda4d.layer_delete", text="Delete All").what = "ALL"
        lay.separator()
        lay.operator("blenda4d.layer_select", text="Select All").action = "ALL"
        lay.operator("blenda4d.layer_select", text="Deselect All").action = "NONE"
        lay.operator("blenda4d.layer_select", text="Invert Selection").action = "INVERT"
        lay.separator()
        lay.operator("blenda4d.layer_select_items", icon="RESTRICT_SELECT_OFF")
        lay.separator()
        lay.menu("BLENDA4D_MT_lm_variations")
        lay.operator("blenda4d.layer_variation", text="Remove from Current Variation").remove = "CURRENT"
        lay.operator("blenda4d.layer_variation", text="Remove from All Variations").remove = "ALL"


class BLENDA4D_MT_lm_switches(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_lm_switches"
    bl_label = "Switch Display"

    def draw(self, context):
        lay = self.layout
        show = context.scene.b4d_layer_show
        for key, letter, label, tip in L.SWITCHES:
            lay.operator("blenda4d.layer_show_switch", text=label,
                         icon="CHECKBOX_HLT" if letter in show else "CHECKBOX_DEHLT").letter = letter


class BLENDA4D_MT_lm_view(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_lm_view"
    bl_label = "View"

    def draw(self, context):
        lay = self.layout
        lay.operator("blenda4d.layer_fold", text="Unfold All").open = True
        lay.operator("blenda4d.layer_fold", text="Fold All").open = False
        lay.separator()
        lay.menu("BLENDA4D_MT_lm_switches")


class BLENDA4D_MT_lm_context(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_lm_context"
    bl_label = "Layer"

    def draw(self, context):
        lay = self.layout
        lay.operator("blenda4d.layer_new", icon="ADD")
        lay.operator("blenda4d.layer_new_from_selection", icon="ADD")
        lay.separator()
        lay.operator("blenda4d.layer_add_objects", icon="OBJECT_DATA")
        lay.operator("blenda4d.layer_select_items", icon="RESTRICT_SELECT_OFF")
        lay.operator("blenda4d.layer_merge", icon="AUTOMERGE_ON")
        lay.separator()
        lay.menu("BLENDA4D_MT_lm_variations")
        lay.separator()
        lay.operator("blenda4d.layer_delete", text="Delete", icon="TRASH").what = "SELECTED"


class BLENDA4D_PT_layer_color(bpy.types.Panel):
    """The colour picker a double-click on a layer's swatch opens"""
    bl_label = "Layer Color"
    bl_idname = "BLENDA4D_PT_layer_color"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 10

    def draw(self, context):
        lay = L.find(context.scene, S.color_uid)
        if lay is None:
            self.layout.label(text="No layer")
            return
        self.layout.label(text=lay.name)
        self.layout.template_color_picker(lay, "color", value_slider=True)
        self.layout.prop(lay, "color", text="")


def layer_field(col, ob):
    """The Attribute Manager's Layer field on an object's Basic page: pick a layer from the list."""
    row = col.row(align=True)
    row.context_pointer_set("b4d_layer_ob", ob)
    lay = L.of(ob)
    split = row.split(factor=0.4, align=True)
    split.alignment = "RIGHT"
    split.label(text="Layer")
    kw = {"icon_value": L.chip_icon(lay.color)} if lay is not None else {"icon": "BLANK1"}
    split.menu("BLENDA4D_MT_layer_pick", text=lay.name if lay is not None else "None", **kw)


# --- dragging objects from the Object Manager onto a layer ------------------------------------------------------------

def _om_drop(context, objs, event):
    for area in context.window.screen.areas:
        if not shows(area):
            continue
        if not (area.x <= event.mouse_x < area.x + area.width and area.y <= event.mouse_y < area.y + area.height):
            continue
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        a = _at(event.mouse_x - region.x, event.mouse_y - region.y) if region is not None else None
        if a is None or a[0] not in ("name", "swatch", "switch", "fold"):
            return True                                # let go over the Layer Manager, not on a layer: nothing
        uid = a[1][0] if a[0] == "switch" else a[1]
        L.assign(objs, uid, kids=event.ctrl or event.oskey)
        _push("Add to Layer")
        return True
    return False


classes = (BLENDA4D_OT_lm_click, BLENDA4D_OT_lm_rename_inline, BLENDA4D_OT_lm_hover, BLENDA4D_OT_lm_context,
           BLENDA4D_OT_lm_key, BLENDA4D_OT_lm_wheel, BLENDA4D_OT_layer_new, BLENDA4D_OT_layer_new_from_selection,
           BLENDA4D_OT_layer_add_new, BLENDA4D_OT_layer_assign, BLENDA4D_OT_layer_remove_from,
           BLENDA4D_OT_layer_add_objects, BLENDA4D_OT_layer_merge, BLENDA4D_OT_layer_delete, BLENDA4D_OT_layer_select,
           BLENDA4D_OT_layer_select_items, BLENDA4D_OT_layer_fold, BLENDA4D_OT_layer_show_switch,
           BLENDA4D_OT_layer_preset, BLENDA4D_OT_layer_variation, BLENDA4D_OT_show_layers, BLENDA4D_MT_layer_pick,
           BLENDA4D_MT_material_layer, BLENDA4D_MT_lm_layers, BLENDA4D_MT_lm_variations, BLENDA4D_MT_lm_edit,
           BLENDA4D_MT_lm_switches, BLENDA4D_MT_lm_view, BLENDA4D_MT_lm_context, BLENDA4D_PT_layer_color)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.b4d_layer_for = bpy.props.StringProperty(options={"SKIP_SAVE"})
    _handles.append(bpy.types.SpaceProperties.draw_handler_add(_draw_all, (), "WINDOW", "POST_PIXEL"))
    from . import managers
    if _om_drop not in managers.OM_DROP:
        managers.OM_DROP.insert(0, _om_drop)
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Property Editor", space_type="PROPERTIES")
        for value in ("PRESS", "DOUBLE_CLICK"):
            _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_lm_click.bl_idname, "LEFTMOUSE", value, head=True)))
        for mods in ({"shift": True}, {"oskey": True}, {"ctrl": True}):
            _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_lm_click.bl_idname, "LEFTMOUSE", "PRESS", head=True,
                                                     **mods)))
        _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_lm_context.bl_idname, "RIGHTMOUSE", "PRESS", head=True)))
        _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_lm_hover.bl_idname, "MOUSEMOVE", "ANY", head=True)))
        for key in ("DEL", "BACK_SPACE"):
            _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_lm_key.bl_idname, key, "PRESS", head=True)))
        kv = kc.keymaps.new(name="View2D Buttons List", space_type="EMPTY")
        for key, amount in (("WHEELUPMOUSE", -2), ("WHEELDOWNMOUSE", 2)):
            kmi = kv.keymap_items.new(BLENDA4D_OT_lm_wheel.bl_idname, key, "PRESS", head=True)
            kmi.properties.amount = amount
            _keymaps.append((kv, kmi))
        kw = kc.keymaps.new(name="Window", space_type="EMPTY")             # Shift+F4 opens the Layer Manager
        kmi = kw.keymap_items.new(BLENDA4D_OT_show_layers.bl_idname, "F4", "PRESS", shift=True)
        kmi.properties.toggle = True
        _keymaps.append((kw, kmi))


def unregister():
    for km, kmi in _keymaps:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass
    _keymaps.clear()
    from . import managers
    if _om_drop in managers.OM_DROP:
        managers.OM_DROP.remove(_om_drop)
    while _handles:
        bpy.types.SpaceProperties.draw_handler_remove(_handles.pop(), "WINDOW")
    _tex.clear()
    if hasattr(bpy.types.WindowManager, "b4d_layer_for"):
        del bpy.types.WindowManager.b4d_layer_for
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
