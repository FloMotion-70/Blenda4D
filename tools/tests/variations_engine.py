# Headless test of Variations: changes recorded per variation (position, visibility dots, Enabled, materials, a light,
# a material's colour, camera, render setting), a child variation inherits and overrides, switching to Default puts
# everything back, removing a change, deleting a variation, and save + reopen.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> Blender -b --factory-startup --python tools/tests/variations_engine.py
import os
import sys

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from blenda4d import managers, material_tag, menus, render_settings, variations as V  # noqa: E402

FAIL = []
OUT = os.environ.get("B4D_OUT", "/tmp")


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAIL.append(what)


def tick():
    bpy.context.view_layer.update()
    V.sweep()                       # what the timer does a moment after an edit in the app


def setup():
    menus.register()
    managers.register()
    material_tag.register()
    render_settings.register()
    V.register()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)
    sc = bpy.context.scene
    red, green = bpy.data.materials.new("Red"), bpy.data.materials.new("Green")
    for m, c in ((red, (1, 0, 0, 1)), (green, (0, 1, 0, 1))):
        m.use_nodes = True
        next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = c
    cube = bpy.data.objects.new("Cube", bpy.data.meshes.new("Cube"))
    cube.data.materials.append(red)
    sc.collection.objects.link(cube)
    lamp = bpy.data.objects.new("Lamp", bpy.data.lights.new("Lamp", "POINT"))
    lamp.data.energy = 100.0
    sc.collection.objects.link(lamp)
    cams = []
    for n in ("Cam A", "Cam B"):
        c = bpy.data.objects.new(n, bpy.data.cameras.new(n))
        sc.collection.objects.link(c)
        cams.append(c)
    sc.camera = cams[0]
    render_settings.ensure(sc)
    r = sc.b4d_rsets.add()
    r.name = "Preview"
    r.values = sc.b4d_rsets[0].values
    material_tag.ensure(cube)
    tick()
    return sc, cube, lamp, cams, red, green


