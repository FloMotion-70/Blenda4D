# UI run of adding whole items and keys to a variation through the real interface: right-click an object in the
# Object Manager > Add to Variation / Remove from Variation, drag an object from the Object Manager onto a variation,
# key a light's field with I while a variation is shown (its own keys; Default has none), right-click a keyed field >
# Remove from Variation, and the Material Manager's right-click when it is open.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> \
#     Blender --factory-startup --enable-event-simulate --window-geometry 100 60 1700 1000 --python tools/tests/variations_items_ui.py
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import blenda4d  # noqa: E402

blenda4d.register()
from blenda4d import managers as M, roles, switch, variations as V  # noqa: E402

OUT = os.environ.get("B4D_OUT", "/tmp")
steps, FAIL, MAP = [], [], {}
_mouse = [0, 0]


def win():
    return bpy.context.window_manager.windows[0]


def sc():
    return bpy.context.scene


def area(role):
    a = next(a for a in win().screen.areas if a.type == "PROPERTIES" and roles.role(a) == role)
    return a, next(r for r in a.regions if r.type == "WINDOW")


def UI():
    from blenda4d import variations_ui
    return variations_ui


def check(what, cond, info=""):
    print("VARITEMS", "ok  " if cond else "FAIL", what, info, flush=True)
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
    _mouse[:] = [x, y]
    win().event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)


def press(btn, x, y, **mods):
    move(x, y)
    win().event_simulate(btn, "PRESS", x=x, y=y, **mods)
    win().event_simulate(btn, "RELEASE", x=x, y=y, **mods)


def key(t, n=1, **mods):
    for _ in range(n):
        win().event_simulate(t, "PRESS", x=_mouse[0], y=_mouse[1], **mods)
        win().event_simulate(t, "RELEASE", x=_mouse[0], y=_mouse[1], **mods)


def om_row(name):
    a, r = area("OBJECTS")
    with bpy.context.temp_override(window=win(), area=a, region=r):
        rows = M.visible_rows(bpy.context)
        i = [o.name for o, _d in rows].index(name)
        b, t = M._row_y(r, i)
        _x0, tx = M._name_x(bpy.context, r, rows[i][1])
    return int(r.x + tx + 10), int(r.y + (b + t) / 2)


def var_row(i):
    _a, r = area("ATTRIBUTES")
    b = next(bx for bx, act in UI().S.hits if act == ("row", i))
    return int(r.x + (b[0] + b[2]) / 2), int(r.y + (b[1] + b[3]) / 2)


def tool_new():
    _a, r = area("ATTRIBUTES")
    b = next(bx for bx, act in UI().S.hits if act[0] == "tool" and act[1] == "new")
    return int(r.x + (b[0] + b[2]) / 2), int(r.y + (b[1] + b[3]) / 2)


def own(idb):
    v = V.find(sc(), sc().b4d_var_active)
    return {V.split_key(k)[1] for k in V.changes(v) if V.split_key(k)[0] == V.ref_of(idb)} if v else set()


def scan_am():
    """Where the Attribute Manager's fields are: hover each point and copy its data path (Blender's Ctrl+Shift+C)."""
    MAP.clear()
    _a, r = area("ATTRIBUTES")
    wm = bpy.context.window_manager
    for fx in (0.75,):
        for y in range(r.y + r.height - 60, r.y + 10, -7):
            x = r.x + int(r.width * fx)
            wm.clipboard = ""
            move(x, y)
            win().event_simulate("C", "PRESS", x=x, y=y, ctrl=True, shift=True)
            win().event_simulate("C", "RELEASE", x=x, y=y, ctrl=True, shift=True)
            yield
            if wm.clipboard:
                MAP.setdefault(wm.clipboard, []).append((x, y))
    print("VARITEMS FIELDS", sorted(MAP)[:30], flush=True)


