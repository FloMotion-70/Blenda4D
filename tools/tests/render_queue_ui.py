# UI run of the Render Queue (render_queue.py): its buttons, menus, fields and rows are used through simulated mouse
# clicks and keys, and each one is checked by what it changed.
#   B4D_OUT=<scratch> B4D_RQ_DIR=<scratch>/queue BLENDER_USER_CONFIG=<scratch>/config \
#       Blender --factory-startup --enable-event-simulate --window-geometry 100 60 1700 1000 --python tools/tests/render_queue_ui.py
# Then run it again with the same folders and B4D_RQ_PART=2: the queue must come back after the restart.
# Prints "B4D RQ ok ..." per check, "B4D RQ FAIL ..." for every check that does not hold, then "B4D RQ PASS" or "FAILED".
#
# Finding the buttons: Blender draws them, so the test moves the mouse over the window and, at each point, asks Blender
# what is under it (Copy Python Command on F10, and Ctrl+Shift+C for fields). Clicks then go to those places as real
# mouse events. Drop-down menus do not name themselves: they are found by their place in the layout, opened with a
# click and an entry is picked with the arrow keys and Return, as a user can.
import os
import runpy
import shutil
import traceback

import bpy

os.environ["B4D_STEPS"] = "wait"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("B4D_OUT", "/tmp")
PART = os.environ.get("B4D_RQ_PART", "1")
assert os.environ.get("B4D_RQ_DIR"), "point B4D_RQ_DIR at a scratch folder"
ns = runpy.run_path(os.path.join(HERE, "..", "try_ui.py"))
ns["PLAN"][:] = ns["PLAN"][:5]                  # only the sample scene; this test runs its own steps
from blenda4d import render_queue as RQ  # noqa: E402

results = []
revealed = []
RQ.reveal_hook[0] = revealed.append
MAP = {}
MOUSE = [0, 0]


def check(name, ok, extra=""):
    results.append(bool(ok))
    print("B4D RQ", "ok  " if ok else "FAIL", name, extra, flush=True)


def main_win():
    return bpy.context.window_manager.windows[0]


def q_win():
    return RQ.window()


def q_region():
    w = q_win()
    area = next(a for a in w.screen.areas if a.type == "PROPERTIES")
    return w, next(r for r in area.regions if r.type == "WINDOW")


def u():
    return bpy.context.preferences.system.ui_scale * bpy.context.preferences.system.pixel_size


def shot(name):
    """Generator: let Blender draw the window as it is now (a few real frames), then save a screenshot of it."""
    RQ.redraw()
    for _ in range(4):
        yield
    w = q_win() or main_win()
    with bpy.context.temp_override(window=w):
        bpy.ops.screen.screenshot(filepath=os.path.join(OUT, name + ".png"))
    print("B4D RQ SHOT", name, flush=True)


def wait(n=1):
    for _ in range(n):
        yield


def wait_until(cond, limit=500):
    for _ in range(limit):
        if cond():
            return
        yield


def move(x, y):
    MOUSE[:] = [x, y]
    q_win().event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)


def key(t, **mods):
    """A key press and release where the mouse is."""
    w = q_win()
    _hold(w, mods, "PRESS", *MOUSE)
    w.event_simulate(t, "PRESS", x=MOUSE[0], y=MOUSE[1], **mods)
    w.event_simulate(t, "RELEASE", x=MOUSE[0], y=MOUSE[1], **mods)
    if mods:
        _let_go(w, *MOUSE)


def type_text(text):
    w = q_win()
    for ch in text:
        w.event_simulate("A", "PRESS", x=MOUSE[0], y=MOUSE[1], unicode=ch)
        w.event_simulate("A", "RELEASE", x=MOUSE[0], y=MOUSE[1])


MODKEY = {"shift": "LEFT_SHIFT", "ctrl": "LEFT_CTRL", "alt": "LEFT_ALT", "oskey": "OSKEY"}


def _hold(w, mods, value, x, y):
    for m, on in mods.items():
        if on:
            w.event_simulate(MODKEY[m], value, x=x, y=y)


def _let_go(w, x, y):
    """Simulated keys with modifiers leave the modifier down in Blender's event state: let go of them."""
    for k in ("LEFT_SHIFT", "LEFT_CTRL", "LEFT_ALT", "OSKEY"):
        w.event_simulate(k, "RELEASE", x=x, y=y)


