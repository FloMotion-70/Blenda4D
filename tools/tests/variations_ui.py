# UI run of the Variations manager (the Variations tab beside Attributes), every part clicked with simulated mouse
# and keys at the places the manager drew them: toolbar (New, Record Changes, Link Selection), the menu bar, the
# switches, select / double-click rename, double-click below the list for a new one, right-click menu (New Child,
# Move, Delete), camera and render-setting icons with their menus, the change tree (folders, items, groups, select
# with Link Selection, Delete), the divider between the trees and the column lines, the scroll wheel, and undo.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> \
#     Blender --factory-startup --enable-event-simulate --window-geometry 100 60 1700 1000 --python tools/tests/variations_ui.py
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import blenda4d  # noqa: E402

blenda4d.register()
from blenda4d import managers as M, render_settings, roles, switch, variations as V  # noqa: E402

OUT = os.environ.get("B4D_OUT", "/tmp")
MAC = sys.platform == "darwin"
CMD = {"oskey": True} if MAC else {"ctrl": True}
steps, FAIL = [], []


def win():
    return bpy.context.window_manager.windows[0]


def am():
    a = next(a for a in win().screen.areas if a.type == "PROPERTIES" and roles.role(a) == "ATTRIBUTES")
    return a, next(r for r in a.regions if r.type == "WINDOW")


def UI():
    from blenda4d import variations_ui
    return variations_ui


def check(cond, what):
    print("VARUI", "ok  " if cond else "FAIL", what, flush=True)
    if not cond:
        FAIL.append(what)


def shot(name):
    def go():
        with bpy.context.temp_override(window=win()):
            bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
            bpy.ops.screen.screenshot(filepath=os.path.join(OUT, name + ".png"))
        print("VARUI SHOT", name, flush=True)
    return go


def box(kind, arg=None, pick=None):
    if callable(arg):
        arg = arg()
    hits = [(b, a) for b, a in UI().S.hits if a[0] == kind and (arg is None or a[1] == arg)]
    if pick is not None:
        hits = [h for h in hits if pick(h)]
    if not hits:
        raise RuntimeError(f"nothing drawn for {kind} {arg}")
    return hits[0][0]


def to_win(b, fx=0.5, fy=0.5):
    _a, r = am()
    return int(r.x + b[0] + (b[2] - b[0]) * fx), int(r.y + b[1] + (b[3] - b[1]) * fy)


_mouse = [0, 0]


def click(kind, arg=None, double=False, right=False, pick=None, fx=0.5, **mods):
    def go():
        x, y = to_win(box(kind, arg, pick), fx)
        _mouse[:] = [x, y]
        w = win()
        w.event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)
        btn = "RIGHTMOUSE" if right else "LEFTMOUSE"
        w.event_simulate(btn, "PRESS", x=x, y=y, **mods)
        w.event_simulate(btn, "RELEASE", x=x, y=y, **mods)
        if double:                                  # a second press at once: Blender makes it a double-click
            w.event_simulate(btn, "PRESS", x=x, y=y, **mods)
            w.event_simulate(btn, "RELEASE", x=x, y=y, **mods)
    return go


def keys(*names, **mods):
    def go():
        w = win()
        for n in names:
            w.event_simulate(n, "PRESS", x=_mouse[0], y=_mouse[1], **mods)
            w.event_simulate(n, "RELEASE", x=_mouse[0], y=_mouse[1], **mods)
    return go


def typed(text):
    def go():
        w = win()
        for ch in text:
            w.event_simulate("A", "PRESS", unicode=ch, x=_mouse[0], y=_mouse[1])
            w.event_simulate("A", "RELEASE", x=_mouse[0], y=_mouse[1])
    return go


