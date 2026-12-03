# SPDX-License-Identifier: GPL-3.0-or-later
"""The Variations manager, drawn in the Attribute Manager's area when its Variations tab is picked.

Top to bottom: a menu bar (File, View, Changes), a toolbar (New Variation, Record Changes, Link Selection), then two
trees side by side. Left, the variations: the switch in front of each one (click it to show that variation; the one
shown is filled), its name, and a camera and a render-setting icon (dim while it uses its parent's). Right, the changes
of the selected variation, filed by folder (Objects, Materials, Collections, Other), then item, then group, with the
columns Setting, Value and From (which variation the value comes from; values a variation inherits are dimmer).

Clicks: the switch shows a variation, a name selects it, double-click renames, double-click below the list makes a
new one, the camera and render icons open a menu, right-click opens New / New Child / Delete, Delete or Backspace
removes the selected variation or the selected changes, the line between the trees and the column lines drag.
Engine: variations.py. Colours come from the theme, so the manager follows Blenda's look and its styles."""
import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import inline_edit, roles, variations as V

FOLDERS = (("Objects", ("OB", "LA", "CA", "CU")), ("Materials", ("MA",)), ("Collections", ("CO",)),
           ("Other", ("WO", "SC", "IM", "NT")))
GROUP_ORDER = ("Visibility", "Coordinates", "Materials", "Animation", "Settings", "Light", "Camera", "Spline")
DATA_GROUP = {"LA": "Light", "CA": "Camera", "CU": "Spline"}   # an object's own data: a group under the object
TREE_SHARE = 0.42


class State:
    def __init__(self):
        self.hits = []
        self.open = {"f:Objects", "f:Materials", "f:Collections", "f:Other"}
        self.sel_changes, self.focus = set(), "variations"
        self.scroll, self.ch_scroll = 0, 0
        self.split_f, self.split_x = None, 0
        self.cols, self.ch_x0, self.ch_w = None, 0, 0
        self.menu_uid = 0
        self.top = 0
        self.edit = None              # renaming in place: {"uid", "text", "cursor", "all"} while a name is edited


S = State()
_handles, _keymaps = [], []


# --- theme colours and sizes ---------------------------------------------------------------------------------------

def _s():
    return bpy.context.preferences.system.ui_scale


def _theme():
    th = bpy.context.preferences.themes[0]
    ui = th.user_interface
    back = tuple(th.properties.space.back) + (1.0,)
    dark = tuple(max(0.0, c - 0.03) for c in back[:3]) + (1.0,)
    edge = tuple(max(0.0, c - 0.05) for c in back[:3]) + (1.0,)
    text = tuple(ui.wcol_regular.text) + (1.0,)
    text_sel = tuple(ui.wcol_list_item.text_sel) + (1.0,)
    sel = tuple(ui.wcol_list_item.inner_sel)
    if sel[3] < 0.5:
        sel = tuple(ui.wcol_regular.inner_sel)
    button = tuple(ui.wcol_tool.inner)
    button_on = tuple(ui.wcol_tool.inner_sel)
    dim = tuple(c * 0.6 + b * 0.4 for c, b in zip(text[:3], back[:3])) + (1.0,)
    return {"back": back, "tree": dark, "edge": edge, "text": text, "text_sel": text_sel, "sel": (*sel[:3], 1.0),
            "button": (*button[:3], 1.0), "button_on": (*button_on[:3], 1.0), "dim": dim}


def _fs():
    return 12 * _s()


# --- drawing primitives --------------------------------------------------------------------------------------------

def _shader():
    return gpu.shader.from_builtin("UNIFORM_COLOR")


def _draw(kind, pts, color):
    sh = _shader()
    batch = batch_for_shader(sh, kind, {"pos": pts})
    gpu.state.blend_set("ALPHA")
    sh.bind()
    sh.uniform_float("color", color)
    batch.draw(sh)
    gpu.state.blend_set("NONE")


def _rect(x0, y0, x1, y1, color):
    _draw("TRI_FAN", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], color)


def _frame(x0, y0, x1, y1, color):
    _draw("LINE_LOOP", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], color)


def _circle(cx, cy, r, color, filled):
    import math
    pts = [(cx + r * math.cos(a * math.pi / 12), cy + r * math.sin(a * math.pi / 12)) for a in range(24)]
    _draw("TRI_FAN" if filled else "LINE_LOOP", pts, color)


def _text(x, y, text, color, size=None):
    blf.size(0, size or _fs())
    blf.color(0, *color)
    blf.position(0, x, y, 0)
    blf.draw(0, text)


def _width(text, size=None):
    blf.size(0, size or _fs())
    return blf.dimensions(0, text)[0]


def _clip(text, width, size=None):
    if _width(text, size) <= width:
        return text
    while text and _width(text + "...", size) > width:
        text = text[:-1]
    return text + "..." if text else ""


def _hit(box, action):
    S.hits.append((box, action))


# --- our own small icons, drawn from shapes --------------------------------------------------------------------------

def icon_switch(cx, cy, s, on, color):
    _circle(cx, cy, 5.5 * s, color, False)
    if on:
        _circle(cx, cy, 3.5 * s, color, True)


def icon_camera(cx, cy, s, color):
    _rect(cx - 7 * s, cy - 4 * s, cx + 2 * s, cy + 4 * s, color)                  # body
    _draw("TRIS", [(cx + 2 * s, cy), (cx + 7 * s, cy + 4 * s), (cx + 7 * s, cy - 4 * s)], color)   # lens


def icon_render(cx, cy, s, color):
    _frame(cx - 7 * s, cy - 5 * s, cx + 7 * s, cy + 5 * s, color)                 # a frame with a sun in it
    _circle(cx - 2 * s, cy + 1 * s, 2 * s, color, True)
    _draw("TRIS", [(cx - 6 * s, cy - 4 * s), (cx + 1 * s, cy - 4 * s), (cx - 2 * s, cy - 1 * s),
                   (cx - 1 * s, cy - 4 * s), (cx + 6 * s, cy - 4 * s), (cx + 3 * s, cy + 1 * s)], color)


def icon_new(cx, cy, s, color):
    _rect(cx - 6 * s, cy - 1 * s, cx + 6 * s, cy + 1 * s, color)
    _rect(cx - 1 * s, cy - 6 * s, cx + 1 * s, cy + 6 * s, color)


