# GH #50: a deep stack (Remesh > Remesh > Symmetry x5 > Cylinder, with Bend and Bulge) keeps every row's icon and
# tags in its own row. Screenshot test: look at om_deep_stack.png in B4D_OUT.
import importlib.util, os, bpy
ROOT = "/Users/josephlf/Documents/AI_Experiemnts/Blenda4D_release"
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
def ctx():
    w = W(); a = next(a for a in w.screen.areas if a.type == "VIEW_3D")
    return bpy.context.temp_override(window=w, area=a, region=next(r for r in a.regions if r.type == "WINDOW"))
def sel(ob):
    for o in bpy.context.view_layer.objects: o.select_set(False)
    ob.select_set(True); bpy.context.view_layer.objects.active = ob
def s1():
    for ob in list(bpy.data.objects): bpy.data.objects.remove(ob)
    with ctx(): bpy.ops.blenda4d.add_primitive(kind="cylinder")
def wrap(k):
    def f():
        top = next(o for o in bpy.context.scene.objects if o.parent is None)
        sel(top)
        with ctx(): bpy.ops.blenda4d.add_kind(kind=k)
    return f
def dfm(k):
    def f():
        top = next(o for o in bpy.context.scene.objects if o.parent is None and o.get("b4d_type") == "remesh")
        sel(top)
        with ctx(): bpy.ops.blenda4d.add_kind(kind=k)
    return f
def expand():
    from blenda4d import managers
    for o in bpy.context.scene.objects:
        try: managers.set_open(o, True)
        except Exception: pass
N = lambda k: [lambda: None] * k
P = [s1, *N(2)]
for k in ("symmetry",) * 5 + ("remesh",) * 2:
    P += [wrap(k), *N(2)]
P += [dfm("bend"), *N(2), dfm("bulge"), *N(3), lambda: ui.shot("om_deep_stack"), *N(1)]
ui.PLAN += P + [done, lambda: bpy.ops.wm.quit_blender()]