def click_at(x, y, **mods):
    """Generator: move there, let Blender see the mouse over the button, then press and let go."""
    move(x, y)
    yield
    w = q_win()
    _hold(w, mods, "PRESS", x, y)
    w.event_simulate("LEFTMOUSE", "PRESS", x=x, y=y, **mods)
    w.event_simulate("LEFTMOUSE", "RELEASE", x=x, y=y, **mods)
    yield                                      # the button runs its command first, with the modifiers still down
    _let_go(w, x, y)
    yield


# --- the button map -------------------------------------------------------------------------------------------------
def _copy_key():
    """Blender's Copy Python Command on F10 while the test runs: buttons name themselves."""
    kc = bpy.context.window_manager.keyconfigs.addon
    km = kc.keymaps.new(name="User Interface", space_type="EMPTY", region_type="WINDOW")
    km.keymap_items.new("ui.copy_python_command_button", "F10", "PRESS")


def _probe(points):
    w = q_win()
    wm = bpy.context.window_manager
    for x, y in points:
        wm.clipboard = ""
        w.event_simulate("MOUSEMOVE", "NOTHING", x=x, y=y)
        w.event_simulate("F10", "PRESS", x=x, y=y)
        w.event_simulate("F10", "RELEASE", x=x, y=y)
        w.event_simulate("C", "PRESS", x=x, y=y, ctrl=True, shift=True)
        w.event_simulate("C", "RELEASE", x=x, y=y, ctrl=True, shift=True)
        _let_go(w, x, y)
        yield
        got = wm.clipboard
        if got:
            MAP.setdefault(got, []).append((x, y))


