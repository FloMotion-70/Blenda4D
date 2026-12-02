# GH #45 on the tool column (left): hold a grouped tool and let go on it, its list opens (nothing used);
# hold, drag off and let go, nothing opens.
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
from blenda4d import toolcol, modeltools
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
pos = {}
def find():
    for c in toolcol.columns(W()):
        for b in toolcol._layout(W()).get(c[0].as_pointer(), []):
            if "entry" in b[4] and len(b[4]["members"]) > 1:
                r = c[1]
                pos.update(x=r.x + int((b[0] + b[2]) / 2), y=r.y + int((b[1] + b[3]) / 2), label=b[4]["label"], off=r.x + 400)
                print("HT button", pos, flush=True); return
    print("HT no grouped tool found", flush=True)
def ev(t, v, x="x"):
    def f():
        W().event_simulate(type="MOUSEMOVE", value="NOTHING", x=pos[x], y=pos["y"])
        W().event_simulate(type=t, value=v, x=pos[x], y=pos["y"])
    return f
res = []
def check(label, want_open):
    def f():
        ok = bool(modeltools._open) == want_open
        res.append(ok); print("HT", "ok  " if ok else "FAIL", label, "list open:", bool(modeltools._open), flush=True)
    return f
N = lambda k: [lambda: None] * k
ui.PLAN += [lambda: ui.select("Cube"), lambda: bpy.ops.object.mode_set(mode="EDIT"), *N(3), find, lambda: modeltools._open.clear(),
            ev("MOUSEMOVE", "NOTHING"), ev("LEFTMOUSE", "PRESS"), *N(1), ev("MOUSEMOVE", "NOTHING", "off"), ev("LEFTMOUSE", "RELEASE", "off"), *N(1),
            check("hold, drag off, let go: no list", False),
            ev("MOUSEMOVE", "NOTHING"), ev("LEFTMOUSE", "PRESS"), *N(1), ev("LEFTMOUSE", "RELEASE"), *N(1),
            check("hold, let go on it: list opens", True), lambda: ui.shot("hold_tools"),
            ev("ESC", "PRESS", "off"), ev("ESC", "RELEASE", "off"), *N(1),
            lambda: print("HT", "PASS" if res and all(res) else "FAILED", flush=True), done, lambda: bpy.ops.wm.quit_blender()]