def hover_am():
    def go():
        _a, r = am()
        _mouse[:] = [r.x + r.width // 2, r.y + 40]
        win().event_simulate("MOUSEMOVE", "NOTHING", x=_mouse[0], y=_mouse[1])
    return go


def drag(kind, arg, dx):
    def go():
        x, y = to_win(box(kind, arg))
        w = win()
        w.event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)
        w.event_simulate("LEFTMOUSE", "PRESS", x=x, y=y)
        for k in range(1, 9):
            w.event_simulate("MOUSEMOVE", "NOTHING", x=x + dx * k // 8, y=y)
        w.event_simulate("LEFTMOUSE", "RELEASE", x=x + dx, y=y)
        _mouse[:] = [x + dx, y]
    return go


def wait(n=1):
    return [lambda: None] * n


def sc():
    return bpy.context.scene


def names():
    return [v.name for v in sc().b4d_variations]


def setup():
    switch.set_mode(True)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    s = sc()
    red = bpy.data.materials.new("Red")
    cube = bpy.data.objects.new("Cube", bpy.data.meshes.new("Cube"))
    cube.data.materials.append(red)
    s.collection.objects.link(cube)
    lamp = bpy.data.objects.new("Lamp", bpy.data.lights.new("Lamp", "POINT"))
    lamp.data.energy = 100.0
    s.collection.objects.link(lamp)
    for n in ("Cam A", "Cam B"):
        c = bpy.data.objects.new(n, bpy.data.cameras.new(n))
        s.collection.objects.link(c)
    s.camera = bpy.data.objects["Cam A"]
    render_settings.ensure(s)
    r = s.b4d_rsets.add()
    r.name = "Preview"
    r.values = s.b4d_rsets[0].values
    bpy.context.view_layer.objects.active = cube
    bpy.context.window_manager.b4d_right_tab = "VARIATIONS"
    bpy.ops.ed.undo_push(message="test scene")


def edit_in_variation():
    cube, lamp = bpy.data.objects["Cube"], bpy.data.objects["Lamp"]
    cube.location = (2.0, 0.0, 0.0)
    lamp.data.energy = 600.0
    bpy.ops.ed.undo_push(message="edits")


def check_new():
    check(names() == ["Default", "Variation"] and sc().b4d_var_active == sc().b4d_variations[1].uid,
          "toolbar New makes a variation and switches to it")


def check_recorded():
    ch = {V.split_key(k)[1] for k in V.changes(sc().b4d_variations[1])}
    check({"location", "energy"} <= ch, f"edits in the variation are recorded ({sorted(ch)})")


steps += [setup, *wait(3), shot("var_empty"),
          click("tool", "new"), *wait(2), check_new,
          *wait(1), edit_in_variation, *wait(2), check_recorded, shot("var_recorded"),
          click("tool", "record"), *wait(1), lambda: check(not sc().b4d_var_record, "toolbar Record Changes turns off"),
          click("tool", "record"), *wait(1), lambda: check(sc().b4d_var_record, "toolbar Record Changes turns back on"),
          click("tool", "link"), *wait(1), lambda: check(bpy.context.window_manager.b4d_var_link, "toolbar Link Selection turns on"),
          click("switch", V.DEFAULT), *wait(2),
          lambda: check(sc().b4d_var_active == V.DEFAULT and tuple(bpy.data.objects["Cube"].location) == (0, 0, 0)
                        and bpy.data.lights["Lamp"].energy == 100.0, "Default's switch puts everything back"),
          shot("var_default"),
          keys("Z", **CMD), *wait(2),
          lambda: check(sc().b4d_var_active != V.DEFAULT and bpy.data.lights["Lamp"].energy == 600.0,
                        "undo takes the switch back"),
          click("switch", V.DEFAULT), *wait(1),
          click("switch", None, pick=lambda h: h[1][1] != V.DEFAULT), *wait(2),
          lambda: check(bpy.data.lights["Lamp"].energy == 600.0, "the variation's switch shows its changes again"),
          click("row", 1, double=True), *wait(2), shot("var_rename_in_place"),
          lambda: check(UI().S.edit is not None, "double-click opens the name for typing in its row"),
          typed("Red Lok"), keys("BACK_SPACE"), typed("ok"), *wait(1), shot("var_rename_typed"), keys("RET"), *wait(1),
          *wait(2), lambda: check(names()[1] == "Red Look", f"double-click renames ({names()})"),
          click("row", 1, double=True), *wait(1), typed("Wrong"), keys("ESC"), *wait(1),
          lambda: check(names()[1] == "Red Look" and UI().S.edit is None, "Esc while renaming keeps the old name"),
          click("row", 1), *wait(1), click("row", 1, right=True), *wait(2), shot("var_context_menu"),
          keys("C"), *wait(2),
          lambda: check(len(names()) == 3 and sc().b4d_variations[2].parent == sc().b4d_variations[1].uid,
                        f"right-click > New Child Variation hangs it under the row ({names()})"),
          click("camera", None, pick=lambda h: h[1][1] == sc().b4d_variations[2].uid), *wait(2), shot("var_camera_menu"),
          keys("DOWN_ARROW", "DOWN_ARROW", "RET"), *wait(2),
          lambda: check(sc().b4d_variations[2].camera is not None and sc().camera.name == sc().b4d_variations[2].camera.name,
                        f"camera icon menu sets the variation's camera ({sc().camera.name})"),
          click("render", None, pick=lambda h: h[1][1] == sc().b4d_variations[2].uid), *wait(2),
          keys("DOWN_ARROW", "DOWN_ARROW", "RET"), *wait(2),
          lambda: check(sc().b4d_variations[2].render == "Preview" and sc().b4d_rs_loaded == 1,
                        f"render icon menu sets the variation's render setting ({sc().b4d_variations[2].render})"),
          click("row", 1), *wait(1),
          click("fold", lambda: "e:" + V.ref_of(bpy.data.objects["Cube"])), *wait(1),
          click("fold", lambda: "g:%s:Coordinates" % V.ref_of(bpy.data.objects["Cube"])), *wait(1), shot("var_changes_open"),
          lambda: check(all(a[0] != "change" or b[2] - b[0] > 80 for b, a in UI().S.hits), "change rows keep room for the name"),
          lambda: check(any(a[0] == "change" for _b, a in UI().S.hits), "opening folder, item and group shows the change rows"),
          lambda: bpy.context.view_layer.objects.active.select_set(False) or setattr(bpy.context.view_layer.objects, "active", bpy.data.objects["Lamp"]),
          click("change", lambda: V.make_key(bpy.data.objects["Cube"], "location")), *wait(1),
          lambda: check(bpy.context.view_layer.objects.active.name == "Cube", "clicking a change with Link Selection selects its object"),
          hover_am(), keys("DEL"), *wait(2),
          lambda: check("location" not in {V.split_key(k)[1] for k in V.changes(sc().b4d_variations[1])},
                        "Delete removes the selected change"),
          drag("split", None, -40), *wait(1), lambda: check(UI().S.split_f is not None, "the line between the trees drags"),
          drag("col", 0, -30), *wait(1), lambda: check(UI().S.cols is not None, "a column line drags"),
          click("menu", "BLENDA4D_MT_var_file"), *wait(2), shot("var_file_menu"), keys("ESC"), *wait(1),
          click("menu", "BLENDA4D_MT_var_changes"), *wait(2), shot("var_changes_menu"), keys("M"), *wait(2),
          lambda: check("MATERIALS" not in sc().b4d_var_what, f"Changes > Materials turns recording of materials off ({set(sc().b4d_var_what)})"),
          click("menu", "BLENDA4D_MT_var_view"), *wait(2), keys("ESC"), *wait(1),
          click("empty", None, double=True, fx=0.5), *wait(2),
          lambda: check(len(names()) == 4, f"double-click below the list makes a variation ({names()})"),
          hover_am(), keys("DEL"), *wait(2), lambda: check(len(names()) == 3, "Delete removes the selected variation"),
          click("row", 2), *wait(1), click("row", 2, right=True), *wait(2), keys("O"),
          *wait(2), lambda: check(sc().b4d_variations[2].parent == V.DEFAULT, f"right-click > Move Out ({[(v.name, v.parent) for v in sc().b4d_variations]})"),
          shot("var_final")]

def hover(kind, arg=None):
    def go():
        x, y = to_win(box(kind, arg))
        _mouse[:] = [x, y]
        win().event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)
    return go


