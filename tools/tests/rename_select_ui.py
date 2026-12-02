# UI run of selecting part of a name while renaming it in place, in the Object Manager, the Variations list, the
# Material Manager and an Asset Browser folder (a name in a Blender-drawn list): press, move and let go across part of
# the name, then type, and only that part changes. Also: Shift+arrow extends a selection, a double-click selects a
# word, Cmd+C / Cmd+V copy and paste, Backspace removes only the selection, a click places the caret, Esc puts the old
# name back.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> \
#     Blender --factory-startup --enable-event-simulate --window-geometry 100 60 1700 1000 --python tools/tests/rename_select_ui.py
import os
import sys
import traceback

import blf
import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import blenda4d  # noqa: E402

blenda4d.register()
from blenda4d import assets, assets_library as lib, inline_edit as IE, managers as M, matman, roles, switch  # noqa: E402,E501
from blenda4d import variations as V  # noqa: E402

OUT = os.environ.get("B4D_OUT", "/tmp")
FAIL = []
_mouse = [0, 0]


def win():
    return bpy.context.window_manager.windows[0]


def check(what, cond, info=""):
    print("SELECT", "ok  " if cond else "FAIL", what, info, flush=True)
    if not cond:
        FAIL.append(what)


def shot(name):
    with bpy.context.temp_override(window=win()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=os.path.join(OUT, name + ".png"))


def redraw():
    for a in win().screen.areas:
        a.tag_redraw()


def move(x, y):
    _mouse[:] = [int(x), int(y)]
    win().event_simulate("MOUSEMOVE", "NOTHING", x=int(x), y=int(y))


def click(x, y, double=False):
    move(x, y)
    for _ in range(2 if double else 1):
        win().event_simulate("LEFTMOUSE", "PRESS", x=int(x), y=int(y))
        win().event_simulate("LEFTMOUSE", "RELEASE", x=int(x), y=int(y))


def key(t, n=1, **mods):
    for _ in range(n):
        win().event_simulate(t, "PRESS", x=_mouse[0], y=_mouse[1], **mods)
        win().event_simulate(t, "RELEASE", x=_mouse[0], y=_mouse[1], **mods)
    if mods:
        for k in ("LEFT_SHIFT", "LEFT_CTRL", "LEFT_ALT", "OSKEY"):
            win().event_simulate(k, "RELEASE", x=_mouse[0], y=_mouse[1])


def typed(text):
    for ch in text:
        win().event_simulate("A", "PRESS", unicode=ch, x=_mouse[0], y=_mouse[1])
        win().event_simulate("A", "RELEASE", x=_mouse[0], y=_mouse[1])


def wait(n):
    for _ in range(n):
        yield


def area(role):
    a = next(a for a in win().screen.areas if roles.role(a) == role)
    return a, next(r for r in a.regions if r.type == "WINDOW")


def letter_x(e, origin, i):
    """Window x of the caret place before letter i of the field's text."""
    blf.size(0, e["size"])
    return origin[0] + e["tx"] + blf.dimensions(0, e["text"][:i])[0]


def field_y(e, origin):
    b = e["box"]
    return origin[1] + (b[1] + b[3]) / 2


def drag_select(e, origin, i, j):
    """Press before letter i, move across, let go before letter j."""
    y = field_y(e, origin)
    x0, x1 = letter_x(e, origin, i), letter_x(e, origin, j)
    move(x0, y)
    win().event_simulate("LEFTMOUSE", "PRESS", x=int(x0), y=int(y))
    yield
    for k in range(1, 5):
        move(x0 + (x1 - x0) * k / 4, y)
        yield
    win().event_simulate("LEFTMOUSE", "RELEASE", x=int(x1), y=int(y))
    yield


