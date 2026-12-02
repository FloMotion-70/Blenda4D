# UI run of renaming in place everywhere a name can be renamed outside the Object Manager (om_rename_ui.py has that):
# the Material Manager (double-click a name, F2, right-click > Rename), a saved layout's tab (double-click it, the ...
# menu > Rename Layout), an Asset Browser folder (double-click it, the folder menu > Rename Folder) and a render setting
# (the Render Setting menu > Rename, and a double-click on its name in the list). Each must turn the name into a field
# right where it is, never a pop-up: Enter or a click elsewhere keeps the typed name, Esc keeps the old one.
# Buttons are found the way a person would point at them: hover each spot and let the button name itself (Blender's
# Copy Python Command / Copy Data Path).
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> \
#     Blender --factory-startup --enable-event-simulate --window-geometry 100 60 1700 1000 --python tools/tests/rename_inplace_ui.py
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import blenda4d  # noqa: E402

blenda4d.register()
from blenda4d import assets, assets_library as lib, inline_edit as IE, layouts, matman, render_settings as RS, roles, switch  # noqa: E402,E501

OUT = os.environ.get("B4D_OUT", "/tmp")
FAIL, MAP = [], {}
_mouse = [0, 0]


def win():
    return bpy.context.window_manager.windows[0]


def check(what, cond, info=""):
    print("RENAME", "ok  " if cond else "FAIL", what, info, flush=True)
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


def click(x, y, double=False, btn="LEFTMOUSE"):
    move(x, y)
    for _ in range(2 if double else 1):
        win().event_simulate(btn, "PRESS", x=x, y=y)
        win().event_simulate(btn, "RELEASE", x=x, y=y)


def key(t, n=1, **mods):
    for _ in range(n):
        win().event_simulate(t, "PRESS", x=_mouse[0], y=_mouse[1], **mods)
        win().event_simulate(t, "RELEASE", x=_mouse[0], y=_mouse[1], **mods)
    for k in ("LEFT_SHIFT", "LEFT_CTRL", "LEFT_ALT", "OSKEY"):
        if mods:
            win().event_simulate(k, "RELEASE", x=_mouse[0], y=_mouse[1])


def dclick(x, y):
    """A double-click on a button the way a hand makes one: Blender redraws between the two clicks."""
    click(x, y)
    yield
    click(x, y)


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


def probe(points, keep_menu=False):
    """Hover each point and let the button there name itself (its command or its data path) into MAP. In an open
    menu only F10 is used: Ctrl+Shift+C there would not be Blender's copy."""
    wm = bpy.context.window_manager
    MAP.clear()
    for x, y in points:
        wm.clipboard = ""
        move(x, y)
        win().event_simulate("F10", "PRESS", x=x, y=y)
        win().event_simulate("F10", "RELEASE", x=x, y=y)
        if not keep_menu:
            win().event_simulate("C", "PRESS", x=x, y=y, ctrl=True, shift=True)
            win().event_simulate("C", "RELEASE", x=x, y=y, ctrl=True, shift=True)
            for k in ("LEFT_SHIFT", "LEFT_CTRL"):
                win().event_simulate(k, "RELEASE", x=x, y=y)
        yield
        if wm.clipboard:
            MAP.setdefault(wm.clipboard, []).append((x, y))