def main():
    sc, cube, lamp, cams, red, green = setup()
    V.ensure(sc)
    check(len(sc.b4d_variations) == 1 and sc.b4d_variations[0].name == "Default", "Default made first")

    a = V.new(sc)
    check(sc.b4d_var_active == a and len(sc.b4d_variations) == 2, "New makes a variation and switches to it")
    tick()
    cube.location = (1.0, 2.0, 3.0); tick()
    managers.set_vis(cube, "hide_viewport", 2); tick()
    cube.b4d_enabled = False; tick()
    cube.material_slots[0].material = green; tick()
    cube.b4d_mat_tags[0].offset_u = 25.0; tick()
    lamp.data.energy = 500.0; tick()
    red.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.1; tick()
    sc.camera = cams[1]; tick()
    sc.b4d_rs_index = 1; tick()
    va = V.find(sc, a)
    ch = V.changes(va)
    paths = sorted(V.split_key(k)[1] for k in ch)
    print("A changes:", paths, flush=True)
    for want in ("location", "b4d_vis_editor", "b4d_enabled", V.TAGS, "energy"):
        check(want in paths, f"recorded {want}")
    check(any("Roughness" in V.describe(k)[1] or "inputs[" in V.split_key(k)[1] for k in ch), "recorded a material's node value")
    check(va.camera == cams[1], "recorded the camera")
    check(va.render == "Preview", "recorded the render setting")

    b = V.new(sc, parent=a)
    check(V.find(sc, b).parent == a, "child variation hangs under A")
    check(tuple(cube.location) == (1.0, 2.0, 3.0) and lamp.data.energy == 500.0, "child shows its parent's changes")
    check(sc.camera == cams[1], "child uses its parent's camera")
    tick()
    lamp.data.energy = 900.0; tick()
    check(list(V.changes(V.find(sc, b))) and V.find(sc, b).camera is None, "child keeps only its own change")

    V.activate(sc, V.DEFAULT)
    check(tuple(cube.location) == (0.0, 0.0, 0.0), "Default: position back")
    check(not cube.hide_viewport and managers.vis_state(cube, "hide_viewport") == 0, "Default: visibility dot back")
    check(cube.b4d_enabled, "Default: Enabled back")
    check(cube.material_slots[0].material == red, "Default: material back")
    check(abs(cube.b4d_mat_tags[0].offset_u) < 1e-6, "Default: tag setting back")
    check(lamp.data.energy == 100.0, "Default: light back")
    check(abs(red.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value - 0.5) < 1e-6, "Default: material value back")
    check(sc.camera == cams[0], "Default: camera back")
    check(sc.b4d_rs_loaded == 0, "Default: render setting back")

    V.activate(sc, b)
    check(lamp.data.energy == 900.0 and tuple(cube.location) == (1.0, 2.0, 3.0), "child again: own and inherited")
    V.activate(sc, a)
    check(lamp.data.energy == 500.0, "A: its own light value")

    key = V.make_key(cube, "location")
    V.remove_change(sc, a, [key])
    check(tuple(cube.location) == (0.0, 0.0, 0.0), "removing a change shows the parent's value")

    # an edit in Default is kept for every variation that does not change it
    V.activate(sc, V.DEFAULT)
    cube.location = (0.0, 0.0, 5.0); tick()
    V.activate(sc, a)
    check(tuple(cube.location) == (0.0, 0.0, 5.0), "Default's edit shows in A")

    # right-click Add to Variation with Record Changes off
    sc.b4d_var_record = False
    check(V.add_change(sc, a, cube, "b4d_scale"), "Add to Variation from the Attribute Manager's Scale field")
    cube.scale = (2.0, 2.0, 2.0); tick()
    V.activate(sc, V.DEFAULT)
    check(tuple(cube.scale) == (1.0, 1.0, 1.0), "added change is per variation")
    V.activate(sc, a)
    check(tuple(cube.scale) == (2.0, 2.0, 2.0), "added change keeps the variation's value")
    sc.b4d_var_record = True

    path = os.path.join(OUT, "variations_engine.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    sc = bpy.context.scene
    cube, lamp = bpy.data.objects["Cube"], bpy.data.objects["Lamp"]
    print("NAMES", [(v.name, v.uid, v.parent) for v in sc.b4d_variations], flush=True)
    check([v.name for v in sc.b4d_variations] == ["Default", "Variation", "Variation.1"], "saved with the .blend, tree order kept")
    check(sc.b4d_var_active == a and lamp.data.energy == 500.0, "reopens in the active variation")
    V.activate(sc, V.DEFAULT)
    check(lamp.data.energy == 100.0 and tuple(cube.scale) == (1.0, 1.0, 1.0), "after reopening, Default restores")
    V.activate(sc, b)
    check(lamp.data.energy == 900.0, "after reopening, the child switches")

    # moving: a third variation under A, then up, down and out
    c = V.new(sc, parent=a, name="Third")
    names = lambda: [v.name for v in sc.b4d_variations]
    check(names() == ["Default", "Variation", "Variation.1", "Third"], "Third sits under A after its sibling")
    V.move(sc, c, -1)
    check(names() == ["Default", "Variation", "Third", "Variation.1"], "Move Up swaps with the sibling above")
    V.move(sc, c, 1)
    check(names() == ["Default", "Variation", "Variation.1", "Third"], "Move Down swaps back")
    V.move(sc, c, 0)
    check(V.find(sc, c).parent == V.DEFAULT and names()[-1] == "Third", "Move Out puts it under Default, after A's branch")
    check(sc.b4d_var_active == c and lamp.data.energy == 100.0, "moved out of A, it no longer shows A's light")
    # Record only some kinds of edits
    sc.b4d_var_what = {"TRANSFORM"}
    cube.location = (7.0, 0.0, 0.0); tick()
    lamp.data.energy = 321.0; tick()
    own = {V.split_key(k)[1] for k in V.changes(V.find(sc, c))}
    check("location" in own and "energy" not in own, "Record set to Position only keeps the move, not the light")
    sc.b4d_var_what = {w[0] for w in V.WHAT}
    V.delete(sc, c)
    V.delete(sc, a)
    check(len(sc.b4d_variations) == 1 and sc.b4d_var_active == V.DEFAULT, "deleting A removes its child and goes to Default")
    check(sc.camera.name == "Cam A", "deleting puts Default's camera back")
    check(abs(lamp.data.energy - 321.0) < 1e-6, "an unrecorded edit stays in the scene")
    check(V.base(sc) == {}, "Default's copies are dropped when nothing changes them")

    print("VARIATIONS ENGINE", "FAILED: %d" % len(FAIL) if FAIL else "ALL OK", flush=True)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    FAIL.append("exception")
    print("VARIATIONS ENGINE FAILED: exception", flush=True)