def exercise(label, get_edit, origin, renamed, first):
    """The same steps on any field. get_edit(): the edit; renamed(): the item's name now; first: its name."""
    e = get_edit()
    check(f"{label}: the name is a field", e is not None and e.get("tx") is not None, e and e.get("text"))
    if e is None or e.get("tx") is None:
        return
    yield from drag_select(e, origin(), 6, 10)               # "Alpha Beta Rho": drag across "Beta"
    a, b = IE.selection(e)
    check(f"{label}: dragging across part of the name selects that part", e["text"][a:b] == "Beta", e["text"][a:b])
    shot(f"select_{label.split()[0].lower()}_drag")
    typed("Gamma")
    yield
    check(f"{label}: typing replaces only the selection", e["text"] == "Alpha Gamma Rho", e["text"])
    key("LEFT_ARROW", 3, shift=True)                         # Shift+Left three times: "mma"
    yield
    a, b = IE.selection(e)
    check(f"{label}: Shift+Left extends the selection", e["text"][a:b] == "mma", e["text"][a:b])
    key("C", oskey=True)
    key("BACK_SPACE")
    yield
    check(f"{label}: Backspace removes only the selection", e["text"] == "Alpha Ga Rho", e["text"])
    click(letter_x(e, origin(), 0), field_y(e, origin()))    # a click before the first letter: the caret there
    yield from wait(2)
    key("V", oskey=True)
    yield
    check(f"{label}: a click places the caret, Cmd+V pastes there", e["text"] == "mmaAlpha Ga Rho", e["text"])
    x, y = letter_x(e, origin(), 1) + 1, field_y(e, origin())     # in the first word: always in view
    move(x, y)
    win().event_simulate("LEFTMOUSE", "PRESS", x=int(x), y=int(y))
    win().event_simulate("LEFTMOUSE", "RELEASE", x=int(x), y=int(y))
    yield
    win().event_simulate("LEFTMOUSE", "PRESS", x=int(x), y=int(y))
    win().event_simulate("LEFTMOUSE", "RELEASE", x=int(x), y=int(y))
    yield
    a, b = IE.selection(e)
    check(f"{label}: a double-click selects a word", e["text"][a:b] == "mmaAlpha", e["text"][a:b])
    typed("Pi")
    key("RET")
    yield from wait(3)
    check(f"{label}: Enter keeps the edited name", renamed() == "Pi Ga Rho", renamed())


