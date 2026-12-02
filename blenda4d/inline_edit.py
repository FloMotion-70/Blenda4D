"""Renaming in place: a name turns into a text field right where it is (Blenda never renames through a pop-up).

An edit is a dict {"text", "cursor", "anchor", ...}: the text is selected from anchor to cursor. Typing, pasting,
Backspace and Delete replace or remove only the selection. A press and drag across the text selects part of it, a
double-click a word, Cmd/Ctrl+A all of it; Shift with the arrows, Home or End extends the selection; Cmd/Ctrl+C, X and V
copy, cut and paste. Enter keeps the name, Esc puts the old one back.

A manager draws the field with draw_field() where the name was and passes its modal operator's events to mouse() and
key(). Names in Blender-drawn lists use field() and begin() below instead. What a kept name renames is the caller's.
"""
import time

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

WORD = str.isalnum


def start(text):
    """A new edit of this name, all of it selected so typing replaces it."""
    return {"text": text, "cursor": len(text), "anchor": 0, "box": None, "drag": False, "last": None}


def selection(e):
    a, b = sorted((e["anchor"], e["cursor"]))
    return a, b


def _put(e, new):
    """Replace the selection with `new`; the caret goes after it."""
    a, b = selection(e)
    e["text"] = e["text"][:a] + new + e["text"][b:]
    e["cursor"] = e["anchor"] = a + len(new)


def _word_edge(text, i, step):
    """The next word edge from i going left (step -1) or right (+1)."""
    n = len(text)
    if step < 0:
        while i > 0 and not WORD(text[i - 1]):
            i -= 1
        while i > 0 and WORD(text[i - 1]):
            i -= 1
    else:
        while i < n and not WORD(text[i]):
            i += 1
        while i < n and WORD(text[i]):
            i += 1
    return i


def select_word(e, i):
    """Select the word at character i (or the run of spaces/signs there)."""
    text = e["text"]
    if not text:
        return
    i = min(max(i, 0), len(text))
    k = WORD(text[i]) if i < len(text) else WORD(text[i - 1])
    a = b = i
    while a > 0 and WORD(text[a - 1]) == k:
        a -= 1
    while b < len(text) and WORD(text[b]) == k:
        b += 1
    e["anchor"], e["cursor"] = a, b


def key(e, event):
    """Apply one key press to the edit. Returns "keep" (Enter), "cancel" (Esc) or None (still typing)."""
    t, cmd, shift = event.type, event.oskey or event.ctrl, event.shift
    text, cur = e["text"], e["cursor"]
    wm = bpy.context.window_manager
    if t in {"RET", "NUMPAD_ENTER"}:
        return "keep"
    if t == "ESC":
        return "cancel"
    a, b = selection(e)
    if cmd and t == "A":
        e["anchor"], e["cursor"] = 0, len(text)
    elif cmd and t in {"C", "X"}:
        if a != b:
            wm.clipboard = text[a:b]
            if t == "X":
                _put(e, "")
    elif cmd and t == "V":
        paste = "".join(ch for ch in (wm.clipboard or "").split("\n")[0] if ch.isprintable())
        _put(e, paste)
    elif t in {"BACK_SPACE", "DEL"}:
        if a == b:                                   # no selection: the letter before or after the caret
            if t == "BACK_SPACE":
                e["anchor"] = _word_edge(text, cur, -1) if (event.alt or cmd) else max(0, cur - 1)
            else:
                e["anchor"] = _word_edge(text, cur, 1) if (event.alt or cmd) else min(len(text), cur + 1)
        _put(e, "")
    elif t in {"LEFT_ARROW", "RIGHT_ARROW", "HOME", "END"}:
        step = -1 if t in {"LEFT_ARROW", "HOME"} else 1
        if t in {"HOME", "END"} or cmd:
            to = 0 if step < 0 else len(text)
        elif event.alt:
            to = _word_edge(text, cur, step)
        elif a != b and not shift:                   # a selection: the arrow goes to its edge
            to = a if step < 0 else b
        else:
            to = min(max(cur + step, 0), len(text))
        e["cursor"] = to
        if not shift:
            e["anchor"] = to
    elif event.unicode and event.unicode.isprintable() and not cmd:
        _put(e, event.unicode)
    return None