def icon_record(cx, cy, s, color):
    _circle(cx, cy, 5 * s, color, True)


def icon_link(cx, cy, s, color):
    for dx in (-3, 3):
        _frame(cx + (dx - 4) * s, cy - 2.5 * s, cx + (dx + 4) * s, cy + 2.5 * s, color)


def icon_folder(x, cy, s, color):
    _rect(x, cy - 5 * s, x + 14 * s, cy + 4 * s, color)
    _rect(x, cy + 4 * s, x + 6 * s, cy + 6 * s, color)


def icon_item(x, cy, s, color, kind):
    if kind == "MA":
        _circle(x + 7 * s, cy, 5.5 * s, color, True)
    elif kind in ("LA",):
        _circle(x + 7 * s, cy + 1 * s, 4 * s, color, True)
        _rect(x + 5 * s, cy - 6 * s, x + 9 * s, cy - 3 * s, color)
    elif kind == "CA":
        icon_camera(x + 7 * s, cy, s * 0.8, color)
    else:
        _draw("LINE_LOOP", [(x + 7 * s, cy + 6 * s), (x + 13 * s, cy + 3 * s), (x + 13 * s, cy - 4 * s),
                            (x + 7 * s, cy - 7 * s), (x + 1 * s, cy - 4 * s), (x + 1 * s, cy + 3 * s)], color)


def _box(x, cy, s, opened, c):
    h = 4.5 * s
    _frame(x - h, cy - h, x + h, cy + h, c["dim"])
    _rect(x - 2.5 * s, cy - 0.5 * s, x + 2.5 * s, cy + 0.5 * s, c["text"])
    if not opened:
        _rect(x - 0.5 * s, cy - 2.5 * s, x + 0.5 * s, cy + 2.5 * s, c["text"])


def _dots(x0, y0, x1, y1, s, color):
    n = int(max(abs(x1 - x0), abs(y1 - y0)) / (2 * s)) + 1
    for i in range(n):
        f = i / max(1, n - 1)
        x, y = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
        _rect(x, y, x + 1 * s, y + 1 * s, color)


# --- what the change tree lists ------------------------------------------------------------------------------------

def group_of(path):
    if path == V.TAGS:
        return "Materials"
    if path == V.ANIM:
        return "Animation"
    if path in ("location", "rotation_euler", "scale"):
        return "Coordinates"
    if path in ("hide_viewport", "hide_render", "visible_camera", "b4d_vis_editor", "b4d_vis_render", "b4d_enabled") \
            or path.endswith((".show_viewport", ".show_render")):
        return "Visibility"
    return "Settings"


def _hidden(paths, path):
    """Blender's own hide switches follow from the visibility dots: when both are kept, only the dot is listed."""
    return (path == "hide_viewport" and "b4d_vis_editor" in paths) or (path == "hide_render" and "b4d_vis_render" in paths)


def entry_ref(scene, ref):
    """The entry a change is listed under: a light's, camera's or spline's settings go under the object that uses
    them, so one object is one entry (when several objects share them, the first in the scene)."""
    if ref.split(":", 1)[0] not in DATA_GROUP:
        return ref
    data = V.lookup(ref)
    ob = next((o for o in scene.objects if o.data is not None and o.data == data), None) if data is not None else None
    return V.ref_of(ob) if ob is not None else ref


def rows_for(scene, uid):
    """[(folder, [(ref, name, kind, [(group, [(key, setting, value text, from, own)])])])]."""
    allc, b = V._all(scene), V.base(scene)
    names = {v.uid: v.name for v in V.items(scene)}
    entries = {}
    if uid == V.DEFAULT:
        for k, x in b.items():
            users = [names[u] for u in allc if u != V.DEFAULT and k in allc[u]]
            entries[k] = (x, ", ".join(users), True)
    else:
        for v in V.chain(scene, uid):
            if v.uid == V.DEFAULT:
                continue
            for k, x in allc[v.uid].items():
                if k not in entries:
                    entries[k] = (x, v.name, v.uid == uid)
    by_ref = {}
    for k in entries:
        by_ref.setdefault(entry_ref(scene, V.split_key(k)[0]), []).append(k)
    out = []
    for folder, kinds in FOLDERS:
        items = []
        for ref in sorted(by_ref, key=lambda r: getattr(V.lookup(r), "name", r)):
            kind = ref.split(":", 1)[0]
            if kind not in kinds:
                continue
            idb = V.lookup(ref)
            paths = {V.split_key(k)[1] for k in by_ref[ref]}
            groups = {}
            for k in sorted(by_ref[ref]):
                own_ref, path = V.split_key(k)
                if _hidden(paths, path):
                    continue
                x, src, own = entries[k]
                setting = V.describe(k)[1]
                data_kind = own_ref.split(":", 1)[0]
                g = DATA_GROUP[data_kind] if own_ref != ref and data_kind in DATA_GROUP else group_of(path)
                groups.setdefault(g, []).append((k, setting, V.value_text(path, x), src, own))
            ordered = [(g, groups[g]) for g in GROUP_ORDER if g in groups]
            if ordered:
                data = getattr(idb, "data", None) if isinstance(idb, bpy.types.Object) else None
                shown = V.kind_of(data) if V.kind_of(data) in DATA_GROUP else kind   # a light object: a light's icon
                items.append((ref, idb.name if idb is not None else "(deleted)", shown, ordered))
        if items:
            out.append((folder, items))
    return out


# --- the parts of the manager ----------------------------------------------------------------------------------------

MENUS = (("File", "BLENDA4D_MT_var_file"), ("View", "BLENDA4D_MT_var_view"), ("Changes", "BLENDA4D_MT_var_changes"))


def _menu_bar(w, top, c):
    s = _s()
    bar = 24 * s
    _rect(0, top - bar, w, top, c["back"])
    cy = top - bar / 2
    x = 8 * s
    for name, menu in MENUS:
        tw = _width(name)
        _text(x, cy - 0.35 * _fs(), name, c["text"])
        _hit((x - 6 * s, top - bar, x + tw + 6 * s, top), ("menu", menu))
        x += tw + 16 * s
    _rect(0, top - bar - 1 * s, w, top - bar, c["edge"])
    return top - bar - 1 * s


