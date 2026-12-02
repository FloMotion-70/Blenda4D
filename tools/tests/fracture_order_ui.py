import importlib.util, os, bpy
ROOT = "/Users/josephlf/Documents/AI_Experiemnts/Blenda4D_release"
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
res = []
def ok(n, c):
    res.append(c); print("V52", "ok  " if c else "FAIL", n, flush=True)
def ctx():
    w = W(); a = next(a for a in w.screen.areas if a.type == "VIEW_3D")
    return bpy.context.temp_override(window=w, area=a, region=next(r for r in a.regions if r.type == "WINDOW"))
def sel(name):
    for o in bpy.context.view_layer.objects: o.select_set(False)
    ob = bpy.data.objects[name]; ob.select_set(True); bpy.context.view_layer.objects.active = ob
def pts(name):
    dg = bpy.context.evaluated_depsgraph_get(); return len(bpy.data.objects[name].evaluated_get(dg).data.vertices)
st = {}
def s1():
    for ob in list(bpy.data.objects): bpy.data.objects.remove(ob)
    with ctx(): bpy.ops.blenda4d.add_primitive(kind="cube")
    bpy.context.view_layer.objects.active.name = "Box"
def s2():
    sel("Box")
    with ctx(): bpy.ops.blenda4d.add_kind(kind="subdivision")
    bpy.context.view_layer.objects.active.name = "SubD"
def s3():                                   # mendo77a's order: the fracture added on the cube inside the Subdivision
    sel("Box")
    with ctx(): bpy.ops.blenda4d.add_kind(kind="voronoi")
    bpy.context.view_layer.objects.active.name = "Fracture"
def s4():
    t = [(o.name, o.parent.name if o.parent else None) for o in bpy.context.scene.objects]
    print("V52 tree", t, flush=True)
    box, fr = bpy.data.objects["Box"], bpy.data.objects["Fracture"]
    ok("hierarchy SubD > Fracture > Box", box.parent == fr and fr.parent.name == "SubD")
    ok("Box itself is not smoothed (mods %s)" % [m.name for m in box.modifiers], not any(m.type == "SUBSURF" for m in box.modifiers))
    ok("the Fracture result is smoothed (mods %s)" % [m.name for m in fr.modifiers], any(m.type == "SUBSURF" for m in fr.modifiers))
    st["raw"] = len(fr.data.vertices)
    print("V52 fracture pieces mesh points", st["raw"], flush=True)
    ok("pieces cut from the plain cube, not the smoothed one (%d points)" % st["raw"], st["raw"] < 2000)
def s5():
    from blenda4d.primitives import input_slot
    box = bpy.data.objects["Box"]; m = next(m for m in box.modifiers if m.type == "NODES")
    for name, v in (("Fillet", True),):
        it = m.node_group.interface.items_tree[name]; setattr(*input_slot(m, it.identifier), v)
    box.update_tag()
def s6():
    n = len(bpy.data.objects["Fracture"].data.vertices)
    print("V52 after fillet", n, flush=True)
    ok("Fillet on the cube reaches the fracture (%d -> %d points)" % (st["raw"], n), n != st["raw"])
    print("V52", "PASS" if all(res) else "FAILED", flush=True)
N = lambda k: [lambda: None] * k
P = []
for f in (s1, s2, s3, s4, s5, s6):
    P += [f, *N(4)]
ui.PLAN += P + [done, lambda: bpy.ops.wm.quit_blender()]