def inside(e, x, y):
    """True when region pixel (x, y) is in the field."""
    b = e.get("box")
    return bool(b) and b[0] <= x <= b[2] and b[1] <= y <= b[3]


def index_at(e, x):
    """The caret place nearest region pixel x in the field's text."""
    text, tx, size = e["text"], e.get("tx"), e.get("size")
    if tx is None or not size:
        return len(text)
    blf.size(0, size)
    best, gap = 0, abs(x - tx)
    for i in range(1, len(text) + 1):
        d = abs(x - (tx + blf.dimensions(0, text[:i])[0]))
        if d < gap:
            best, gap = i, d
    return best


def mouse(e, event, x, y):
    """A mouse event at region pixel (x, y) while the name is edited. Returns "used" (the field took it: stay
    editing, swallow it), "outside" (a press elsewhere: keep the name, let the click do its own thing) or None."""
    t, k = event.type, event.value
    if t in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
        if e.get("drag"):
            e["cursor"] = index_at(e, x)
            return "used"
        return None
    if t == "LEFTMOUSE" and k == "RELEASE":
        if e.get("drag"):
            e["drag"] = False
            return "used"
        return None
    if t in {"LEFTMOUSE", "RIGHTMOUSE", "MIDDLEMOUSE"} and k in {"PRESS", "DOUBLE_CLICK"}:
        if not inside(e, x, y):
            return "outside"
        if t != "LEFTMOUSE":
            return "used"
        i = index_at(e, x)
        now = time.monotonic()
        last = e.get("last")
        slow = bpy.context.preferences.inputs.mouse_double_click_time / 1000.0
        if k == "DOUBLE_CLICK" or (last and now - last[0] <= slow and abs(x - last[1]) < 6):
            select_word(e, i)                        # a double-click selects the word under it
            e["last"], e["drag"] = None, False
            return "used"
        e["last"] = (now, x)
        e["cursor"] = i
        if not event.shift:
            e["anchor"] = i
        e["drag"] = True                             # dragging selects from here
        return "used"
    return None


def _rect(shader, x0, y0, x1, y1, col):
    shader.uniform_float("color", col)
    batch_for_shader(shader, "TRIS", {"pos": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]},
                     indices=[(0, 1, 2), (0, 2, 3)]).draw(shader)


def draw_field(e, x0, y0, x1, y1, tx, size, s):
    """The field from x0 to x1 (region pixels), its text starting at tx in font size `size`, in the theme's text-field
    colours: the text, the selection marked, else a caret. Long names slide so the caret stays in view."""
    th = bpy.context.preferences.themes[0].user_interface.wcol_text
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    e["box"] = (x0, y0, x1, y1)
    _rect(shader, x0, y0, x1, y1, (*th.outline[:3], 1.0))
    _rect(shader, x0 + 1, y0 + 1, x1 - 1, y1 - 1, (*th.inner_sel[:3], 1.0))
    fid = 0
    blf.size(fid, size)
    text, cur = e["text"], e["cursor"]
    room = x1 - tx - 6 * s                          # the text scrolls only when the caret would leave the field
    shift = e.get("shift", 0.0)
    cx = blf.dimensions(fid, text[:cur])[0] - shift
    if cx > room:
        shift += cx - room
    elif cx < 0:
        shift += cx
    shift = max(0.0, min(shift, blf.dimensions(fid, text)[0] - room))
    e["shift"] = shift
    x = tx - shift
    e["tx"], e["size"] = x, size                    # where each letter is, for the mouse
    ty = y0 + (y1 - y0 - size * 0.72) / 2
    a, b = selection(e)
    if a != b and text:
        sx0 = x + blf.dimensions(fid, text[:a])[0]
        sx1 = x + blf.dimensions(fid, text[:b])[0]
        _rect(shader, max(x0 + 1, sx0 - 1 * s), y0 + 2 * s, min(x1 - 2 * s, sx1 + 1 * s), y1 - 2 * s,
              (*th.item[:3], 0.9))
    gpu.state.scissor_test_set(True)
    gpu.state.scissor_set(int(x0 + 1), int(y0), max(1, int(x1 - x0 - 2)), int(y1 - y0))
    blf.color(fid, *th.text_sel[:3], 1.0)
    blf.position(fid, x, ty, 0)
    blf.draw(fid, text)
    gpu.state.scissor_test_set(False)
    if a == b:
        cx = x + blf.dimensions(fid, text[:cur])[0]
        _rect(shader, cx, y0 + 3 * s, cx + max(1.0, s), y1 - 3 * s, (*th.text_sel[:3], 1.0))


