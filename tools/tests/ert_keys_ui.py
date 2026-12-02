# Discord (thorney1264): E, R, T with the pointer over the Object Manager pick Move, Rotate, Scale, and the
# viewport shows the tool's handles at once.
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
def v3d():
    return max((a for a in W().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
def key(k):
    def f():
        r = ui.om_region(); x, y = r.x + 60, r.y + 40
        W().event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
        W().event_simulate(type=k, value="PRESS", x=x, y=y); W().event_simulate(type=k, value="RELEASE", x=x, y=y)
    return f
def info(t):
    def f():
        a = v3d(); s = a.spaces.active
        tool = bpy.context.workspace.tools.from_space_view3d_mode("OBJECT")
        print("ERT", t, "tool", tool.idname if tool else None, "gizmo", s.show_gizmo, "tool gizmo", s.show_gizmo_tool,
              "obj gizmo", s.show_gizmo_object_translate, "active", bpy.context.view_layer.objects.active.name if bpy.context.view_layer.objects.active else None, flush=True)
    return f
res = []
def check():
    tool = bpy.context.workspace.tools.from_space_view3d_mode("OBJECT").idname
    print("ERT", "ok  " if tool == "builtin.move" else "FAIL", "E over the Object Manager picks Move:", tool, flush=True)
    res.append(tool == "builtin.move")
N = lambda k: [lambda: None] * k
ui.PLAN += [lambda: ui.select("Cube"), *N(2), info("start"), key("E"), *N(3), info("after E"), *N(6), lambda: print("ERT widget", bpy.context.workspace.tools.from_space_view3d_mode("OBJECT").widget, flush=True), check, lambda: ui.shot("ert_E"), *N(1),
            key("R"), *N(3), info("after R"), lambda: ui.shot("ert_R"), lambda: print("ERT", "PASS" if all(res) and bpy.context.workspace.tools.from_space_view3d_mode("OBJECT").idname == "builtin.rotate" else "FAILED", flush=True), done, lambda: bpy.ops.wm.quit_blender()]