def scan():
    """Up and down a few columns (the list's cells, the page's fields), then across the toolbar row."""
    MAP.clear()
    _w, r = q_region()
    top, bottom = r.y + r.height - 3, r.y + 4
    move(r.x + r.width // 2, bottom)            # Blender keeps the last clicked button active until the mouse leaves
    yield                                       # it; without this the first probe copies that button's name
    yield
    for fx in (0.02, 0.085, 0.19, 0.5, 0.97):
        yield from _probe([(r.x + int(r.width * fx), y) for y in range(top, bottom, -4)])
    tool_y = [y for k, pts in MAP.items() if "rq_open" in k for _x, y in pts]
    if tool_y:
        ty = sorted(tool_y)[len(tool_y) // 2]
        for y in (ty, ty + round(25 * u())):
            yield from _probe([(x, y) for x in range(r.x + 4, r.x + r.width - 2, 5)])
    print("B4D RQ MAP", sorted(k.replace("bpy.ops.blenda4d.", "") for k in MAP), flush=True)


def at(text):
    """The middle of a button: the points that copied text containing `text` (the exact text when several do)."""
    hits = [k for k in MAP if text in k]
    if not hits:
        raise KeyError(text)
    pts = MAP[hits[0]] if len(hits) == 1 else MAP.get(text, MAP[sorted(hits)[0]])
    ys = sorted({y for _x, y in pts})
    y = ys[len(ys) // 2]
    xs = sorted(x for x, yy in pts if yy == y)
    return xs[len(xs) // 2], y


def row(jid):
    """The scan's name for a job's File cell: the row toggle at the job's place in the list."""
    i = [j["id"] for j in RQ.S.jobs].index(jid)
    return f"b4d_rq.rows[{i}].sel"


def drag(jid, rows, shot_name=None):
    """Generator: press on the job's File cell, move `rows` rows down (negative: up) in small steps, let go."""
    x, y = at(row(jid))
    move(x, y)
    yield
    w = q_win()
    w.event_simulate("LEFTMOUSE", "PRESS", x=x, y=y)
    yield
    yield
    step = RQ.pitch() * rows / 10
    for k in range(1, 11):
        w.event_simulate("MOUSEMOVE", "NOTHING", x=x, y=int(y - step * k))
        yield
    for _ in range(4):
        yield
    if shot_name:
        RQ.redraw()
        for _ in range(4):
            yield
        with bpy.context.temp_override(window=w):
            bpy.ops.screen.screenshot(filepath=os.path.join(OUT, shot_name + ".png"))
        print("B4D RQ SHOT", shot_name, flush=True)
        check("a line shows where the jobs will land while dragging", RQ.D.get("dragging") and RQ.drop_slot() is not None)
    w.event_simulate("LEFTMOUSE", "RELEASE", x=x, y=int(y - step * 10))
    for _ in range(6):
        yield


def click(text, **mods):
    x, y = at(text)
    yield from click_at(x, y, **mods)


def pick_from_menu(x, y, downs, done, label):
    """Open the drop-down at (x, y), press Down `downs` times (the first Down lights the first entry; greyed entries
    count too) and Return; done() says whether the entry was picked."""
    yield from click_at(x, y)
    yield from wait(2)
    for _ in range(downs):
        key("DOWN_ARROW")
        yield
    key("RET")
    yield from wait(3)
    ok = done()
    if not ok:
        key("ESC")
        yield
    check(label, ok)


def page_menu_y(row):
    """The Basic page's drop-downs (0 Variation, 1 Render Setting, 2 Camera, 3 Renderer) sit right above Auto Rename."""
    _x, ay = at("b4d_rq.auto_rename")
    pitch = round(20 * u()) + 2
    return ay + round(11 * u()) + (4 - row) * pitch


def page_menu_x():
    _w, r = q_region()
    return r.x + int(r.width * 0.6)


def bar_menu(name):
    """The menu bar's File, Jobs and Show/Filter, left to right, on the row above the toolbar."""
    _x, ty = at("rq_open")
    _w, r = q_region()
    x = {"File": 26, "Jobs": 76, "ShowFilter": 145}[name]
    return r.x + round(x * u()), ty + round(25 * u())


def scroll(down):
    _w, r = q_region()
    move(r.x + r.width // 2, r.y + r.height // 2)
    yield
    for _ in range(25):
        key("WHEELDOWNMOUSE" if down else "WHEELUPMOUSE")
    yield from wait(3)


# --- scenes ------------------------------------------------------------------------------------------------------------
def _icon(name):
    from blenda4d import icons
    p = icons._load().get(name)
    return p.icon_id if p is not None else -1


VAR = {}


def _material(name, rgb):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (*rgb, 1)
    m.diffuse_color = (*rgb, 1)                         # what Workbench shows
    return m


def make_variation():
    """scene_b.blend: Default keeps a grey cube; the variation "Red Look" (recorded through Variations) makes it red."""
    from blenda4d import variations as V
    sc = bpy.context.scene
    cube = bpy.data.objects["Cube"]
    grey, red = _material("Look Grey", (0.5, 0.5, 0.5)), _material("Look Red", (1.0, 0.0, 0.0))
    if cube.material_slots:
        cube.material_slots[0].material = grey
    else:
        cube.data.materials.append(grey)
    V.ensure(sc)
    yield from wait(3)
    VAR["uid"] = V.new(sc, name="Red Look")
    yield from wait(3)
    cube.material_slots[0].material = red
    sc.camera = bpy.data.objects["Side Camera"]          # the variation brings its own camera too
    yield from wait(6)
    check("the scene's variation Red Look records the red cube", bool(V.changes(V.find(sc, VAR["uid"]))))
    V.activate(sc, V.DEFAULT)
    yield from wait(3)
    check("and Default keeps it grey", cube.material_slots[0].material == grey)
    check("and its own camera", sc.camera == bpy.data.objects["Camera"], sc.camera)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scene_b.blend"), copy=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scene_a.blend"))


def red_share(path):
    """The share of an image's pixels that are clearly red."""
    im = bpy.data.images.load(path)
    px = list(im.pixels)
    bpy.data.images.remove(im)
    n = len(px) // 4
    return sum(1 for i in range(n) if px[4 * i] > 0.3 and px[4 * i] > 2.5 * max(px[4 * i + 1], px[4 * i + 2])) / max(1, n)


def make_scenes():
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = 96, 54, 100
    sc.render.image_settings.file_format = "PNG"
    sc.b4d_render.frame_range = "MANUAL"
    sc.b4d_render.frame_from, sc.b4d_render.frame_to = 1, 3
    cam2 = bpy.data.objects.new("Side Camera", bpy.data.cameras.new("Side Camera"))
    sc.collection.objects.link(cam2)
    cam2.location = (12, 0, 3)
    cam2.rotation_euler = (1.4, 0, 1.57)
    sc.camera = bpy.data.objects["Camera"]
    from blenda4d import render_settings as rs
    sc.render.filepath = os.path.join(OUT, "render_a", "a_")   # before the copy, so both settings save there
    rs.ensure(sc)
    bpy.ops.blenda4d.rs_duplicate()                     # a second render setting: smaller, and 30 frames long
    sc.b4d_rsets[sc.b4d_rs_loaded].name = "Small"
    sc.render.resolution_x, sc.render.resolution_y = 48, 27
    sc.b4d_render.frame_from, sc.b4d_render.frame_to = 1, 30
    rs.commit(sc)
    rs._select(sc, 0)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scene_b.blend"), copy=True)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, "scene_a.blend"))


def steps_part1():
    for d in ("render_a", "out_b"):
        shutil.rmtree(os.path.join(OUT, d), ignore_errors=True)
    yield from wait(12)                                  # the sample scene and Blenda's layout
    _copy_key()
    make_scenes()
    yield from make_variation()
    from blenda4d import menus
    ops = [i[1] for i in menus.MAIN["Render"] if i != menus.SEP]
    check("Render menu has Add to Render Queue and Render Queue...",
          "blenda4d.add_to_render_queue" in ops and "blenda4d.render_queue" in ops)
    with bpy.context.temp_override(window=main_win()):
        bpy.ops.blenda4d.add_to_render_queue()          # Render > Add to Render Queue: adds and opens the window
    yield from wait(6)
    check("Add to Render Queue opens the window", q_win() is not None)
    check("Add to Render Queue adds the scene", len(RQ.S.jobs) == 1 and RQ.S.jobs[0]["file"].endswith("scene_a.blend"))
    yield from wait_until(lambda: RQ.S.jobs and RQ.S.jobs[0]["probed"])
    j1 = RQ.S.jobs[0]
    check("the scene is read: cameras", sorted(j1["cameras"]) == ["Camera", "Side Camera"], j1["cameras"])
    check("the scene is read: render settings", j1["rsets"] == ["Render Setting", "Small"], j1["rsets"])
    check("the scene is read: frames", j1["frames"] == [1, 2, 3], j1["frames"])
    check("the scene is read: renderer", j1["engine"] == "BLENDER_WORKBENCH", j1["engine"])
    with bpy.context.temp_override(window=q_win()):    # File > Open... picks files in Blender's file browser
        bpy.ops.blenda4d.rq_open(filepath=os.path.join(OUT, "scene_b.blend"), directory=OUT)
    yield from wait_until(lambda: len(RQ.S.jobs) == 2 and all(j["probed"] for j in RQ.S.jobs))
    check("Open adds a scene file", len(RQ.S.jobs) == 2)
    yield from wait(3)
    yield from scan()
    yield from click("rq_add_current")
    yield from wait(3)
    check("toolbar Add Current Scene adds a job", len(RQ.S.jobs) == 3)
    yield from wait_until(lambda: all(j["probed"] for j in RQ.S.jobs))
    yield from scan()
    yield from shot("rq_three_jobs")
    ids = [j["id"] for j in RQ.S.jobs]
    # rows: click a file name to select it; Shift and Cmd
    yield from click(row(ids[1]))
    check("click a job selects it", RQ.S.selected == {ids[1]} and RQ.S.active == ids[1], RQ.S.selected)
    yield from click(row(ids[2]), shift=True)
    check("Shift-click selects the jobs in between", RQ.S.selected == {ids[1], ids[2]}, RQ.S.selected)
    yield from click(row(ids[1]), oskey=True)
    check("Cmd-click takes one out", RQ.S.selected == {ids[2]}, RQ.S.selected)
    # drag to reorder: one job, then a selection of two
    yield from scan()
    yield from drag(ids[0], 1.6, "rq_drag")
    order = [j["id"] for j in RQ.S.jobs]
    check("dragging a job down drops it where the line was", order == [ids[1], ids[0], ids[2]], order)
    yield from scan()
    yield from drag(ids[0], -1.6)
    order = [j["id"] for j in RQ.S.jobs]
    check("dragging it up puts it back", order == ids, order)
    yield from scan()
    yield from click(row(ids[1]))
    yield from click(row(ids[2]), shift=True)
    yield from drag(ids[2], -2.6)
    order = [j["id"] for j in RQ.S.jobs]
    check("dragging a selection moves all its jobs", order == [ids[1], ids[2], ids[0]], order)
    yield from scan()
    yield from drag(ids[0], -2.6)
    order = [j["id"] for j in RQ.S.jobs]
    check("and a job dragged to the top lands first", order == ids, order)
    yield from scan()
    yield from click(row(ids[2]))
    # the Render box
    yield from click(f"rq_enable(jid={ids[2]})")
    check("Render box switches a job off", not RQ.job(ids[2])["enabled"])
    yield from click(f"rq_enable(jid={ids[2]})")
    check("Render box switches it on again", RQ.job(ids[2])["enabled"])
    # order: Alt+Up / Alt+Down over the list, and Jobs > Move Down
    move(*at(row(ids[2])))
    yield
    key("UP_ARROW", alt=True)
    yield from wait(2)
    check("Alt+Up moves the selected job up", [j["id"] for j in RQ.S.jobs] == [ids[0], ids[2], ids[1]])
    key("DOWN_ARROW", alt=True)
    yield from wait(2)
    check("Alt+Down moves it back", [j["id"] for j in RQ.S.jobs] == ids)
    yield from scan()
    yield from click(row(ids[1]))
    yield from pick_from_menu(*bar_menu("Jobs"), 4, lambda: [j["id"] for j in RQ.S.jobs] == [ids[0], ids[2], ids[1]],
                              "Jobs > Move Down moves the selected job down")
    yield from pick_from_menu(*bar_menu("Jobs"), 3, lambda: [j["id"] for j in RQ.S.jobs] == ids, "Jobs > Move Up moves it back")
    # the Basic page of job 1: its render setting and camera
    yield from scan()
    yield from click(row(ids[0]))
    yield from scroll(True)
    yield from scan()
    yield from shot("rq_basic_lower")
    yield from pick_from_menu(page_menu_x(), page_menu_y(1), 2, lambda: RQ.job(ids[0])["rset"] == 1,
                              "Render Setting menu picks Small for the job")
    yield from pick_from_menu(page_menu_x(), page_menu_y(2), 3, lambda: RQ.job(ids[0])["camera"] == "Side Camera",
                              "Camera menu picks Side Camera for the job")
    # the Renderer menu for job 3 alone: Workbench, whatever the queue's choice
    yield from scroll(False)
    yield from scan()
    yield from click(row(ids[2]))
    yield from scroll(True)
    yield from scan()
    yield from pick_from_menu(page_menu_x(), page_menu_y(3), 2 + [k for k, _n in RQ.engines()].index("BLENDER_WORKBENCH"),
                              lambda: RQ.job(ids[2])["engine_set"] == "BLENDER_WORKBENCH",
                              "Renderer menu sets Workbench for the selected job")
    yield from click("b4d_rq.auto_rename")
    yield from wait(1)
    check("Auto Rename box switches", RQ.job(ids[2])["auto_rename"] is False)
    yield from click("b4d_rq.auto_rename")
    yield from wait(1)
    check("Auto Rename box switches back", RQ.job(ids[2])["auto_rename"] is True)
    outs = RQ.effective_outputs()
    check("Auto Rename numbers a job that saves where one above saves", outs[ids[2]] != outs[ids[0]], outs[ids[2]])
    # job 2 saves somewhere else: typed into its Output File field
    yield from scroll(False)
    yield from scan()
    yield from click(row(ids[1]))
    yield from scroll(True)
    yield from scan()
    yield from click("b4d_rq.output")
    yield from wait(1)
    key("A", ctrl=True)
    type_text(os.path.join(OUT, "out_b", "b_"))
    key("RET")
    yield from wait(2)
    check("typing a path into Output File sets the job's save path", RQ.job(ids[1])["output"] == os.path.join(OUT, "out_b", "b_"),
          RQ.job(ids[1])["output"])
    yield from shot("rq_basic_paths")
    names = [n for _u, n in RQ.job(ids[1])["variations"]]
    check("the queue read job 2's variations", names == ["Default", "Red Look"], names)
    yield from pick_from_menu(page_menu_x(), page_menu_y(0), 2, lambda: RQ.job(ids[1])["variation"] == VAR.get("uid"),
                              "Variation menu picks Red Look for job 2")
    check("the list shows it", RQ.variation_label(RQ.job(ids[1])) == "Red Look", RQ.variation_label(RQ.job(ids[1])))
    check("and the camera the variation brings", RQ.camera_label(RQ.job(ids[1])) == "Side Camera (Default)",
          RQ.camera_label(RQ.job(ids[1])))
    check("a job on Default keeps the scene's camera", RQ.job(ids[0])["camera_default"] == "Camera",
          RQ.job(ids[0])["camera_default"])
    # the queue's Renderer (toolbar): EEVEE for every job without its own
    yield from scroll(False)
    yield from scan()
    x, y = at("b4d_rq.engine")
    eevee = 2 + [k for k, _n in RQ.engines()].index(next(k for k, _n in RQ.engines() if k.startswith("BLENDER_EEVEE")))
    yield from pick_from_menu(x, y, eevee, lambda: RQ.S.prefs["engine"].startswith("BLENDER_EEVEE"),
                              "toolbar Renderer sets the queue's renderer (EEVEE)")
    check("a job's own renderer wins over the queue's", RQ.engine_override(RQ.job(ids[2])) == "BLENDER_WORKBENCH"
          and RQ.engine_override(RQ.job(ids[0])).startswith("BLENDER_EEVEE"))
    yield from scan()
    yield from shot("rq_ready")
    check("a job not rendered yet shows a grey dot", RQ.dot(RQ.job(ids[0]))[0] == _icon("waiting__queue"))
    # Stop sits right of Start, as Add Current Scene sits right of Open: where it is while it is still greyed out
    sx, sy = at('cmd="start"')
    stop_at = (sx + at("rq_add_current")[0] - at("rq_open")[0], sy)
    # Start (toolbar): renders in the background while Blenda keeps working
    yield from click('cmd="start"')
    check("Start starts the first ticked job", RQ.S.running and RQ.S.current == ids[0])
    yield from wait_until(lambda: RQ.job(ids[0])["done"] >= 2, 3000)
    j1 = RQ.job(ids[0])
    check("progress shows per job", j1["done"] >= 2 and j1["total"] == 30, f"{j1['done']}/{j1['total']}")
    check("a rendering job shows a yellow dot", RQ.dot(j1)[0] == _icon("rendering__queue"))
    bpy.context.view_layer.objects.active.location.x += 0.5        # Blenda is free while it renders
    check("Blenda can be used while a job renders", RQ.S.proc is not None)
    yield from wait(2)
    yield from shot("rq_rendering")                                # the Status cell is a progress bar: frame and count
    yield from click_at(*stop_at)
    yield from wait(4)
    check("Stop stops the job", not RQ.S.running and RQ.job(ids[0])["status"] == "stopped",
          (RQ.job(ids[0])["status"], RQ.job(ids[0])["done"]))
    kept = RQ.job(ids[0])["done"]
    yield from pick_from_menu(*bar_menu("Jobs"), 1, lambda: RQ.S.running, "Jobs > Start Rendering starts again")
    yield from wait_until(lambda: not RQ.S.running and RQ.S.proc is None, 6000)
    yield from wait(4)
    sts = [RQ.job(i)["status"] for i in ids]
    check("all three jobs finish", sts == ["finished"] * 3, [(RQ.job(i)["status"], RQ.job(i)["message"]) for i in ids])
    check("finished jobs untick their Render box", not any(RQ.job(i)["enabled"] for i in ids))
    check("and show a green check", all(RQ.dot(RQ.job(i))[0] == _icon("done__queue") for i in ids))
    resumed = [t for _s, t in RQ.job(ids[0])["log_lines"] if "already on disk" in t]
    check("Start after Stop goes on where it stopped (frames on disk are kept)", kept <= len(resumed) < 30,
          (len(resumed), kept))       # frames saved after the list's last update are kept too
    a = os.path.join(OUT, "render_a")
    files = sorted(os.listdir(a)) if os.path.isdir(a) else []
    check("job 1 saved its 30 frames where its render setting saves",
          [f for f in files if f.startswith("a_0")] == [f"a_{i:04d}.png" for i in range(1, 31)], files[:4])
    check("the list shows that place for job 1", RQ.output_of(RQ.job(ids[0])) == os.path.join(a, "a_"),
          RQ.output_of(RQ.job(ids[0])))
    if files:
        img = bpy.data.images.load(os.path.join(a, files[0]))
        check("job 1 used its own Render Setting (Small: 48 x 27)", tuple(img.size) == (48, 27), tuple(img.size))
        bpy.data.images.remove(img)
    log1 = " ".join(t for _s, t in RQ.job(ids[0])["log_lines"])
    log3 = " ".join(t for _s, t in RQ.job(ids[2])["log_lines"])
    check("job 1 used its own camera", "camera Side Camera" in log1)
    check("job 1 rendered with the queue's renderer (EEVEE)", "BLENDER_EEVEE" in log1, log1[-160:])
    check("job 3 rendered with its own renderer (Workbench)", "BLENDER_WORKBENCH" in log3)
    check("job 2 saved to its own Output File", os.path.isfile(os.path.join(OUT, "out_b", "b_0001.png")))
    log2 = " ".join(t for _s, t in RQ.job(ids[1])["log_lines"])
    check("job 2 rendered its variation", "variation Red Look" in log2, log2[-200:])
    check("from the camera its variation brings", "camera Side Camera, variation Red Look" in log2, log2[-200:])
    b1, a3 = os.path.join(OUT, "out_b", "b_0001.png"), os.path.join(a, "a_3_0001.png")
    if os.path.isfile(b1) and os.path.isfile(a3):
        rb, ra = red_share(b1), red_share(a3)
        check("job 2's frames show the variation's look (a red cube)", rb > 0.01, f"{rb:.3f}")
        check("job 3, on Default, shows no red cube", ra < 0.002, f"{ra:.3f}")
    renamed = [f for f in files if f.startswith("a_3_")]
    check("job 3 saves where job 1 does: renamed, nothing overwritten", len(renamed) == 3, renamed)
    yield from shot("rq_finished")
    # the last toolbar group, Show/Filter
    yield from scan()
    yield from click(row(ids[1]))
    yield from scan()
    revealed.clear()
    yield from click('cmd="show_image"')
    check("Show Image shows the job's image", revealed and os.path.basename(revealed[-1]).startswith("b_0"), revealed)
    revealed.clear()
    yield from pick_from_menu(*bar_menu("ShowFilter"), 2, lambda: revealed and revealed[-1].endswith("scene_b.blend"),
                              "Show/Filter > Show in Finder shows the scene file")
    yield from click('cmd="open_viewer"')
    yield from wait(15)
    from blenda4d import viewer
    seq = viewer.S.seq
    check("Render Viewer opens with the job's images", seq is not None and len(seq.frames) == 3, seq and len(seq.frames))
    # Log tab
    yield from scan()
    x, y = at("b4d_rq.tab")
    _w, r = q_region()
    yield from click_at(x + int(r.width * 0.2), y)            # the second half of the tab row: Log
    yield from wait(2)
    check("the Log tab opens", bpy.context.window_manager.b4d_rq.tab == "LOG")
    yield from shot("rq_log")
    check("the log has the job's lines", len(RQ.job(ids[1])["log_lines"]) > 3)
    yield from click_at(x, y)
    yield from wait(2)
    check("and Basic again", bpy.context.window_manager.b4d_rq.tab == "BASIC")
    # the corner button, Remove
    yield from scan()
    yield from click('cmd="compact"')
    check("the corner button shows the list only", RQ.S.compact)
    yield from wait(2)
    yield from shot("rq_compact")
    yield from scan()
    yield from click('cmd="compact"')
    yield from wait(3)
    check("and the details again", not RQ.S.compact)
    yield from scan()
    yield from click(row(ids[2]))
    yield from scan()
    yield from click('cmd="delete"')
    check("Remove takes the selected job out", [j["id"] for j in RQ.S.jobs] == ids[:2])


def steps_part2():
    yield from wait(12)
    _copy_key()
    with bpy.context.temp_override(window=main_win()):
        bpy.ops.blenda4d.render_queue()                 # Render > Render Queue...
    yield from wait(6)
    check("after a restart the list comes back", len(RQ.S.jobs) == 2, [os.path.basename(j["file"]) for j in RQ.S.jobs])
    check("with its results", all(j["status"] == "finished" for j in RQ.S.jobs))
    check("and its renderer choice", RQ.S.prefs["engine"].startswith("BLENDER_EEVEE"))
    yield from shot("rq_after_restart")
    yield from scan()
    yield from click('cmd="delete_all"')
    check("Remove All empties the list", not RQ.S.jobs)


_gen = [steps_part1() if PART == "1" else steps_part2()]


def tick():
    try:
        next(_gen[0])
        return 0.02
    except StopIteration:
        print("B4D RQ", "PASS" if all(results) else "FAILED", len(results), "checks", flush=True)
        bpy.ops.wm.quit_blender()
        return None
    except Exception:
        traceback.print_exc()
        print("B4D RQ FAILED (error)", flush=True)
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(tick, first_interval=1.0)