def _toolbar(w, top, scene, c):
    s = _s()
    band = 28 * s
    _rect(0, top - band, w, top, c["back"])
    tools = (("new", icon_new, False), None, ("record", icon_record, scene.b4d_var_record),
             ("link", icon_link, bpy.context.window_manager.b4d_var_link))
    x = 4 * s
    y0, y1 = top - band + 2 * s, top - 2 * s
    for t in tools:
        if t is None:
            x += 8 * s
            continue
        cmd, draw_icon, lit = t
        _rect(x, y0, x + 26 * s, y1, c["button_on"] if lit else c["button"])
        color = (0.95, 0.3, 0.3, 1.0) if cmd == "record" and lit else c["text_sel"] if lit else c["text"]
        draw_icon(x + 13 * s, (y0 + y1) / 2, s, color)
        _hit((x, y0, x + 26 * s, y1), ("tool", cmd))
        x += 28 * s
    _rect(0, top - band - 1 * s, w, top - band, c["edge"])
    return top - band - 1 * s


def _tree(scene, x0, x1, top, bottom, c):
    s = _s()
    rh = 24 * s
    _rect(x0, bottom, x1, top, c["tree"])
    top -= 3 * s
    rows = [(v, V.depth(scene, v)) for v in V.items(scene)]
    name_x = lambda dp: x0 + (30 + 15 * dp) * s
    def room(v, dp):            # the name being renamed gets room for what is typed, and never less than 70 px
        if S.edit is not None and S.edit["uid"] == v.uid:
            return name_x(dp) + max(_width(S.edit["text"]), 70 * s)
        return name_x(dp) + _width(v.name)
    col = min(x1 - 50 * s, max((room(v, dp) for v, dp in rows), default=x0 + 100 * s) + 14 * s)
    fit = max(1, int((top - bottom) / rh))
    S.scroll = max(0, min(S.scroll, max(0, len(rows) - fit)))
    y = top
    sel_i = scene.b4d_var_index
    for i, (v, dp) in list(enumerate(rows))[S.scroll:S.scroll + fit]:
        v = v[0] if isinstance(v, tuple) else v
        y0 = y - rh
        cy = (y0 + y) / 2
        sel = i == sel_i
        if sel:
            _rect(x0, y0, x1, y, c["sel"])
        on = v.uid == scene.b4d_var_active
        icon_switch(x0 + 12 * s, cy, s, on, c["text_sel"] if on else c["text"])
        _hit((x0, y0, x0 + 22 * s, y), ("switch", v.uid))
        nx = name_x(dp)
        if any(o.parent == v.uid for o in V.items(scene)):        # an open branch: a small ▾ before the name
            tx = nx - 13 * s
            _draw("TRIS", [(tx, cy + 2 * s), (tx + 7 * s, cy + 2 * s), (tx + 3.5 * s, cy - 2 * s)],
                  c["text_sel"] if sel else c["text"])
        if S.edit is not None and S.edit["uid"] == v.uid:
            _name_field(nx, col, y0, y, cy, s, c)
        else:
            _text(nx, cy - 0.35 * _fs(), _clip(v.name, col - nx - 4 * s), c["text_sel"] if sel or on else c["text"])
        _hit((nx - 4 * s, y0, col - 2 * s, y), ("row", i))
        own_cam = v.camera is not None
        own_rs = bool(v.render)
        icon_camera(col + 10 * s, cy, s, c["text"] if own_cam else c["dim"])
        _hit((col, y0, col + 20 * s, y), ("camera", v.uid))
        icon_render(col + 34 * s, cy, s, c["text"] if own_rs else c["dim"])
        _hit((col + 24 * s, y0, col + 44 * s, y), ("render", v.uid))
        y = y0
    _hit((x0, bottom, x1, y), ("empty", None))


NAME_ROOM = 59 + 50          # a change's indent plus room for the start of its name (longer names end in ...), px at scale 1


def _name_field(nx, col, y0, y1, cy, s, c):
    """The name being renamed, as a text field in its own row (inline_edit.py: the same field as the managers')."""
    from . import inline_edit
    inline_edit.draw_field(S.edit, nx - 4 * s, y0 + 2 * s, col - 2 * s, y1 - 2 * s, nx, _fs(), s)   # ends before the camera icon


def _columns(w, s):
    """x of the Value and From columns. The setting names keep their room first, then the values; in a narrow
    panel From moves past the edge (not drawn) rather than squeezing the names out."""
    xs = [max(NAME_ROOM * s, min(170 * s, 0.5 * w)), max(NAME_ROOM * s + 60 * s, min(260 * s, 0.75 * w))]
    if S.cols:
        xs = [x * s for x in S.cols]
    xs[0] = max(xs[0], NAME_ROOM * s)
    xs[1] = max(xs[1], xs[0] + 50 * s)
    return xs