def run():
    switch.set_mode(True)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    ob = bpy.data.objects.new("Alpha Beta Rho", bpy.data.meshes.new("m"))
    bpy.context.scene.collection.objects.link(ob)
    for m in list(bpy.data.materials):
        bpy.data.materials.remove(m)
    bpy.data.materials.new("Alpha Beta Rho").use_fake_user = True
    bpy.ops.ed.undo_push(message="setup")
    redraw()
    yield from wait(4)

    # --- the Object Manager: F2 over its row
    a, r = area("OBJECTS")
    with bpy.context.temp_override(window=win(), area=a, region=r):
        rows = M.visible_rows(bpy.context)
        b, t = M._row_y(r, 0)
        _x0, tx = M._name_x(bpy.context, r, rows[0][1])
    move(r.x + tx + 10, r.y + (b + t) / 2)
    yield
    key("F2")
    yield from wait(3)
    yield from exercise("Object Manager", lambda: M.RENAMING.get("edit"), lambda: (r.x, r.y),
                        lambda: ob.name, "Alpha Beta Rho")

    # --- the Variations list: a new variation, renamed in its row
    from blenda4d import variations_ui as VU
    bpy.context.window_manager.b4d_right_tab = "VARIATIONS"
    uid = V.new(bpy.context.scene, name="Alpha Beta Rho")
    redraw()
    yield from wait(3)
    va, vr = area("ATTRIBUTES")
    i = next(k for k, v in enumerate(V.items(bpy.context.scene)) if v.uid == uid)
    bx = next(bx for bx, act in VU.S.hits if act == ("row", i))
    x, y = vr.x + bx[0] + 30, vr.y + (bx[1] + bx[3]) / 2
    click(x, y)
    yield from wait(2)
    click(x, y)
    yield from wait(3)
    if VU.S.edit is None:                                    # the row's own double-click: both clicks at once
        click(x, y, double=True)
        yield from wait(3)
    yield from exercise("Variations", lambda: VU.S.edit, lambda: (vr.x, vr.y),
                        lambda: V.find(bpy.context.scene, uid).name, "Alpha Beta Rho")

    # --- the Material Manager: double-click a name (a field drawn over the Blender-drawn list)
    if not [x for x in win().screen.areas if roles.role(x) == "MATERIALS"]:
        with bpy.context.temp_override(window=win()):
            bpy.ops.blenda4d.toggle_column(name="MATERIALS")
    bpy.context.window_manager.b4d_mm_px = 128           # tiles wide enough to show the whole name
    yield from wait(12)
    ma, mr = area("MATERIALS")
    with bpy.context.temp_override(window=win(), area=ma, region=mr):
        x0, y0, x1, _y1 = matman.tile_rect(bpy.context, mr, 0)
    unit = 20 * bpy.context.preferences.system.ui_scale
    x, y = mr.x + (x0 + x1) / 2, mr.y + y0 + matman.NAME_UNITS * unit / 2
    click(x, y)
    yield
    click(x, y)
    yield from wait(4)
    shot("select_mm_field")
    mat = bpy.data.materials[0]
    yield from exercise("Material Manager", lambda: IE.LIVE.get("edit"), lambda: IE.LIVE.get("origin", (0, 0)),
                        lambda: mat.name, "Alpha Beta Rho")

    # --- an Asset Browser folder (also a field over a Blender-drawn list), started from its menu; then Esc
    libdir = os.path.join(OUT, "select_lib")
    os.makedirs(libdir, exist_ok=True)
    libs = bpy.context.preferences.filepaths.asset_libraries
    for x_ in list(libs):
        libs.remove(x_)
    libs.new(name=lib.USER_LIBRARY, directory=libdir)
    lib.add_catalog(libdir, "Alpha Beta Rho")
    if not [x_ for x_ in win().screen.areas if roles.role(x_) == "ASSETS"]:
        with bpy.context.temp_override(window=win()):
            bpy.ops.blenda4d.toggle_column(name="ASSETS")
    yield from wait(14)
    assets._st.update(folder="Alpha Beta Rho", home=False)
    aa, ar = area("ASSETS")
    with bpy.context.temp_override(window=win(), area=aa, region=ar):
        bpy.ops.blenda4d.ab_rename_folder("INVOKE_DEFAULT")
    yield from wait(4)
    yield from exercise("Asset folder", lambda: IE.LIVE.get("edit"), lambda: IE.LIVE.get("origin", (0, 0)),
                        lambda: [p for _u, p, _s in lib.read_catalogs(libdir)][0], "Alpha Beta Rho")
    with bpy.context.temp_override(window=win(), area=aa, region=ar):
        bpy.ops.blenda4d.ab_rename_folder("INVOKE_DEFAULT")
    yield from wait(4)
    typed("Wrong")
    key("ESC")
    yield from wait(3)
    cats = [p for _u, p, _s in lib.read_catalogs(libdir)]
    check("Asset folder: Esc puts the old name back", cats == ["Pi Ga Rho"], cats)
    shot("select_done")


_gen = []


def tick():
    if not _gen:
        _gen.append(run())
    try:
        next(_gen[0])
    except StopIteration:
        print("RENAME SELECT UI", "ALL OK" if not FAIL else "FAILED: %d %s" % (len(FAIL), FAIL), flush=True)
        bpy.ops.wm.quit_blender()
        return None
    except Exception:
        traceback.print_exc()
        print("RENAME SELECT UI FAILED: exception", flush=True)
        bpy.ops.wm.quit_blender()
        return None
    return 0.15


bpy.app.timers.register(tick, first_interval=4)
