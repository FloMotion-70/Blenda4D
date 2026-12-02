"""Renaming in place: a name turns into a text field right in its row (Blenda never renames through a pop-up).

A manager keeps an edit as a dict {"text", "cursor", "all", "box"}, draws it with draw_field() where the name was, and
passes the keys of its modal operator to key(). Only typing is handled here; what a kept name renames is the manager's.
"""
import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader


def start(text):
    """A new edit of this name, all of it marked so typing replaces it."""
    return {"text": text, "cursor": len(text), "all": True, "box": None}


def key(e, event):
    """Apply one key press to the edit. Returns "keep" (Enter), "cancel" (Esc) or None (still typing)."""
    t, cmd = event.type, event.oskey or event.ctrl
    text, cur = e["text"], e["cursor"]
    if t in {"RET", "NUMPAD_ENTER"}:
        return "keep"
    if t == "ESC":
        return "cancel"
    if t == "A" and cmd:
        e["all"] = True
        return None
    if t in {"BACK_SPACE", "DEL"}:
        if e["all"]:
            text, cur = "", 0
        elif t == "BACK_SPACE" and cur > 0:
            text, cur = text[:cur - 1] + text[cur:], cur - 1
        elif t == "DEL" and cur < len(text):
            text = text[:cur] + text[cur + 1:]
        e["all"] = False
    elif t in {"LEFT_ARROW", "RIGHT_ARROW", "HOME", "END"}:
        if e["all"]:
            cur = 0 if t in {"LEFT_ARROW", "HOME"} else len(text)
        else:
            cur = {"LEFT_ARROW": max(0, cur - 1), "RIGHT_ARROW": min(len(text), cur + 1), "HOME": 0, "END": len(text)}[t]
        e["all"] = False
    elif event.unicode and event.unicode.isprintable() and not cmd:
        if e["all"]:
            text, cur = "", 0
        text, cur = text[:cur] + event.unicode + text[cur:], cur + len(event.unicode)
        e["all"] = False
    e["text"], e["cursor"] = text, cur
    return None


def inside(e, x, y):
    """True when region pixel (x, y) is in the field (a click there moves the caret, not ends the edit)."""
    b = e.get("box")
    return bool(b) and b[0] <= x <= b[2] and b[1] <= y <= b[3]


def click_in(e):
    """A click inside the field: the caret goes to the end."""
    e["all"], e["cursor"] = False, len(e["text"])


def _rect(shader, x0, y0, x1, y1, col):
    shader.uniform_float("color", col)
    batch_for_shader(shader, "TRIS", {"pos": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]},
                     indices=[(0, 1, 2), (0, 2, 3)]).draw(shader)


def draw_field(e, x0, y0, x1, y1, tx, size, s):
    """The field from x0 to x1 (region pixels), its text starting at tx in font size `size`, in the theme's text-field
    colours: the text, all of it marked at first, or a caret. Long names slide so the caret stays in view."""
    th = bpy.context.preferences.themes[0].user_interface.wcol_text
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    e["box"] = (x0, y0, x1, y1)
    _rect(shader, x0, y0, x1, y1, (*th.outline[:3], 1.0))
    _rect(shader, x0 + 1, y0 + 1, x1 - 1, y1 - 1, (*th.inner_sel[:3], 1.0))
    fid = 0
    blf.size(fid, size)
    text, cur = e["text"], e["cursor"]
    shift = max(0.0, blf.dimensions(fid, text[:cur])[0] - (x1 - tx - 6 * s))
    x = tx - shift
    ty = y0 + (y1 - y0 - size * 0.72) / 2
    if e["all"] and text:
        _rect(shader, x - 1 * s, y0 + 2 * s, min(x1 - 2 * s, x + blf.dimensions(fid, text)[0] + 1 * s), y1 - 2 * s,
              (*th.item[:3], 0.9))
    gpu.state.scissor_test_set(True)
    gpu.state.scissor_set(int(x0 + 1), int(y0), max(1, int(x1 - x0 - 2)), int(y1 - y0))
    blf.color(fid, *th.text_sel[:3], 1.0)
    blf.position(fid, x, ty, 0)
    blf.draw(fid, text)
    gpu.state.scissor_test_set(False)
    if not e["all"]:
        cx = x + blf.dimensions(fid, text[:cur])[0]
        _rect(shader, cx, y0 + 3 * s, cx + max(1.0, s), y1 - 3 * s, (*th.text_sel[:3], 1.0))