def _change_tree(scene, x0, x1, top, bottom, c):
    s = _s()
    rh = 24 * s
    _rect(x0, bottom, x1, top, c["back"])
    w = x1 - x0
    head = 24 * s
    hy = top - head / 2
    xs = _columns(w, s)
    S.ch_x0, S.ch_w = x0, w
    heads = (("Setting", 8 * s), ("Value", xs[0]), ("From", xs[1]))
    for i, (name, cx) in enumerate(heads):
        if cx > w:
            break
        nxt = heads[i + 1][1] if i + 1 < len(heads) else w
        _text(x0 + cx, hy - 0.35 * _fs(), _clip(name, nxt - cx - 8 * s), c["text"])
        _hit((x0 + cx - 4 * s, top - head, x0 + min(nxt, w) - 10 * s, top), ("head", name))
        if i:
            _rect(x0 + cx - 6 * s, top - head, x0 + cx - 5 * s, top, c["edge"])
            _hit((x0 + cx - 10 * s, top - head, x0 + cx - 1 * s, top), ("col", i - 1))
    _rect(x0, top - head - 1 * s, x1, top - head, c["edge"])
    _hit((x0, bottom, x1, top - head), ("changes_area", None))
    if not (0 <= scene.b4d_var_index < len(V.items(scene))):
        return
    uid = V.items(scene)[scene.b4d_var_index].uid
    lines = []
    for folder, items in rows_for(scene, uid) or [("Objects", [])]:
        fk = "f:" + folder
        lines.append(("folder", folder, 0, fk, "", "", True, ""))
        if fk not in S.open:
            continue
        for ref, name, kind, groups in items:
            ek = "e:" + ref
            lines.append(("item", name, 1, ek, "", "", True, kind))
            if ek not in S.open:
                continue
            for g, rows in groups:
                gk = "g:%s:%s" % (ref, g)
                lines.append(("group", g, 2, gk, "", "", True, ""))
                if gk not in S.open:
                    continue
                for key, setting, val, src, own in rows:
                    lines.append(("change", setting, 3, key, val, src, own, ""))
    fit = max(1, int((top - head - bottom) / rh))
    S.ch_scroll = max(0, min(S.ch_scroll, max(0, len(lines) - fit)))
    y = top - head - 1 * s
    parents = {}
    for kind, text, dp, key, val, src, own, ik in lines[S.ch_scroll:S.ch_scroll + fit]:
        y0 = y - rh
        cy = (y0 + y) / 2
        bx = x0 + (11 + 16 * dp) * s
        if kind == "change" and key in S.sel_changes:
            _rect(x0, y0, x1, y, c["sel"])
        if dp and dp - 1 in parents:
            px = x0 + (11 + 16 * (dp - 1)) * s
            _dots(px, parents[dp - 1] - 5 * s, px, cy, s, c["dim"])
            _dots(px, cy, bx - (5 * s if kind != "change" else -4 * s), cy, s, c["dim"])
        if kind != "change":
            _box(bx, cy, s, key in S.open, c)
            parents[dp] = cy
            for d2 in [k for k in parents if k > dp]:
                del parents[d2]
            if kind == "item":
                icon_item(bx + 8 * s, cy, s, c["text"], ik)
                tx = bx + 28 * s
            elif kind == "folder":
                icon_folder(bx + 9 * s, cy, s, c["dim"])
                tx = bx + 30 * s
            else:
                tx = bx + 10 * s
            _text(tx, cy - 0.35 * _fs(), _clip(text, w - 6 * s - (tx - x0)), c["text"])
            _hit((bx - 8 * s, y0, x1, y), ("fold", key))
        else:
            color = c["text_sel"] if key in S.sel_changes else (c["text"] if own else c["dim"])
            _text(bx, cy - 0.35 * _fs(), _clip(text, xs[0] - 8 * s - (bx - x0)), color)
            if xs[0] < w - 10 * s:
                _text(x0 + xs[0], cy - 0.35 * _fs(), _clip(val, min(xs[1], w) - xs[0] - 6 * s), color)
            if xs[1] < w - 20 * s:
                _text(x0 + xs[1], cy - 0.35 * _fs(), _clip(src, w - xs[1] - 6 * s), color)
            _hit((x0, y0, x1, y), ("change", key))
        y = y0


def shows(area):
    return area is not None and roles.role(area) == "ATTRIBUTES" and \
        getattr(bpy.context.window_manager, "b4d_right_tab", "") == "VARIATIONS"


def top_of(region):
    """Where the manager starts: under the tab strip the panel draws (one row and the panel's margins)."""
    s = _s()
    return region.height - int((20 + 14) * s)


def _draw_all():
    context = bpy.context
    if not shows(context.area) or context.region.type != "WINDOW":
        return
    scene = context.scene
    if not hasattr(scene, "b4d_variations"):
        return
    region = context.region
    s, w = _s(), region.width
    c = _theme()
    S.hits = []
    h = top_of(region)
    S.top = h
    y = _menu_bar(w, h, c)
    y = _toolbar(w, y, scene, c)
    need = max([(30 + 15 * V.depth(scene, v)) * s + _width(v.name) for v in V.items(scene)] + [100 * s]) + 60 * s
    split = int(min(max(w * TREE_SHARE, need), w * 0.65))
    if S.split_f is not None:
        split = int(max(80 * s, min(w - 120 * s, S.split_f * w)))
    S.split_x = split
    _tree(scene, 0, split, y, 0, c)
    _rect(split, 0, split + 1 * s, y, c["edge"])
    _change_tree(scene, split + 1 * s, w, y, 0, c)
    _hit((split - 4 * s, 0, split + 5 * s, y), ("split", None))
    if not len(V.items(scene)):
        _text(10 * s, y - 30 * s, "New makes the first variation", c["dim"])
    _draw_tip(region)


def redraw():
    V.redraw()


# --- hover tips: every part of the manager says what it does, for people new to variations --------------------------
TIP_DELAY = 0.5
TIP_TEXT = 12
TIP_WIDTH = 330
TIP_BG = (0.11, 0.11, 0.11, 0.97)
TIP_BORDER = (0.30, 0.30, 0.30, 1.0)
TIP_COLOR = (0.88, 0.88, 0.88, 1.0)
TIP_TITLE = (1.0, 1.0, 1.0, 1.0)
_tip = {}


