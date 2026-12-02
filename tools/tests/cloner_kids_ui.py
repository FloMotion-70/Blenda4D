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
def sel(name):
    for o in bpy.context.view_layer.objects: o.select_set(False)
    ob = bpy.data.objects[name]; ob.select_set(True); bpy.context.view_layer.objects.active = ob
res = []
def ok(n, c):
    res.append(c); print("C51", "ok  " if c else "FAIL", n, flush=True)
def inst():
    dg = bpy.context.evaluated_depsgraph_get(); cl = bpy.data.objects["Cloner"]
    return sum(1 for i in dg.object_instances if i.is_instance and i.parent and i.parent.original == cl)
def report(t):
    from blenda4d import generators as G
    cl = bpy.data.objects.get("Cloner")
    dg = bpy.context.evaluated_depsgraph_get()
    me = cl.evaluated_get(dg).data if cl else None
    mod = G.gen_mod(cl) if cl else None
    infos = [n.inputs["Object"].default_value for n in mod.node_group.nodes if n.bl_idname == "GeometryNodeObjectInfo"] if mod and mod.node_group else []
    vs = [v.co for v in me.vertices] if me else []
    bb = [round(max(v[i] for v in vs) - min(v[i] for v in vs), 3) for i in range(3)] if vs else None
    inst = sum(1 for i in dg.object_instances if i.is_instance and i.parent and i.parent.original == cl)
    print("C51", t, "| pts", len(vs), "bbox", bb, "inst", inst, "| info", [o.name if o else None for o in infos],
          "| tree", [(o.name, o.parent.name if o.parent else None) for o in bpy.context.scene.objects if o.name not in ("Camera", "Floor", "Area", "Torus", "Sphere", "Cube", "Group")],
          "| cyl mods", [m.name for m in bpy.data.objects["Cylinder"].modifiers] if "Cylinder" in bpy.data.objects else "-", flush=True)
def s1():
    for ob in list(bpy.data.objects): bpy.data.objects.remove(ob)
    with ctx(): bpy.ops.blenda4d.add_primitive(kind="cylinder")
    bpy.context.view_layer.objects.active.name = "Cylinder"
def s2():
    sel("Cylinder")
    with ctx(): bpy.ops.blenda4d.add_kind(kind="cloner")
    cl = bpy.context.view_layer.objects.active; cl.name = "Cloner"
def s3():
    from blenda4d import generators as G
    cl = bpy.data.objects["Cloner"]
    s = G.slot(cl, "Mode"); print("C51 mode was", getattr(*s), flush=True); setattr(*s, "Grid"); cl.update_tag()
def s4(): report("grid")
def s5():
    sel("Cloner")
    with ctx(): bpy.ops.blenda4d.add_kind(kind="wave")
    w = bpy.context.view_layer.objects.active; w.name = "Wave"
    w["b4d_def_strength"] = 50.0 if "b4d_def_strength" in w else 0; w.update_tag()
def s6():
    report("with wave")
    from blenda4d import generators as G
    cl = bpy.data.objects["Cloner"]; mod = G.gen_mod(cl)
    infos = [n.inputs["Object"].default_value for n in mod.node_group.nodes if n.bl_idname == "GeometryNodeObjectInfo"]
    ok("Wave is not a clone source", not any(o and o.name == "Wave" for o in infos))
    ok("27 clones with the Wave under the Cloner", inst() == 27)
def s7():
    with ctx():
        bpy.data.objects.remove(bpy.data.objects["Wave"])
def s8():
    report("wave deleted"); ok("27 clones after deleting the Wave", inst() == 27)
    ok("no Wave left on the Cylinder", [m.name for m in bpy.data.objects["Cylinder"].modifiers] == ["Cylinder"])
def s9():
    c = bpy.data.objects["Cylinder"]; mw = c.matrix_world.copy(); c.parent = None; c.matrix_world = mw
def s10(): report("cylinder moved out"); ok("no clones once the Cylinder is out", inst() == 0)
def s11(): bpy.data.objects.remove(bpy.data.objects["Cylinder"])
def s12(): report("cylinder deleted")
def s13():
    with ctx(): bpy.ops.blenda4d.add_primitive(kind="cube")
    c = bpy.context.view_layer.objects.active; c.parent = bpy.data.objects["Cloner"]
def s14():
    report("cube added"); ok("27 clones of the new Cube", inst() == 27)
    print("C51", "PASS" if all(res) else "FAILED", flush=True)
N = lambda k: [lambda: None] * k
P = []
for f in (s1, s2, s3, s4, s5, s6, s7, s8, s9, s10, s11, s12, s13, s14):
    P += [f, *N(3)]
ui.PLAN += P + [done, lambda: bpy.ops.wm.quit_blender()]
