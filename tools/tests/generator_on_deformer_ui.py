# GH #42: Cube, Bulge (Strength changed), Subdivision Surface added with the Bulge selected, then Undo. The Subdivision
# wraps the Cube (the Bulge stays under the Cube), and Undo brings back Cube + Bulge without a crash.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> Blender --factory-startup --enable-event-simulate \
#       --window-geometry 100 60 1700 1000 --python tools/tests/generator_on_deformer_ui.py
import importlib.util, os, bpy
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
def ctx():
    w = W(); a = next(a for a in w.screen.areas if a.type == "VIEW_3D")
    return bpy.context.temp_override(window=w, area=a, region=next(r for r in a.regions if r.type == "WINDOW"))
def sel(name):
    for o in bpy.context.view_layer.objects: o.select_set(False)
    ob = bpy.data.objects[name]; ob.select_set(True); bpy.context.view_layer.objects.active = ob
def tree(t):
    print("B4D", t, [(o.name, o.parent.name if o.parent else None, o.get("b4d_type")) for o in bpy.context.scene.objects], flush=True)
def s1():
    for ob in list(bpy.data.objects): bpy.data.objects.remove(ob)
    with ctx():
        bpy.ops.ed.undo_push(message="start")
        bpy.ops.blenda4d.add_primitive(kind="cube")
        bpy.ops.ed.undo_push(message="cube")
def s2():
    sel(bpy.context.view_layer.objects.active.name)
    with ctx():
        bpy.ops.blenda4d.add_kind(kind="bulge")
    b = bpy.context.view_layer.objects.active
    b["b4d_def_strength"] = 40.0; b.update_tag()
    with ctx(): bpy.ops.ed.undo_push(message="strength")
    tree("after bulge")
def s3():
    with ctx():
        bpy.ops.blenda4d.add_kind(kind="subdivision"); bpy.ops.ed.undo_push(message="subd")
    tree("after subdivision")
def s4():
    with ctx():
        bpy.ops.ed.undo()
    tree("after undo")
def s5():
    bpy.context.view_layer.update()
    tree("after update")
    print("B4D survived", flush=True)
N = lambda k: [lambda: None] * k
ui.PLAN += [s1, *N(2), s2, *N(2), s3, *N(2), s4, *N(3), s5, done, lambda: bpy.ops.wm.quit_blender()]