def tip_for(action, scene):
    """(title, text) for what is under the pointer."""
    kind, arg = action
    items = V.items(scene)
    if kind == "menu":
        return {"BLENDA4D_MT_var_file": ("File", "Make, delete and record variations."),
                "BLENDA4D_MT_var_view": ("View", "Link Selection, and opening or closing every folder in the list of "
                                                 "changes."),
                "BLENDA4D_MT_var_changes": ("Changes", "Remove the selected changes, and choose which kinds of edits "
                                                       "Record Changes keeps.")}.get(arg, ("", ""))
    if kind == "tool":
        return {"new": ("New Variation",
                        "A variation is another version of this same scene: objects moved or hidden, other materials, "
                        "another camera or render setting. Default keeps the scene as it was; switching between "
                        "variations is one click. New makes one and switches to it, so what you change next belongs to "
                        "it. Double-clicking below the list does the same."),
                "record": ("Record Changes" + (" (on)" if scene.b4d_var_record else " (off)"),
                           "On: every edit you make while a variation is shown is kept in that variation only, the way "
                           "recording keys works (Auto Keying in Blender). Default is never changed by it. Off: edits "
                           "change the scene for every variation; to keep one setting per variation, right-click its "
                           "field in Attributes and choose Add to Variation. The Changes menu picks which kinds of "
                           "edits are recorded."),
                "link": ("Link Selection" + (" (on)" if bpy.context.window_manager.b4d_var_link else " (off)"),
                         "On: clicking a change in the list on the right selects its object in the Object Manager and "
                         "the viewport, so you can see what the change belongs to.")}.get(arg, ("", ""))
    if kind == "switch":
        v = V.find(scene, arg)
        if v is None:
            return ("", "")
        if v.uid == V.DEFAULT:
            return ("Show Default", "Default is the scene itself, without any variation's changes. The filled circle "
                                    "marks the variation the scene shows now.")
        return ("Show " + v.name, "The scene takes on this variation's changes and those of the variations above it in "
                                  "the tree; everything else stays as in Default. The filled circle marks the variation "
                                  "the scene shows now.")
    if kind == "row":
        v = items[arg] if 0 <= arg < len(items) else None
        if v is None:
            return ("", "")
        if v.uid == V.DEFAULT:
            return ("Default", "The scene as it is. Click to list every setting a variation changes, with Default's own "
                               "value. Right-click for New Variation.")
        parent = V.find(scene, v.parent)
        under = "" if parent is None or parent.uid == V.DEFAULT else f" It sits under {parent.name}, so it starts " \
            f"with {parent.name}'s changes and adds its own."
        return (v.name, f"Click to select it and list its changes on the right. Double-click to rename it. Right-click "
                        f"for New Child Variation, Move Up, Move Down, Move Out and Delete.{under}")
    if kind in ("camera", "render"):
        v = V.find(scene, arg)
        if v is None:
            return ("", "")
        what = "camera" if kind == "camera" else "render setting"
        own = (v.camera.name if v.camera is not None else "") if kind == "camera" else v.render
        now = (V.camera_for(scene, v.uid).name if V.camera_for(scene, v.uid) is not None else "none") \
            if kind == "camera" else (V.render_for(scene, v.uid) or "none")
        if v.uid == V.DEFAULT:
            return (f"Default's {what}", f"The {what} the scene uses without variations: {now}. Click to pick another.")
        state = f"its own: {own}." if own else f"Same as Parent (dim icon): {now}."
        return (f"{what.capitalize()} for {v.name}", f"Click to pick the {what} this variation uses. Now {state} "
                f"Same as Parent hands the choice back to the variation above it.")
    if kind == "empty":
        return ("Variations", "Double-click here for a new variation. Right-click for New, New Child and Delete.")
    if kind == "split":
        return ("Divider", "Drag to share the width between the variations and their changes.")
    if kind == "col":
        return ("Column", "Drag to make the column wider or narrower.")
    if kind == "head":
        return {"Setting": ("Setting", "What is changed: the item, the group it belongs to, and the setting's name."),
                "Value": ("Value", "The value the setting has in the selected variation."),
                "From": ("From", "Which variation gives the value. A dim row comes from a variation above, so changing "
                                 "it there changes it here too. For Default: the variations that change it.")}.get(arg, ("", ""))
    if kind == "fold":
        if arg.startswith("f:"):
            return (arg[2:], "Changes to this kind of item. Click the box to open or close the folder.")
        if arg.startswith("e:"):
            idb = V.lookup(arg[2:])
            return (getattr(idb, "name", "Item"), "The settings of this item that the variation changes. Click the box "
                                                  "to open or close it.")
        if arg.endswith(":Animation"):
            return ("Animation", "The keys this item plays in the variation. The variation has its own copy of them: "
                                 "editing them here leaves Default's keys and the other variations alone. Click the box "
                                 "to open or close it.")
        g = arg.rsplit(":", 1)[-1]
        if g in DATA_GROUP.values():
            return (g, f"The {g.lower()}'s own settings (brightness, lens, shape and so on) that the variation changes. "
                       "They belong to the object above. Click the box to open or close it.")
        return (g, "Settings of this group. Click the box to open or close it.")
    if kind == "change":
        name, setting, _icon = V.describe(arg)
        if V.split_key(arg)[1] == V.ANIM:
            return (f"{name} › Animation", "The keys this variation plays for the item (its value names them). Made "
                                           "by keying while the variation is shown, by editing keys it inherited, or "
                                           "with Add to Variation on a keyed setting. Delete or Backspace takes them "
                                           "out: the item plays the keys of the variation above (or Default's) again.")
        return (f"{name} › {setting}", "Click to select it (Cmd, Ctrl or Shift adds more). Delete or Backspace, or "
                                       "Changes › Remove Selected Changes, takes it out of the variation, so the "
                                       "value from the variation above shows again.")
    if kind == "changes_area":
        return ("Changes", "What the selected variation changes, by item. Select a variation on the left to see its "
                           "list; change something while it is shown (with Record Changes on) to add to it.")
    return ("", "")


def _wrap(text, width):
    words, lines, line = text.split(), [], ""
    for w in words:
        t = (line + " " + w).strip()
        if line and _width(t, TIP_TEXT * _s()) > width:
            lines.append(line)
            line = w
        else:
            line = t
    if line:
        lines.append(line)
    return lines


def _tip_tick():
    if not _tip or _tip.get("shown"):
        return None
    import time
    if time.monotonic() - _tip["t"] < TIP_DELAY:
        return 0.05
    _tip["shown"] = True
    redraw()
    return None


def _set_tip(context, action, x, y):
    import time
    if action is None or action[0] == "menu_open":
        _tip.clear()
        redraw()
        return
    if _tip.get("action") == action:
        _tip["x"], _tip["y"] = x, y
        return
    title, text = tip_for(action, context.scene)
    _tip.clear()
    if not title and not text:
        redraw()
        return
    _tip.update(action=action, title=title, text=text, x=x, y=y, t=time.monotonic(), shown=False)
    if not bpy.app.timers.is_registered(_tip_tick):
        bpy.app.timers.register(_tip_tick, first_interval=TIP_DELAY)
    redraw()


def _draw_tip(region):
    if not _tip.get("shown") or S.edit is not None:
        return
    s = _s()
    size = TIP_TEXT * s
    lines = _wrap(_tip["text"], min(TIP_WIDTH * s, region.width - 24 * s)) if _tip["text"] else []
    rows = ([_tip["title"]] if _tip["title"] else []) + lines
    lh = size * 1.45
    w = max(_width(r, size) for r in rows) + 16 * s
    h = lh * len(rows) + 10 * s + (4 * s if _tip["title"] and lines else 0)
    x = min(max(4 * s, _tip["x"] + 14 * s), region.width - w - 4 * s)
    y = _tip["y"] - 22 * s - h
    if y < 4 * s:
        y = min(_tip["y"] + 18 * s, region.height - h - 4 * s)
    _rect(x, y, x + w, y + h, TIP_BORDER)
    _rect(x + 1, y + 1, x + w - 1, y + h - 1, TIP_BG)
    ty = y + h - 6 * s - size
    for i, r in enumerate(rows):
        _text(x + 8 * s, ty, r, TIP_TITLE if i == 0 and _tip["title"] else TIP_COLOR, size)
        ty -= lh + (4 * s if i == 0 and _tip["title"] and lines else 0)