# --- names in Blender-drawn lists (layout tabs, asset folders, render settings, the Material Manager) -----------------
# Blender gives no position for a button drawn by a layout. So while a name is edited the list draws, in the name's
# place, a label of a known width with a small marker picture (magenta over green); a draw handler finds the marker in
# what was just drawn and draws the real text field over it, the same field the managers draw. The modal operator
# below takes the mouse and the keys.
LIVE = {}                    # {"key", "edit", "old", "keep", "units", "region"}: the one list name being edited
_marker = {}                 # {"pcoll", "id"}: the marker picture
_handlers = []


def redraw():
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            a.tag_redraw()


def begin(key, text, keep):
    """Start editing the name `text` of the list item `key` in place; keep(new) is called with a changed name."""
    LIVE.clear()
    LIVE.update(key=key, edit=start(text), old=text, keep=keep)
    bpy.ops.blenda4d.inline_rename("INVOKE_DEFAULT")
    redraw()


def editing(key):
    return bool(LIVE) and LIVE.get("key") == key


def _marker_id():
    if "id" not in _marker:
        import bpy.utils.previews
        pc = bpy.utils.previews.new()
        pv = pc.new("b4d_inline_marker")
        pv.image_size = (16, 16)
        green, magenta = [0.0, 1.0, 0.0, 1.0], [1.0, 0.0, 1.0, 1.0]
        pv.image_pixels_float = green * 128 + magenta * 128          # rows from the bottom: green under magenta
        _marker.update(pcoll=pc, id=pv.icon_id)
    return _marker["id"]


def text_units(text):
    """About how many layout units a name takes, with room for the field's edges."""
    blf.size(0, 11)
    return blf.dimensions(0, text)[0] / 20.0 + 1.2


def field(layout, key, icon="NONE", units=None):
    """Draw the place of the name being edited, where the list's name button is. Returns False when `key` is not
    being edited. `units`: the field's width in layout units (the name's own width when not given)."""
    if not editing(key):
        return False
    units = units or max(4.0, text_units(LIVE["edit"]["text"]) + 1.0)
    LIVE["units"] = units
    row = layout.row(align=True)
    row.ui_units_x = units
    row.label(text=" ", icon_value=_marker_id())
    return True


def _find_marker(region):
    """(x0, y_mid, scale) of the marker in what the region has drawn, or None."""
    import numpy as np
    w, h = region.width, region.height
    if w < 4 or h < 4:
        return None
    try:
        buf = gpu.state.active_framebuffer_get().read_color(0, 0, w, h, 4, 0, "UBYTE")
        px = np.asarray(buf).reshape(h, w, 4)
    except Exception:
        return None
    r, g, b = px[..., 0].astype(np.int16), px[..., 1].astype(np.int16), px[..., 2].astype(np.int16)
    mag = (r > 240) & (g < 15) & (b > 240)
    grn = (r < 15) & (g > 240) & (b < 15)
    hit = np.zeros((h, w), dtype=bool)
    for d in (1, 2, 3):                                  # green just under magenta: only the marker looks like that
        hit[:-d] |= grn[:-d] & mag[d:]
    ys, xs = np.nonzero(hit)
    if not len(xs):
        return None
    x0, x1 = int(xs.min()), int(xs.max())
    scale = (x1 - x0 + 1) / 16.0
    return x0, float(ys.mean()) + 0.5, scale


