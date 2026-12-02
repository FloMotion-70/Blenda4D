# GH #45 (mardenblake): on the create column, press, hold, drag off the button and let go: nothing is added.
# Hold and let go on the button: the list opens and stays open, nothing added until an entry is picked.
# A quick click still adds the button's object.
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
from blenda4d import strip
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
pos = {}

def find():
    reg = next(r for a in W().screen.areas for r in a.regions if r.as_pointer() == strip._state["region"])
    b = next(b for b in strip._state["boxes"] if len(b[4]["members"]) > 1 and b[4]["op"])
    pos.update(x=reg.x + int((b[0] + b[2]) / 2), y=reg.y + int((b[1] + b[3]) / 2), label=b[4]["label"], off=reg.x + reg.width + 300)
    print("HR button", pos, flush=True)

def ev(t, v, x=None):
    def f():
        xx = pos[x] if isinstance(x, str) else (pos["x"] if x is None else x)
        W().event_simulate(type="MOUSEMOVE", value="NOTHING", x=xx, y=pos["y"])
        W().event_simulate(type=t, value=v, x=xx, y=pos["y"])
    return f

res = []
def count(label, want):
    def f():
        n = len(bpy.data.objects)
        ok = n == want()
        res.append(ok)
        print("HR", "ok  " if ok else "FAIL", label, "objects", n, flush=True)
    return f

base = {}
N = lambda k: [lambda: None] * k
ui.PLAN += [*N(2), find, lambda: base.update(n=len(bpy.data.objects)),
            # 1. hold, drag off the button, let go, then Return: nothing added (no list is open to pick from)
            ev("LEFTMOUSE", "PRESS"), *N(1), ev("MOUSEMOVE", "NOTHING", "off"), ev("LEFTMOUSE", "RELEASE", "off"), *N(1),
            ev("RET", "PRESS", "off"), ev("RET", "RELEASE", "off"), *N(1),
            count("hold, drag off, let go: nothing added", lambda: base["n"]),
            # 2. hold and let go on the button: nothing added yet; the list is open, Return picks its entry
            ev("LEFTMOUSE", "PRESS"), *N(1), ev("LEFTMOUSE", "RELEASE"), *N(1),
            count("hold, let go on the button: nothing added yet", lambda: base["n"]), lambda: ui.shot("hold_open"),
            ev("RET", "PRESS"), ev("RET", "RELEASE"), *N(2),
            count("then picking from the open list adds one", lambda: base["n"] + 1),
            # 3. a quick click adds the button's object
            lambda: base.update(n=len(bpy.data.objects)),
            lambda: (W().event_simulate(type="MOUSEMOVE", value="NOTHING", x=pos["x"], y=pos["y"]),
                     W().event_simulate(type="LEFTMOUSE", value="PRESS", x=pos["x"], y=pos["y"]),
                     W().event_simulate(type="LEFTMOUSE", value="RELEASE", x=pos["x"], y=pos["y"])), *N(2),
            count("quick click adds one", lambda: base["n"] + 1),
            lambda: print("HR", "PASS" if all(res) and len(res) == 4 else "FAILED", flush=True), done, lambda: bpy.ops.wm.quit_blender()]
