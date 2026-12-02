# UI run of the Snapping menu: Grid alone can be unticked (snapping goes off), several options tick in a row, Enable
# Snapping with nothing ticked brings Grid back, and the menu opens again after each choice.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> Blender --factory-startup --enable-event-simulate \
#       --window-geometry 100 60 1700 1000 --python tools/tests/topbar_snap_ui.py
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
import blenda4d.topbar as tb
W = lambda: bpy.context.window_manager.windows[0]
drawn = [0]
_o = tb.BLENDA4D_MT_tb_snap.draw
def _d(self, c):
    drawn[0] += 1; _o(self, c)
tb.BLENDA4D_MT_tb_snap.draw = _d
res = []
def ok(name, cond):
    res.append(cond); print("SNAP", "ok  " if cond else "FAIL", name, flush=True)
def ctx():
    w = W(); a = next(a for a in w.screen.areas if a.type == "VIEW_3D")
    return bpy.context.temp_override(window=w, area=a, region=next(r for r in a.regions if r.type == "WINDOW"))
def st():
    ts = bpy.context.scene.tool_settings
    return ts.use_snap, set(ts.snap_elements), tb.snap_none(bpy.context.scene)
def step1():
    ts = bpy.context.scene.tool_settings
    ts.use_snap = True; ts.snap_elements = {"INCREMENT"}
    with ctx():
        bpy.ops.blenda4d.tb_snap_to(element="INCREMENT", reopen=True)
    u, e, n = st()
    ok("Grid alone can be unticked: nothing ticked, snapping off", n and not u)
def step2():
    with ctx():
        bpy.ops.blenda4d.tb_snap_to(element="VERTEX", reopen=True)
    u, e, n = st()
    ok("ticking Point after none: only Point", e == {"VERTEX"} and not n)
    with ctx():
        bpy.ops.blenda4d.tb_snap_to(element="INCREMENT", reopen=True)
        bpy.ops.blenda4d.tb_snap_to(element="EDGE", reopen=True)
    u, e, n = st()
    ok("several ticked in a row: Point, Grid, Edge", e == {"VERTEX", "INCREMENT", "EDGE"})
    with ctx():
        bpy.ops.blenda4d.tb_snap_to(element="INCREMENT", reopen=True)
    ok("Grid unticked among others", st()[1] == {"VERTEX", "EDGE"})
def step3():
    bpy.context.scene.tool_settings.snap_elements = {"INCREMENT"}
    with ctx():
        bpy.ops.blenda4d.tb_snap_to(element="INCREMENT")
        bpy.ops.blenda4d.tb_snap(reopen=True)
    u, e, n = st()
    ok("Enable Snapping with nothing ticked: Grid back on", u and not n and e == {"INCREMENT"})
def step4():
    ok("menu reopened after the choices (drawn %d times)" % drawn[0], drawn[0] >= 3)
    print("SNAP", "PASS" if all(res) else "FAILED", flush=True)
N = lambda k: [lambda: None] * k
ui.PLAN += [step1, *N(2), step2, *N(2), step3, *N(2), step4, done, lambda: bpy.ops.wm.quit_blender()]
