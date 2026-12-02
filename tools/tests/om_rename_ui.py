# UI run of renaming in the Object Manager: the name turns into a text field right in its row (never a pop-up).
# Double-click or F2 starts it; Enter or a click elsewhere keeps the typed name, Esc keeps the old one; undo takes it back.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> \
#     Blender --factory-startup --enable-event-simulate --window-geometry 100 60 1700 1000 --python tools/tests/om_rename_ui.py
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import blenda4d  # noqa: E402

blenda4d.register()
from blenda4d import managers as M, roles, switch  # noqa: E402

OUT = os.environ.get("B4D_OUT", "/tmp")
NAMES = ("Alpha", "Beta", "Cube", "Dish")
steps, fails = [], []
_mouse = [0, 0]


def win():
    return bpy.context.window_manager.windows[0]


def wm():
    return bpy.context.window_manager


def om_area():
    return next(a for a in win().screen.areas if a.type == "PROPERTIES" and roles.role(a) == "OBJECTS")


def name_xy(name):
    """Window coordinates just inside an object's name in the Object Manager."""
    a = om_area(); r = next(x for x in a.regions if x.type == "WINDOW")
    with bpy.context.temp_override(window=win(), area=a, region=r):
        rows = M.visible_rows(bpy.context)
        i = [o.name for o, _d in rows].index(name)
        b, t = M._row_y(r, i)
        _x0, tx = M._name_x(bpy.context, r, rows[i][1])
    return int(r.x + tx + 8), int(r.y + (b + t) / 2)


def below_rows_xy():
    a = om_area(); r = next(x for x in a.regions if x.type == "WINDOW")
    with bpy.context.temp_override(window=win(), area=a, region=r):
        rows = M.visible_rows(bpy.context)
        b, _t = M._row_y(r, len(rows) - 1)
    return int(r.x + 60), int(r.y + b - 40)


def move(x, y):
    _mouse[:] = [x, y]
    win().event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)


def click_at(xy_fn, double=False):
    def go():
        x, y = xy_fn()
        move(x, y)
        for _ in range(2 if double else 1):
            win().event_simulate("LEFTMOUSE", "PRESS", x=x, y=y)
            win().event_simulate("LEFTMOUSE", "RELEASE", x=x, y=y)
    return go


def keys(*names, **mods):
    def go():
        for n in names:
            win().event_simulate(n, "PRESS", x=_mouse[0], y=_mouse[1], **mods)
            win().event_simulate(n, "RELEASE", x=_mouse[0], y=_mouse[1], **mods)
    return go


def typed(text):
    def go():
        for ch in text:
            win().event_simulate("A", "PRESS", unicode=ch, x=_mouse[0], y=_mouse[1])
            win().event_simulate("A", "RELEASE", x=_mouse[0], y=_mouse[1])
    return go


def check(label, fn):
    def go():
        ok, info = fn()
        if not ok:
            fails.append(label)
        print("OMRENAME", "ok  " if ok else "FAIL", label, info, flush=True)
    return go


def shot(name):
    def go():
        with bpy.context.temp_override(window=win()):
            bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
            bpy.ops.screen.screenshot(filepath=os.path.join(OUT, name + ".png"))
    return go


def names():
    return sorted(o.name for o in bpy.data.objects)


def setup():
    switch.set_mode(True)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    for n in reversed(NAMES):
        o = bpy.data.objects.new(n, bpy.data.meshes.new(n)); bpy.context.scene.collection.objects.link(o)
    bpy.ops.ed.undo_push(message="setup")
    for a in win().screen.areas:
        a.tag_redraw()


steps += [
    setup,
    click_at(lambda: name_xy("Beta"), double=True),
    check("double-click turns the name into a text field in its row", lambda: (M.RENAMING.get("name", "") == "Beta", M.RENAMING.get("name", ""))),
    shot("om_rename_field"),
    typed("Gamma"),
    shot("om_rename_typed"),
    keys("RET"),
    check("Enter keeps the typed name", lambda: ("Gamma" in names() and "Beta" not in names(), names())),
    check("the row shows its name again", lambda: (M.RENAMING.get("name", "") == "", M.RENAMING.get("name", ""))),
    check("no text was typed into the scene as keys (all objects still there)", lambda: (len(names()) == 4, names())),
    keys("Z", oskey=True),
    check("undo takes the rename back", lambda: ("Beta" in names() and "Gamma" not in names(), names())),
    click_at(lambda: name_xy("Cube")),
    check("a single click still selects", lambda: (bpy.context.view_layer.objects.active.name == "Cube" and M.RENAMING.get("name", "") == "", bpy.context.view_layer.objects.active.name)),
    keys("F2"),
    check("F2 renames the object under the pointer in place", lambda: (M.RENAMING.get("name", "") == "Cube", M.RENAMING.get("name", ""))),
    typed("Zed"),
    keys("ESC"),
    check("Esc keeps the old name", lambda: ("Cube" in names() and "Zed" not in names(), names())),
    check("Esc ends the edit", lambda: (M.RENAMING.get("name", "") == "", M.RENAMING.get("name", ""))),
    click_at(lambda: name_xy("Dish"), double=True),
    typed("Plate"),
    click_at(below_rows_xy),
    check("a click elsewhere keeps the typed name", lambda: ("Plate" in names() and "Dish" not in names(), names())),
    check("and ends the edit", lambda: (M.RENAMING.get("name", "") == "", M.RENAMING.get("name", ""))),
    shot("om_rename_done"),
]


def tick():
    if not steps:
        print("OM RENAME UI", "ALL OK" if not fails else "FAILED: %d %s" % (len(fails), fails), flush=True)
        bpy.ops.wm.quit_blender(); return None
    try:
        steps.pop(0)()
    except Exception:
        traceback.print_exc(); fails.append("exception"); steps[:] = []
    return 0.8


bpy.app.timers.register(tick, first_interval=4)