class BLENDA4D_OT_var_hover(bpy.types.Operator):
    bl_idname = "blenda4d.var_hover"
    bl_label = "Variations Hover"
    bl_description = "Shows what the part of the Variations manager under the pointer does"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not shows(context.area) or event.mouse_region_y > S.top:
            if _tip:
                _set_tip(context, None, 0, 0)
            return {"PASS_THROUGH"}
        x, y = event.mouse_region_x, event.mouse_region_y
        _set_tip(context, _at(x, y), x, y)
        return {"PASS_THROUGH"}


# --- clicks ----------------------------------------------------------------------------------------------------------

def _at(x, y):
    for box, action in reversed(S.hits):
        if box[0] <= x <= box[2] and box[1] <= y <= box[3]:
            return action
    return None


_last = [None, 0.0]                  # the last click: action, time (two on one place quickly = a double-click)


def _double(action, event):
    import time
    now = time.monotonic()
    dbl = event.value == "DOUBLE_CLICK" or (_last[0] == action and now - _last[1] < 0.45)
    _last[0], _last[1] = (None, 0.0) if dbl else (action, now)
    return dbl


def _do(context, action, event):
    kind, arg = action
    scene = context.scene
    dbl = _double(action, event) if kind in ("row", "empty") else False
    if kind == "menu":
        bpy.ops.wm.call_menu(name=arg)
    elif kind == "tool":
        if arg == "new":
            bpy.ops.blenda4d.var_new()
            bpy.ops.ed.undo_push(message="New Variation")      # an operator run from inside a click is no undo step
        elif arg == "record":
            scene.b4d_var_record = not scene.b4d_var_record
            bpy.ops.ed.undo_push(message="Record Changes")
        elif arg == "link":
            context.window_manager.b4d_var_link = not context.window_manager.b4d_var_link
    elif kind == "switch":
        bpy.ops.blenda4d.var_switch(uid=arg)
        bpy.ops.ed.undo_push(message="Switch Variation")
    elif kind == "row":
        S.focus = "variations"
        if dbl and V.items(scene)[arg].uid != V.DEFAULT:
            scene.b4d_var_index = arg
            bpy.ops.blenda4d.var_rename_inline("INVOKE_DEFAULT", uid=V.items(scene)[arg].uid)
            return
        if scene.b4d_var_index != arg:
            scene.b4d_var_index = arg
            S.sel_changes.clear()
    elif kind == "empty":
        S.focus = "variations"
        if dbl:
            bpy.ops.blenda4d.var_new()
            bpy.ops.ed.undo_push(message="New Variation")
    elif kind in ("camera", "render"):
        S.menu_uid = arg
        bpy.ops.wm.call_menu(name="BLENDA4D_MT_var_camera" if kind == "camera" else "BLENDA4D_MT_var_render")
    elif kind == "fold":
        S.open ^= {arg}
    elif kind == "change":
        S.focus = "changes"
        if event.ctrl or event.oskey or event.shift:
            S.sel_changes ^= {arg}
        else:
            S.sel_changes = {arg}
        if context.window_manager.b4d_var_link:
            idb = V.lookup(entry_ref(scene, V.split_key(arg)[0]))       # a light's setting: its object
            if isinstance(idb, bpy.types.Object) and idb.name in context.view_layer.objects:
                for o in context.view_layer.objects:
                    o.select_set(False)
                idb.select_set(True)
                context.view_layer.objects.active = idb


class BLENDA4D_OT_var_click(bpy.types.Operator):
    bl_idname = "blenda4d.var_click"
    bl_label = "Variations Click"
    bl_description = "A click in the Variations manager"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not shows(context.area):
            return {"PASS_THROUGH"}
        x, y = event.mouse_region_x, event.mouse_region_y
        if y > S.top:
            return {"PASS_THROUGH"}                   # the tab strip above belongs to the panel
        action = _at(x, y)
        _tip.clear()
        if action is None:
            return {"PASS_THROUGH"}
        if action[0] in ("menu", "camera", "render") and event.value == "PRESS":
            self.what = action                        # menus open when the button is let go, so that release
            context.window_manager.modal_handler_add(self)      # does not pick the item under the mouse
            return {"RUNNING_MODAL"}
        if action[0] in ("split", "col"):
            self.what = action
            if action[0] == "col":
                S.cols = [x_ / _s() for x_ in _columns(S.ch_w, _s())]
            context.window.cursor_modal_set("MOVE_X")
            context.window_manager.modal_handler_add(self)
            return {"RUNNING_MODAL"}
        _do(context, action, event)
        redraw()
        return {"FINISHED"}

    def modal(self, context, event):
        if self.what[0] in ("menu", "camera", "render"):
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                _do(context, self.what, event)
                return {"FINISHED"}
            return {"RUNNING_MODAL"} if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"} else {"CANCELLED"}
        if event.type == "MOUSEMOVE":
            s = _s()
            if self.what[0] == "split":
                S.split_f = event.mouse_region_x / max(1, context.region.width)
            else:
                i = self.what[1]
                x = (event.mouse_region_x - S.ch_x0 + 5 * s) / s
                lo = (S.cols[0] + 30) if i else 60
                hi = (S.cols[1] - 30) if i == 0 else S.ch_w / s - 10
                S.cols[i] = max(lo, min(hi, x))
            redraw()
            return {"RUNNING_MODAL"}
        if (event.type == "LEFTMOUSE" and event.value == "RELEASE") or event.type in {"ESC", "RIGHTMOUSE"}:
            context.window.cursor_modal_restore()
            redraw()
            return {"FINISHED"}
        return {"RUNNING_MODAL"}


