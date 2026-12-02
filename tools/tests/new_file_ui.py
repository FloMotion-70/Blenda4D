# GH #48: File > New with Blenda mode on opens in the Blenda 4D layout, not half Blender.
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
def new():
    w = bpy.context.window_manager.windows[0]
    with bpy.context.temp_override(window=w):
        bpy.ops.wm.read_homefile("EXEC_DEFAULT", app_template="")
def info(t):
    def f():
        w = bpy.context.window_manager.windows[0]
        print("N48", t, w.workspace.name, w.screen.name, sorted(a.type for a in w.screen.areas), flush=True)
    return f
@bpy.app.handlers.persistent
def _after_load(_f):
    def later():
        info("after")(); ui.shot("n48")
        from blenda4d import switch
        good = bpy.context.window_manager.windows[0].workspace.name == switch.WORKSPACE
        print("N48", "PASS" if good else "FAILED", flush=True)
        bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None, first_interval=1.0, persistent=True)
    bpy.app.timers.register(later, first_interval=6.0, persistent=True)
bpy.app.handlers.load_post.append(_after_load)
N = lambda k: [lambda: None] * k
ui.PLAN += [info("before"), new]
