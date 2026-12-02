# Coordinates page: P, R and S side by side under TRANSFORM, key dots on the left of each label.
# Tab goes down a column (P.X, P.Y, P.Z), then on to the next column (R.X ...). Driven with real clicks and keys.
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
OB = lambda: bpy.data.objects["Cube"]
POS = {}
def find():                                   # P.X and P.Z value fields, measured from the Attribute Manager's corner
    a = min((a for a in W().screen.areas if a.type == "PROPERTIES" and a.height > 200), key=lambda a: (-a.x, a.y))
    top = a.y + a.height
    POS.update(PX=(a.x + 83, top - 181), PZ=(a.x + 83, top - 221))
    print("COORD fields", POS, flush=True)
def setup():
    ui.scene()
    OB().b4d_pos = (12, 34, 56); OB().b4d_rot = (10, 20, 30); OB().b4d_scale = (1, 2, 3)
    bpy.context.window_manager.b4d_am_tab = "COORD"
def click(k):
    def f():
        p = POS[k]
        W().event_simulate(type="MOUSEMOVE", value="NOTHING", x=p[0], y=p[1])
        W().event_simulate(type="LEFTMOUSE", value="PRESS", x=p[0], y=p[1])
        W().event_simulate(type="LEFTMOUSE", value="RELEASE", x=p[0], y=p[1])
    return f
NAMES = {"5": "FIVE", "7": "SEVEN", "9": "NINE", "1": "ONE"}
def typ(text):
    def f():
        for ch in text:
            W().event_simulate(type=NAMES[ch], value="PRESS", unicode=ch)
            W().event_simulate(type=NAMES[ch], value="RELEASE")
    return f
def key(k):
    return lambda: (W().event_simulate(type=k, value="PRESS"), W().event_simulate(type=k, value="RELEASE"))
res = []
def check(label, fn):
    def f():
        got = fn(); ok = got[0]; res.append(ok)
        print("COORD", "ok  " if ok else "FAIL", label, got[1], flush=True)
    return f
r2 = lambda v: tuple(round(x, 2) for x in v)
N = lambda k: [lambda: None] * k
ui.PLAN += [*N(2), setup, *N(3), find, lambda: ui.shot("coord_grid"),
            click("PX"), *N(2), typ("5"), key("TAB"), *N(1), typ("7"), key("RET"), *N(2),
            check("Tab from P.X goes to P.Y", lambda: (r2(OB().b4d_pos) == (5, 7, 56), r2(OB().b4d_pos))),
            click("PZ"), *N(2), typ("9"), key("TAB"), *N(1), typ("11"), key("RET"), *N(2),
            check("Tab from P.Z goes to R.X", lambda: (r2(OB().b4d_pos)[2] == 9 and r2(OB().b4d_rot)[0] == 11,
                                                         (r2(OB().b4d_pos), r2(OB().b4d_rot)))),
            lambda: print("COORD", "PASS" if all(res) and len(res) == 2 else "FAILED", flush=True),
            done, lambda: bpy.ops.wm.quit_blender()]