class BLENDA4D_OT_var_rename_inline(bpy.types.Operator):
    """Rename a variation in its row: type, Enter or a click elsewhere keeps it, Esc puts the old name back"""
    bl_idname = "blenda4d.var_rename_inline"
    bl_label = "Rename Variation"
    bl_description = "Type a new name for the variation in its row"
    bl_options = {"INTERNAL"}
    uid: bpy.props.IntProperty(options={"SKIP_SAVE"})

    def invoke(self, context, event):
        v = V.find(context.scene, self.uid)
        if v is None or v.uid == V.DEFAULT:
            return {"CANCELLED"}
        S.edit = dict(inline_edit.start(v.name), uid=v.uid)
        context.window_manager.modal_handler_add(self)
        redraw()
        return {"RUNNING_MODAL"}

    def _done(self, context, keep):
        e, S.edit = S.edit, None
        v = V.find(context.scene, e["uid"]) if e else None
        if keep and v is not None and e["text"].strip() and e["text"].strip() != v.name:
            v.name = e["text"].strip()
            bpy.ops.ed.undo_push(message="Rename Variation")
        redraw()

    def modal(self, context, event):
        e = S.edit
        if e is None:
            return {"CANCELLED"}
        t, k = event.type, event.value
        if t in {"TIMER", "TIMER_REPORT", "WINDOW_DEACTIVATE"}:
            return {"PASS_THROUGH"}
        shown_here = context.area is not None and shows(context.area)
        got = inline_edit.mouse(e, event, event.mouse_x - _region_x(context), event.mouse_y - _region_y(context)) \
            if shown_here else (inline_edit.mouse(e, event, -10 ** 6, -10 ** 6))
        if got == "used":                                # a click, drag or double-click in the field
            redraw()
            return {"RUNNING_MODAL"}
        if got == "outside":
            self._done(context, True)                    # a click elsewhere keeps the name and does its own thing
            return {"FINISHED", "PASS_THROUGH"}
        if t in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if k != "PRESS":
            return {"RUNNING_MODAL"}
        done = inline_edit.key(e, event)                 # typing, shared with the Object Manager (inline_edit.py)
        if done == "keep":
            self._done(context, True)
            return {"FINISHED"}
        if done == "cancel":
            self._done(context, False)
            return {"CANCELLED"}
        redraw()
        return {"RUNNING_MODAL"}                         # keys typed into the name do nothing else


def _region_x(context):
    r = _manager_region(context)
    return r.x if r else 0


def _region_y(context):
    r = _manager_region(context)
    return r.y if r else 0


def _manager_region(context):
    for a in context.window.screen.areas:
        if shows(a):
            return next((r for r in a.regions if r.type == "WINDOW"), None)
    return None


class BLENDA4D_OT_var_context(bpy.types.Operator):
    bl_idname = "blenda4d.var_context"
    bl_label = "Variations Menu"
    bl_description = "Right-click in the Variations manager"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not shows(context.area) or event.mouse_region_y > S.top:
            return {"PASS_THROUGH"}
        action = _at(event.mouse_region_x, event.mouse_region_y)
        if action is not None and action[0] == "row":
            context.scene.b4d_var_index = action[1]
        if action is not None and action[0] == "change":
            if action[1] not in S.sel_changes:
                S.sel_changes = {action[1]}
            bpy.ops.wm.call_menu(name="BLENDA4D_MT_var_changes")
            return {"FINISHED"}
        bpy.ops.wm.call_menu(name="BLENDA4D_MT_var_context")
        return {"FINISHED"}


class BLENDA4D_OT_var_key(bpy.types.Operator):
    bl_idname = "blenda4d.var_key"
    bl_label = "Delete in Variations"
    bl_description = "Delete the selected variation, or the selected changes"
    bl_options = {"INTERNAL", "UNDO"}

    def invoke(self, context, event):
        if not shows(context.area):
            return {"PASS_THROUGH"}
        scene = context.scene
        if S.focus == "changes" and S.sel_changes:
            uid = V.items(scene)[scene.b4d_var_index].uid
            V.remove_change(scene, uid, list(S.sel_changes))
            S.sel_changes.clear()
        elif 0 < scene.b4d_var_index < len(V.items(scene)):
            V.delete(scene, V.items(scene)[scene.b4d_var_index].uid)
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_var_wheel(bpy.types.Operator):
    bl_idname = "blenda4d.var_wheel"
    bl_label = "Variations Scroll"
    bl_description = "Scroll the Variations manager's lists"
    bl_options = {"INTERNAL"}
    amount: bpy.props.IntProperty()

    def invoke(self, context, event):
        if not shows(context.area) or event.mouse_region_y > S.top:
            return {"PASS_THROUGH"}
        if event.mouse_region_x > S.split_x:
            S.ch_scroll += self.amount
        else:
            S.scroll += self.amount
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_var_remove_selected(bpy.types.Operator):
    bl_idname = "blenda4d.var_remove_selected"
    bl_label = "Remove Changes"
    bl_description = ("Take the selected changes out of the variation. Those settings then show the value of the "
                      "variation above it (or Default's)")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(S.sel_changes)

    def execute(self, context):
        scene = context.scene
        V.remove_change(scene, V.items(scene)[scene.b4d_var_index].uid, list(S.sel_changes))
        S.sel_changes.clear()
        return {"FINISHED"}


class BLENDA4D_OT_var_set(bpy.types.Operator):
    bl_idname = "blenda4d.var_set"
    bl_label = "Set Camera or Render Setting"
    bl_description = ("Pick the camera or render setting this variation uses. Same as Parent hands the choice back to "
                      "the variation above it")
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    what: bpy.props.StringProperty(options={"SKIP_SAVE"})
    name: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        v = V.find(context.scene, S.menu_uid)
        if v is None:
            return {"CANCELLED"}
        if self.what == "camera":
            v.camera = bpy.data.objects.get(self.name) if self.name else None
        else:
            v.render = self.name
        redraw()
        return {"FINISHED"}


# --- menus -----------------------------------------------------------------------------------------------------------

def _check(on):
    return "CHECKBOX_HLT" if on else "CHECKBOX_DEHLT"


class BLENDA4D_MT_var_file(bpy.types.Menu):
    bl_label = "File"

    def draw(self, context):
        lay = self.layout
        lay.operator("blenda4d.var_new", text="New Variation")
        lay.operator("blenda4d.var_new", text="New Child Variation").child = True
        lay.operator("blenda4d.var_delete", text="Delete Variation")
        lay.separator()
        lay.prop(context.scene, "b4d_var_record", text="Record Changes")


