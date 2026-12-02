import importlib.util, os, bpy
ROOT = "/Users/josephlf/Documents/AI_Experiemnts/Blenda4D_release"
os.environ["B4D_STEPS"] = ""
spec = importlib.util.spec_from_file_location("try_ui", os.path.join(ROOT, "tools", "try_ui.py"))
ui = importlib.util.module_from_spec(spec); spec.loader.exec_module(ui)
done = ui.PLAN.pop()
W = lambda: bpy.context.window_manager.windows[0]
res = []
def ok(n, c):
    res.append(c); print("OM41", "ok  " if c else "FAIL", n, flush=True)
def names(): return sorted(o.name for o in bpy.context.scene.objects)
def par(n):
    o = bpy.data.objects.get(n); return o.parent.name if o and o.parent else None
def setup():
    b = bpy.data.objects.new("Bulgy", None); bpy.context.scene.collection.objects.link(b)
    b.parent = bpy.data.objects["Cube"]
    print("OM41 start", names(), flush=True)
def hover_om():
    r = ui.om_region(); ui.ev("MOUSEMOVE", "NOTHING", r.x + 60, r.y + 20)
def key(k, **m):
    def f():
        r = ui.om_region(); x, y = r.x + 60, r.y + 20
        w = W()
        for mk in ("OSKEY",) if m else ():
            w.event_simulate(type=mk, value="PRESS", x=x, y=y)
        w.event_simulate(type=k, value="PRESS", x=x, y=y, **m); w.event_simulate(type=k, value="RELEASE", x=x, y=y, **m)
        for mk in ("OSKEY",) if m else ():
            w.event_simulate(type=mk, value="RELEASE", x=x, y=y)
    return f
def check_copy():
    n = names()
    ok("paste: a new Cube with its Bulgy, no new Group", len([x for x in n if x.startswith("Cube")]) == 2
       and len([x for x in n if x.startswith("Bulgy")]) == 2 and len([x for x in n if x.startswith("Group")]) == 1)
    new = next(x for x in n if x.startswith("Cube") and x != "Cube")
    nb = next(x for x in n if x.startswith("Bulgy") and x != "Bulgy")
    ok("pasted Cube hangs free, its Bulgy under it (%s > %s)" % (new, nb), par(new) is None and par(nb) == new)
    ok("pasted Cube keeps its place in the world", (bpy.data.objects[new].matrix_world.translation - bpy.data.objects["Cube"].matrix_world.translation).length < 1e-4)
    print("OM41 after paste", n, flush=True)
def check_delete():
    n = names()
    ok("Delete on Group takes Group, Cube and Bulgy, nothing else", not any(x in n for x in ("Group", "Cube", "Bulgy")) and "Sphere" in n)
    print("OM41 after delete", n, flush=True)
    print("OM41", "PASS" if all(res) else "FAILED", flush=True)
N = lambda k: [lambda: None] * k
ui.PLAN += [setup, lambda: ui.select("Cube"), *N(1), hover_om, *N(1), key("C", oskey=True), *N(1), lambda: ui.select("Sphere"), hover_om, *N(1),
            key("V", oskey=True), *N(2), check_copy, lambda: ui.select("Group"), hover_om, *N(1), key("DEL"), *N(2), check_delete,
            done, lambda: bpy.ops.wm.quit_blender()]