def _draw_live():
    """In each manager drawn while a list name is edited: find the marker and draw the field over it."""
    if not LIVE or "units" not in LIVE:
        return
    region = bpy.context.region
    found = _find_marker(region)
    if found is None:
        if LIVE.get("region") == region.as_pointer():
            LIVE.pop("region", None)
        return
    x0, ymid, sc = found
    unit = 20.0 * sc
    e = LIVE["edit"]
    fx0 = x0 - 3 * sc
    fx1 = fx0 + LIVE["units"] * unit - 2 * sc
    fy0, fy1 = ymid - unit * 0.48, ymid + unit * 0.48
    LIVE["region"] = region.as_pointer()
    LIVE["origin"] = (region.x, region.y)
    draw_field(e, fx0, fy0, fx1, fy1, fx0 + 5 * sc, 11 * sc, sc)
    gpu.state.blend_set("NONE")


def shown():
    """The edited name (for a list sizing its row)."""
    return LIVE["edit"]["text"] if LIVE else ""


def finish(keep):
    e, fn, old = LIVE.get("edit"), LIVE.get("keep"), LIVE.get("old")
    LIVE.clear()
    new = e["text"].strip() if e else ""
    if keep and fn is not None and new and new != old:
        fn(new)
    redraw()


class BLENDA4D_OT_inline_rename(bpy.types.Operator):
    bl_idname = "blenda4d.inline_rename"
    bl_label = "Rename"
    bl_description = ("Rename right in the list: drag across the name to select part of it, type to replace it; "
                      "Enter or a click elsewhere keeps the name, Esc puts the old one back")
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if not LIVE:
            return {"CANCELLED"}
        self._key = LIVE["key"]
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if not LIVE or LIVE.get("key") != self._key:
            return {"CANCELLED"}                       # another rename took over
        t, k = event.type, event.value
        if t in {"TIMER", "TIMER_REPORT", "WINDOW_DEACTIVATE"}:
            return {"PASS_THROUGH"}
        e = LIVE["edit"]
        ox, oy = LIVE.get("origin", (0, 0)) if LIVE.get("region") else (-10 ** 6, -10 ** 6)
        got = mouse(e, event, event.mouse_x - ox, event.mouse_y - oy)
        if got == "used":
            redraw()
            return {"RUNNING_MODAL"}
        if got == "outside":
            finish(True)                               # a click elsewhere keeps the name and does its own thing
            return {"FINISHED", "PASS_THROUGH"}
        if t in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"} or k != "PRESS":
            return {"PASS_THROUGH"} if t in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"} else {"RUNNING_MODAL"}
        done = key(e, event)
        if done is not None:
            finish(done == "keep")
            return {"FINISHED"} if done == "keep" else {"CANCELLED"}
        redraw()
        return {"RUNNING_MODAL"}                       # keys typed into the name do nothing else


CLASSES = (BLENDA4D_OT_inline_rename,)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    _handlers.append(bpy.types.SpaceProperties.draw_handler_add(_draw_live, (), "WINDOW", "POST_PIXEL"))


def unregister():
    LIVE.clear()
    for h in _handlers:
        bpy.types.SpaceProperties.draw_handler_remove(h, "WINDOW")
    _handlers.clear()
    if "pcoll" in _marker:
        import bpy.utils.previews
        bpy.utils.previews.remove(_marker["pcoll"])
    _marker.clear()
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
