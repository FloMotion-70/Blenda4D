# GH #44 and Discord (bluerei): unchecking then checking an object leaves its dots grey and it shows; a switched-off
# object can still be selected and deleted.
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
res = []
def ok(n, c):
    res.append(c); print("C44", "ok  " if c else "FAIL", n, flush=True)
def st(o):
    from blenda4d import managers as M
    return (M.vis_state(o, "hide_viewport"), M.vis_state(o, "hide_render"), o.hide_viewport, o.hide_get(), o.hide_select)
def s1():
    c = bpy.data.objects["Torus"]; c.b4d_enabled = False
    print("C44 off", st(c), flush=True)
def s2():
    c = bpy.data.objects["Torus"]
    for o in bpy.context.view_layer.objects: o.select_set(False)
    c.select_set(True); bpy.context.view_layer.objects.active = c
    ok("switched-off Torus can be selected", c.select_get())
def s3():
    c = bpy.data.objects["Torus"]; c.b4d_enabled = True
    s = st(c); print("C44 on again", s, flush=True)
    ok("checked again: dots grey and it shows %s" % (s,), s[:2] == (0, 0) and not s[2] and not s[3])
def s4():
    c = bpy.data.objects["Torus"]; c.b4d_enabled = False
    from blenda4d import roles
    a = roles.areas(bpy.context.window_manager.windows[0].screen, "OBJECTS")[0]; r = next(x for x in a.regions if x.type == "WINDOW")
    with bpy.context.temp_override(area=a, region=r):
        bpy.ops.blenda4d.delete()
    ok("switched-off Torus can be deleted", "Torus" not in bpy.data.objects)
    print("C44", "PASS" if all(res) else "FAILED", flush=True)
N = lambda k: [lambda: None] * k
ui.PLAN += [s1, *N(2), s2, *N(2), s3, *N(2), s4, done, lambda: bpy.ops.wm.quit_blender()]