class BLENDA4D_MT_var_view(bpy.types.Menu):
    bl_label = "View"

    def draw(self, context):
        lay = self.layout
        lay.prop(context.window_manager, "b4d_var_link", text="Link Selection to the Object Manager")
        lay.separator()
        lay.operator("blenda4d.var_fold", text="Open All").open = True
        lay.operator("blenda4d.var_fold", text="Close All").open = False


class BLENDA4D_MT_var_changes(bpy.types.Menu):
    bl_label = "Changes"

    def draw(self, context):
        lay = self.layout
        lay.operator("blenda4d.var_remove_selected", text="Remove Selected Changes")
        lay.separator()
        lay.label(text="Record")
        on = context.scene.b4d_var_what
        for key, label, _tip in V.WHAT:
            lay.operator("blenda4d.var_record_what", text=label, icon=_check(key in on)).what = key


class BLENDA4D_MT_var_context(bpy.types.Menu):
    bl_label = "Variations"

    def draw(self, context):
        lay = self.layout
        lay.operator("blenda4d.var_new", text="New Variation")
        lay.operator("blenda4d.var_new", text="New Child Variation").child = True
        lay.separator()
        lay.operator("blenda4d.var_move", text="Move Up").step = -1
        lay.operator("blenda4d.var_move", text="Move Down").step = 1
        lay.operator("blenda4d.var_move", text="Move Out").step = 0
        lay.separator()
        lay.operator("blenda4d.var_delete", text="Delete Variation")


class BLENDA4D_MT_var_camera(bpy.types.Menu):
    bl_label = "Camera"

    def draw(self, context):
        lay = self.layout
        v = V.find(context.scene, S.menu_uid)
        cur = v.camera.name if v is not None and v.camera is not None else ""
        if S.menu_uid != V.DEFAULT:
            op = lay.operator("blenda4d.var_set", text="Same as Parent", icon="CHECKMARK" if not cur else "BLANK1")
            op.what, op.name = "camera", ""
            lay.separator()
        for ob in context.scene.objects:
            if ob.type == "CAMERA":
                op = lay.operator("blenda4d.var_set", text=ob.name, icon="CHECKMARK" if ob.name == cur else "BLANK1")
                op.what, op.name = "camera", ob.name


class BLENDA4D_MT_var_render(bpy.types.Menu):
    bl_label = "Render Setting"

    def draw(self, context):
        lay = self.layout
        v = V.find(context.scene, S.menu_uid)
        cur = v.render if v is not None else ""
        if S.menu_uid != V.DEFAULT:
            op = lay.operator("blenda4d.var_set", text="Same as Parent", icon="CHECKMARK" if not cur else "BLANK1")
            op.what, op.name = "render", ""
            lay.separator()
        for r in getattr(context.scene, "b4d_rsets", ()):
            op = lay.operator("blenda4d.var_set", text=r.name, icon="CHECKMARK" if r.name == cur else "BLANK1")
            op.what, op.name = "render", r.name


class BLENDA4D_OT_var_record_what(bpy.types.Operator):
    bl_idname = "blenda4d.var_record_what"
    bl_label = "Record"
    bl_description = ("Turn recording of this kind of edit on or off. Kinds that are off change the scene for every "
                      "variation even while Record Changes is on")
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}
    what: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        on = set(context.scene.b4d_var_what)
        on ^= {self.what}
        context.scene.b4d_var_what = on
        return {"FINISHED"}


class BLENDA4D_OT_var_fold(bpy.types.Operator):
    bl_idname = "blenda4d.var_fold"
    bl_label = "Open or Close All"
    bl_description = "Open or close every folder and item in the list of changes"
    bl_options = {"INTERNAL"}
    open: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        scene = context.scene
        keys = set()
        if 0 <= scene.b4d_var_index < len(V.items(scene)):
            for folder, items in rows_for(scene, V.items(scene)[scene.b4d_var_index].uid):
                keys.add("f:" + folder)
                for ref, _n, _k, groups in items:
                    keys.add("e:" + ref)
                    keys.update("g:%s:%s" % (ref, g) for g, _r in groups)
        S.open = (S.open | keys) if self.open else set()
        redraw()
        return {"FINISHED"}


classes = (BLENDA4D_OT_var_click, BLENDA4D_OT_var_hover, BLENDA4D_OT_var_rename_inline, BLENDA4D_OT_var_context, BLENDA4D_OT_var_key, BLENDA4D_OT_var_wheel,
           BLENDA4D_OT_var_remove_selected, BLENDA4D_OT_var_set, BLENDA4D_OT_var_record_what, BLENDA4D_OT_var_fold, BLENDA4D_MT_var_file,
           BLENDA4D_MT_var_view, BLENDA4D_MT_var_changes, BLENDA4D_MT_var_context, BLENDA4D_MT_var_camera,
           BLENDA4D_MT_var_render)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    _handles.append(bpy.types.SpaceProperties.draw_handler_add(_draw_all, (), "WINDOW", "POST_PIXEL"))
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Property Editor", space_type="PROPERTIES")
        for value in ("PRESS", "DOUBLE_CLICK"):
            _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_var_click.bl_idname, "LEFTMOUSE", value, head=True)))
        for mods in ({"shift": True}, {"oskey": True}, {"ctrl": True}):
            _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_var_click.bl_idname, "LEFTMOUSE", "PRESS", head=True, **mods)))
        _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_var_context.bl_idname, "RIGHTMOUSE", "PRESS", head=True)))
        _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_var_hover.bl_idname, "MOUSEMOVE", "ANY", head=True)))
        for key in ("DEL", "BACK_SPACE"):
            _keymaps.append((km, km.keymap_items.new(BLENDA4D_OT_var_key.bl_idname, key, "PRESS", head=True)))
        kv = kc.keymaps.new(name="View2D Buttons List", space_type="EMPTY")
        for key, amount in (("WHEELUPMOUSE", -2), ("WHEELDOWNMOUSE", 2)):
            kmi = kv.keymap_items.new(BLENDA4D_OT_var_wheel.bl_idname, key, "PRESS", head=True)
            kmi.properties.amount = amount
            _keymaps.append((kv, kmi))


def unregister():
    for km, kmi in _keymaps:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass
    _keymaps.clear()
    while _handles:
        bpy.types.SpaceProperties.draw_handler_remove(_handles.pop(), "WINDOW")
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