def field(path):
    pts = MAP.get(path)
    if not pts:
        raise KeyError(path)
    return pts[len(pts) // 2]


def wait(n):
    for _ in range(n):
        yield


def run():
    switch.set_mode(True)
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    cube = bpy.data.objects.new("Cube", bpy.data.meshes.new("Cube"))
    sc().collection.objects.link(cube)
    for f, x in ((1, 0.0), (10, 10.0)):
        cube.location.x = x
        cube.keyframe_insert("location", index=0, frame=f)
    lamp = bpy.data.objects.new("Lamp", bpy.data.lights.new("Lamp", "POINT"))
    lamp.data.energy = 100.0
    sc().collection.objects.link(lamp)
    sc().frame_set(10)
    bpy.context.window_manager.b4d_right_tab = "VARIATIONS"
    bpy.ops.ed.undo_push(message="setup")
    redraw()
    yield from wait(3)

    press("LEFTMOUSE", *tool_new())                     # New makes a variation and shows it
    yield from wait(2)
    check("toolbar New shows a new variation", sc().b4d_var_active != V.DEFAULT)

    # right-click the lamp in the Object Manager > Add to Variation (the third entry from the bottom)
    press("RIGHTMOUSE", *om_row("Lamp"))
    yield from wait(2)
    key("END")                                      # the last entry, then up: the menu's order, whatever was used last
    key("UP_ARROW", 2)
    key("RET")
    yield from wait(3)
    check("Object Manager right-click > Add to Variation keeps the whole lamp", {"location", "energy"} <= (own(lamp) | own(lamp.data)),
          sorted(own(lamp) | own(lamp.data))[:6])
    entries = [(name, [g for g, _r in groups]) for _f, its in UI().rows_for(sc(), sc().b4d_var_active)
               for _ref, name, _k, groups in its]
    check("the lamp is one entry in the Changes list, its light settings a group under it",
          [e for e in entries if e[0] == "Lamp"] and len([e for e in entries if e[0] == "Lamp"]) == 1
          and "Light" in next(g for n, g in entries if n == "Lamp"), entries)
    bpy.context.window_manager.b4d_right_tab = "VARIATIONS"
    UI().S.open |= {"e:" + V.ref_of(lamp)}             # open the lamp's entry for the picture
    redraw()
    yield from wait(2)
    shot("var_items_lamp_added")

    # drag the cube from the Object Manager onto the variation's row: its settings and its own copy of the keys
    x, y = om_row("Cube")
    tx, ty = var_row(sc().b4d_var_index)
    move(x, y)
    win().event_simulate("LEFTMOUSE", "PRESS", x=x, y=y)
    for k in range(1, 13):
        move(x + (tx - x) * k // 12, y + (ty - y) * k // 12)
        yield
    win().event_simulate("LEFTMOUSE", "RELEASE", x=tx, y=ty)
    yield from wait(3)
    act = V.action_of(cube)
    check("dragging the cube onto the variation adds it, with its own copy of its keys",
          V.ANIM in own(cube) and act is not None and act.get("b4d_var_copy"), sorted(own(cube))[:6])

    # right-click the lamp again > Remove from Variation (the menu opens on the entry used last; two down)
    press("RIGHTMOUSE", *om_row("Lamp"))
    yield from wait(2)
    key("END")
    key("RET")
    yield from wait(3)
    check("Object Manager right-click > Remove from Variation takes the lamp out", not (own(lamp) | own(lamp.data)),
          sorted(own(lamp) | own(lamp.data))[:6])

    # key the light's Intensity with I over its field while the variation is shown
    for o in bpy.context.view_layer.objects:
        o.select_set(o == lamp)
    bpy.context.view_layer.objects.active = lamp
    bpy.context.window_manager.b4d_right_tab = "ATTRIBUTES"
    bpy.context.window_manager.b4d_am_tab = "OBJECT"             # a light's General page: Intensity
    redraw()
    yield from wait(3)
    yield from scan_am()
    ep = next((p for p in MAP if p.endswith("energy")), None)
    check("the light's Intensity field is found in Attributes", ep is not None, ep)
    if ep is None:
        return
    lamp.data.energy = 600.0
    yield from wait(2)
    move(*field(ep))
    key("I")
    yield from wait(3)
    check("I over the field keys it, and the keys belong to the variation", V.action_of(lamp.data) is not None
          and V.ANIM in own(lamp.data), sorted(own(lamp.data)))
    var = sc().b4d_var_active
    V.activate(sc(), V.DEFAULT)
    check("Default has no light keys and keeps its Intensity", V.action_of(lamp.data) is None
          and abs(lamp.data.energy - 100.0) < 1e-4, lamp.data.energy)
    V.activate(sc(), var)
    redraw()
    yield from wait(3)
    shot("var_items_keyed")

    # right-click the keyed field > Remove from Variation (the last entry)
    press("RIGHTMOUSE", *field(ep))
    yield from wait(2)
    key("END")
    key("RET")
    yield from wait(3)
    check("right-click a keyed field > Remove from Variation drops the variation's keys",
          V.ANIM not in own(lamp.data) and V.action_of(lamp.data) is None, sorted(own(lamp.data)))

    # the Material Manager: open it (Window > Material Manager), right-click a material > Add / Remove
    red = bpy.data.materials.new("Red")
    red.use_nodes = True
    cube.data.materials.append(red)
    if not [a for a in win().screen.areas if roles.role(a) == "MATERIALS"]:
        with bpy.context.temp_override(window=win()):
            bpy.ops.blenda4d.toggle_column(name="MATERIALS")
    yield from wait(12)
    mm = [a for a in win().screen.areas if a.type == "PROPERTIES" and roles.role(a) == "MATERIALS"]
    check("the Material Manager opens", bool(mm))
    if not mm:
        return
    from blenda4d import matman
    a = mm[0]
    r = next(x for x in a.regions if x.type == "WINDOW")
    with bpy.context.temp_override(window=win(), area=a, region=r):
        i = [m.name for m in matman.materials(bpy.context)].index("Red")
        x0, y0, x1, y1 = matman.tile_rect(bpy.context, r, i)
    mx, my = int(r.x + (x0 + x1) / 2), int(r.y + y0 + (y1 - y0) * 0.6)
    press("RIGHTMOUSE", mx, my)
    yield from wait(2)
    key("END")
    key("UP_ARROW")
    key("RET")
    yield from wait(3)
    check("Material Manager right-click > Add to Variation keeps the material's settings", len(own(red)) > 0,
          sorted(own(red))[:6])
    shot("var_items_material")
    press("RIGHTMOUSE", mx, my)
    yield from wait(2)
    key("END")
    key("RET")
    yield from wait(3)
    check("Material Manager right-click > Remove from Variation takes it out", not own(red), sorted(own(red))[:6])
    yield from wait(1)
    shot("var_items_done")


_gen = []


def tick():
    if not _gen:
        _gen.append(run())
    try:
        next(_gen[0])
    except StopIteration:
        print("VARIATIONS ITEMS UI", "ALL OK" if not FAIL else "FAILED: %d %s" % (len(FAIL), FAIL), flush=True)
        bpy.ops.wm.quit_blender()
        return None
    except Exception:
        traceback.print_exc()
        print("VARIATIONS ITEMS UI FAILED: exception", flush=True)
        bpy.ops.wm.quit_blender()
        return None
    return 0.2


bpy.app.timers.register(tick, first_interval=4)