def at(text, top=False):
    text = text.replace("'", '"')
    pts = next((p for k, p in MAP.items() if text in k.replace("'", '"')), None)
    if not pts:
        raise KeyError(f"{text} not on screen; found {sorted(MAP)[:20]}")
    return max(pts, key=lambda p: p[1]) if top else pts[len(pts) // 2]


def away():
    """A spot in the 3D viewport: a click there is a click elsewhere."""
    a = next(a for a in win().screen.areas if a.type == "VIEW_3D")
    return a.x + a.width // 2, a.y + a.height // 2


def setup_keys():
    kc = bpy.context.window_manager.keyconfigs.addon
    km = kc.keymaps.new(name="User Interface", space_type="EMPTY", region_type="WINDOW")
    km.keymap_items.new("ui.copy_python_command_button", "F10", "PRESS")


# --- the Material Manager ---------------------------------------------------------------------------------------------
def materials():
    for m in list(bpy.data.materials):
        bpy.data.materials.remove(m)
    bpy.data.materials.new("Red").use_fake_user = True
    bpy.ops.ed.undo_push(message="setup")
    if not [a for a in win().screen.areas if roles.role(a) == "MATERIALS"]:
        with bpy.context.temp_override(window=win()):
            bpy.ops.blenda4d.toggle_column(name="MATERIALS")
    yield from wait(12)
    a, r = area("MATERIALS")

    def name_xy(name):
        with bpy.context.temp_override(window=win(), area=a, region=r):
            i = [m.name for m in matman.materials(bpy.context)].index(name)
            x0, y0, x1, _y1 = matman.tile_rect(bpy.context, r, i)
        unit = 20 * bpy.context.preferences.system.ui_scale
        return int(r.x + (x0 + x1) / 2), int(r.y + y0 + matman.NAME_UNITS * unit / 2)

    yield from dclick(*name_xy("Red"))
    yield from wait(3)
    check("Material Manager: double-click a name turns it into a field in place", IE.editing(("material", "Red")),
          IE.LIVE.get("key"))
    shot("rename_mm_field")
    typed("Blue")
    yield from wait(2)
    shot("rename_mm_typed")
    key("RET")
    yield from wait(3)
    names = sorted(m.name for m in bpy.data.materials)
    check("Material Manager: Enter keeps the typed name", names == ["Blue"] and not IE.LIVE, names)
    check("Material Manager: the material stays the one shown", bpy.context.window_manager.b4d_material == "Blue",
          bpy.context.window_manager.b4d_material)
    with bpy.context.temp_override(window=win()):
        bpy.ops.ed.undo()
    yield from wait(3)
    names = sorted(m.name for m in bpy.data.materials)
    check("Material Manager: undo takes the rename back", names == ["Red"], names)
    with bpy.context.temp_override(window=win()):
        bpy.ops.ed.redo()
    yield from wait(3)

    move(*name_xy("Blue"))                          # F2 over the Material Manager, then Esc
    yield from wait(2)
    key("F2")
    yield from wait(2)
    check("Material Manager: F2 starts renaming the selected material", IE.editing(("material", "Blue")), IE.LIVE.get("key"))
    typed("Nope")
    key("ESC")
    yield from wait(2)
    names = sorted(m.name for m in bpy.data.materials)
    check("Material Manager: Esc keeps the old name", names == ["Blue"] and not IE.LIVE, names)

    x, y = name_xy("Blue")                          # right-click the preview > Rename: R, its underlined letter
    unit = 20 * bpy.context.preferences.system.ui_scale
    click(x, int(y + unit), btn="RIGHTMOUSE")
    yield from wait(2)
    shot("rename_mm_menu")
    key("R")
    yield from wait(3)
    check("Material Manager: right-click > Rename turns the name into a field", IE.editing(("material", "Blue")),
          IE.LIVE.get("key"))
    typed("Green")
    yield from wait(1)
    click(*away())                                  # a click elsewhere keeps it
    yield from wait(3)
    names = sorted(m.name for m in bpy.data.materials)
    check("Material Manager: a click elsewhere keeps the typed name", names == ["Green"] and not IE.LIVE, names)


# --- a saved layout's tab ---------------------------------------------------------------------------------------------
def layout_tab():
    data = dict(layouts.load())
    data["Mine"] = layouts.snapshot(win())
    layouts.save(data)
    layouts.set_current(win().workspace, "Mine")
    redraw()
    yield from wait(3)
    a, r = area("DOC_TABS")
    y = r.y + r.height // 2
    yield from probe([(x, y) for x in range(r.x + r.width // 3, r.x + r.width - 2, 6)])
    print("RENAME TABS", sorted(k.replace("bpy.ops.blenda4d.", "") for k in MAP), flush=True)
    yield from dclick(*at("layout_use(name='Mine')"))
    yield from wait(3)
    check("Layout tab: double-click the shown saved tab turns its name into a field", IE.editing(("layout", "Mine")),
          IE.LIVE.get("key"))
    shot("rename_layout_field")
    typed("Look")
    key("RET")
    yield from wait(3)
    check("Layout tab: Enter keeps the typed name", "Look" in layouts.names() and "Mine" not in layouts.names()
          and layouts.current(win().workspace) == "Look", layouts.names())

    x, y = at("layout_use(name='Mine')")            # the ... menu: the last button of the row
    xs = [p[0] for k, pts in MAP.items() for p in pts]
    click(max(xs) + 8, y)
    yield from wait(2)
    key("R")                                        # Rename Layout: R, its underlined letter in the menu
    yield from wait(3)
    check("Layout tab: ... > Rename Layout turns the tab's name into a field", IE.editing(("layout", "Look")),
          IE.LIVE.get("key"))
    shot("rename_layout_menu")
    key("A", oskey=True)
    typed("Wide")
    click(*away())
    yield from wait(4)
    check("Layout tab: a click elsewhere keeps the typed name", "Wide" in layouts.names() and "Look" not in layouts.names(),
          layouts.names())


# --- an Asset Browser folder ------------------------------------------------------------------------------------------
def folder():
    libdir = os.path.join(OUT, "rename_lib")
    os.makedirs(libdir, exist_ok=True)
    libs = bpy.context.preferences.filepaths.asset_libraries
    for x in list(libs):
        libs.remove(x)
    libs.new(name=lib.USER_LIBRARY, directory=libdir)
    lib.add_catalog(libdir, "Props")
    if not [a for a in win().screen.areas if roles.role(a) == "ASSETS"]:
        with bpy.context.temp_override(window=win()):
            bpy.ops.blenda4d.toggle_column(name="ASSETS")
    yield from wait(14)
    assets._st.update(folder="Props", home=False)
    redraw()
    yield from wait(3)
    a, r = area("ASSETS")
    tree = r.width * assets.SPLIT
    yield from probe([(r.x + int(tree * f), y) for f in (0.25, 0.45) for y in range(r.y + r.height - 4, r.y + 4, -7)])
    print("RENAME FOLDERS", sorted(k.replace("bpy.ops.blenda4d.", "") for k in MAP)[:20], flush=True)
    yield from dclick(*at("ab_open(folder='Props')"))
    yield from wait(3)
    check("Asset folder: double-click the open folder turns its name into a field", IE.editing(("folder", "Props")),
          IE.LIVE.get("key"))
    shot("rename_folder_field")
    typed("Toys")
    key("RET")
    yield from wait(3)
    cats = [p for _u, p, _s in lib.read_catalogs(libdir)]
    check("Asset folder: Enter keeps the typed name", cats == ["Toys"] and assets._st["folder"] == "Toys",
          (cats, assets._st["folder"]))

    with bpy.context.temp_override(window=win(), area=a, region=r):
        bpy.ops.wm.call_menu(name="BLENDA4D_MT_ab_folder")
    yield from wait(2)
    key("R")                                        # Create New Folder, Rename Folder (R), Delete Folder
    yield from wait(3)
    check("Asset folder: the folder menu > Rename Folder turns its name into a field", IE.editing(("folder", "Toys")),
          IE.LIVE.get("key"))
    typed("Kit")
    key("ESC")
    yield from wait(3)
    cats = [p for _u, p, _s in lib.read_catalogs(libdir)]
    check("Asset folder: Esc keeps the old name", cats == ["Toys"] and not IE.LIVE, cats)


# --- a render setting -------------------------------------------------------------------------------------------------
def render_setting():
    with bpy.context.temp_override(window=win(), screen=win().screen):
        bpy.ops.blenda4d.render_settings()
    yield from wait(14)
    sc = bpy.context.scene
    a, r = area(RS.ROLE)
    i = sc.b4d_rs_loaded
    old = RS.sets(sc)[i].name
    with bpy.context.temp_override(window=win(), area=a, region=r):
        bpy.ops.wm.call_menu(name="BLENDA4D_MT_render_setting")
    yield from wait(2)
    key("END")                                      # Move Down, Move Up, Rename: two up from the end
    key("UP_ARROW", 2)
    key("RET")
    yield from wait(3)
    check("Render setting: the menu's Rename turns its name into a field in the list",
          bool(IE.LIVE) and IE.LIVE.get("key", ("",))[0] == "render setting", IE.LIVE.get("key"))
    shot("rename_rs_field")
    redraw()
    yield from wait(4)
    shot("rename_rs_field_later")
    typed("Final")
    key("RET")
    yield from wait(3)
    check("Render setting: Enter keeps the typed name", RS.sets(sc)[i].name == "Final", (old, RS.sets(sc)[i].name))

    yield from probe([(r.x + int(r.width * 0.12), y) for y in range(r.y + r.height - 4, r.y + 4, -4)])
    yield from dclick(*at(f"rs_row(index={i})"))    # double-click its name in the list
    yield from wait(2)
    check("Render setting: double-clicking its name in the list turns it into a field",
          bool(IE.LIVE) and IE.LIVE.get("key", ("",))[0] == "render setting", IE.LIVE.get("key"))
    shot("rename_rs_double")
    typed("Draft")
    key("RET")
    yield from wait(3)
    check("Render setting: Enter keeps the typed name", RS.sets(sc)[i].name == "Draft", RS.sets(sc)[i].name)


def run():
    switch.set_mode(True)
    setup_keys()
    yield from wait(3)
    for part in (materials, layout_tab, folder, render_setting):
        try:
            yield from part()
        except Exception:
            traceback.print_exc()
            check(f"{part.__name__}: ran to the end", False)
        IE.LIVE.clear()
    shot("rename_done")


_gen = []


def tick():
    if not _gen:
        _gen.append(run())
    try:
        next(_gen[0])
    except StopIteration:
        print("RENAME IN PLACE UI", "ALL OK" if not FAIL else "FAILED: %d %s" % (len(FAIL), FAIL), flush=True)
        bpy.ops.wm.quit_blender()
        return None
    except Exception:
        traceback.print_exc()
        print("RENAME IN PLACE UI FAILED: exception", flush=True)
        bpy.ops.wm.quit_blender()
        return None
    return 0.15


bpy.app.timers.register(tick, first_interval=4)