def every_part_has_a_tip():
    missing = sorted({a[0] for _b, a in UI().S.hits if not any(UI().tip_for(a, sc()))})
    kinds = sorted({a[0] for _b, a in UI().S.hits})
    check(not missing, f"every drawn part has a hover tip ({kinds}; missing {missing})")


def tip_shown(what):
    return lambda: check(bool(UI()._tip.get("shown")) and bool(UI()._tip.get("text")), f"hovering {what} shows its tip")


steps += [click("row", 1), *wait(1), lambda: UI().S.open.update({"f:Objects"}), *wait(1), every_part_has_a_tip,
          hover("tool", "record"), *wait(2), tip_shown("Record Changes"), shot("var_tip_record"),
          hover("camera", None), *wait(2), tip_shown("a camera icon"), shot("var_tip_camera"),
          hover("switch", 0), *wait(2), tip_shown("Default's switch")]

# scroll: enough variations that the tree overflows, then the wheel
def many():
    for _i in range(30):
        V.new(sc())
    UI().S.scroll = 0


def wheel():
    _a, r = am()
    x, y = r.x + 30, r.y + 80
    win().event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)
    win().event_simulate("WHEELDOWNMOUSE", "PRESS", x=x, y=y)


steps += [many, *wait(2), wheel, *wait(1), lambda: check(UI().S.scroll > 0, f"the wheel scrolls the variation tree ({UI().S.scroll})")]


def mode_off_on():
    n = len(sc().b4d_variations)
    switch.set_mode(False)
    switch.set_mode(True)
    check(len(sc().b4d_variations) == n, f"Blenda mode off and on keeps the variations ({len(sc().b4d_variations)} of {n})")


steps += [mode_off_on, *wait(2), shot("var_after_mode_switch")]


def finish():
    print("VARIATIONS UI", "FAILED: %d %s" % (len(FAIL), FAIL) if FAIL else "ALL OK", flush=True)


def tick():
    if not steps:
        finish()
        bpy.ops.wm.quit_blender()
        return None
    try:
        steps.pop(0)()
    except Exception:
        traceback.print_exc()
        FAIL.append("exception")
        steps.clear()
    return 0.5


bpy.app.timers.register(tick, first_interval=4)
