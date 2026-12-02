# Headless test of Variations with animation and whole items: editing keys a variation inherits gives it its own copy
# (Default's keys are put back), keys made in a variation are its own, a child inherits its parent's keys, right-click
# on a keyed setting copies the keys, removing that change plays the inherited keys again, whole objects and
# materials are added and removed at once, and everything survives save + reopen.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> Blender -b --factory-startup --python tools/tests/variations_anim_engine.py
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
    V.sweep()


def fcurve(act, path, index=0):
    for _slot, bag in V._bags(act):
        for fc in bag.fcurves:
            if fc.data_path == path and fc.array_index == index:
                return fc
    return None


def key_value(act, path, i, index=0):
    fc = fcurve(act, path, index)
    return fc.keyframe_points[i].co[1] if fc is not None else None


def at(sc, frame):
    sc.frame_set(frame)
    bpy.context.view_layer.update()


def main():
    menus.register(); managers.register(); material_tag.register(); render_settings.register(); V.register()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)
    sc = bpy.context.scene
    sc.frame_start, sc.frame_end = 1, 20
    cube = bpy.data.objects.new("Cube", bpy.data.meshes.new("Cube"))
    sc.collection.objects.link(cube)
    lamp = bpy.data.objects.new("Lamp", bpy.data.lights.new("Lamp", "POINT"))
    lamp.data.energy = 100.0
    sc.collection.objects.link(lamp)
    red = bpy.data.materials.new("Red"); red.use_nodes = True
    cube.data.materials.append(red)
    for f, x in ((1, 0.0), (10, 10.0)):                 # Default's keys: x goes 0 -> 10
        cube.location.x = x
        cube.keyframe_insert("location", index=0, frame=f)
    orig = cube.animation_data.action
    at(sc, 10)
    tick()

    # A: editing keys it only inherits gives it its own copy; Default's keys are put back
    a = V.new(sc, name="Fast")
    V.activate(sc, a)
    fc = fcurve(orig, "location")
    fc.keyframe_points[1].co[1] = 20.0
    fc.update()
    tick()
    own = V.action_of(cube)
    check(own is not None and own != orig, "editing inherited keys in a variation gives it its own copy")
    check(key_value(orig, "location", 1) == 10.0, "Default's keys are put back as they were")
    check(own is not None and key_value(own, "location", 1) == 20.0, "the copy has the edit")
    check(any(V.split_key(k)[1] == V.ANIM for k in V.changes(V.find(sc, a))), "the variation lists its Animation")
    at(sc, 10)
    check(abs(cube.location.x - 20.0) < 1e-4, "in the variation the cube plays its own keys (x 20 at frame 10)")

    # keys made in a variation on an item without keys are its own; Default keeps its value
    lamp.data.energy = 500.0
    lamp.data.keyframe_insert("energy", frame=1)
    tick()
    check(V.action_of(lamp.data) is not None, "keying the light in the variation gives it keys")
    V.activate(sc, V.DEFAULT)
    at(sc, 10)
    check(V.action_of(cube) == orig and abs(cube.location.x - 10.0) < 1e-4, "Default plays Default's keys (x 10)")
    check(V.action_of(lamp.data) is None and abs(lamp.data.energy - 100.0) < 1e-4,
          "Default has no light keys and its own energy (100)")
    V.activate(sc, a)
    at(sc, 10)
    check(abs(cube.location.x - 20.0) < 1e-4 and abs(lamp.data.energy - 500.0) < 1e-4,
          "back in the variation: its keys again")

    # a child inherits its parent's keys; editing them in the child gives the child its own copy
    c = V.new(sc, parent=a, name="Faster")
    V.activate(sc, c)
    check(V.action_of(cube) == own, "a child plays its parent's keys")
    fc = fcurve(own, "location")
    fc.keyframe_points[1].co[1] = 30.0
    fc.update()
    tick()
    check(V.action_of(cube) not in (own, orig) and key_value(own, "location", 1) == 20.0,
          "editing them in the child: the child's own copy, the parent's put back")
    V.activate(sc, a)
    at(sc, 10)
    check(abs(cube.location.x - 20.0) < 1e-4, "the parent still plays 20")

    # a sibling of A inherits Default's keys
    b = V.new(sc, name="Other")
    V.activate(sc, b)
    at(sc, 10)
    check(V.action_of(cube) == orig and abs(cube.location.x - 10.0) < 1e-4, "another variation plays Default's keys")

    # in Default, editing keys reaches every variation without its own
    V.activate(sc, V.DEFAULT)
    fc = fcurve(orig, "location")
    fc.keyframe_points[1].co[1] = 12.0
    fc.update()
    tick()
    V.activate(sc, b)
    at(sc, 10)
    check(abs(cube.location.x - 12.0) < 1e-4, "a Default key edit shows in a variation that inherits it")
    V.activate(sc, a)
    at(sc, 10)
    check(abs(cube.location.x - 20.0) < 1e-4, "and not in one with its own keys")

    # right-click Add to Variation on a keyed setting copies the keys; Remove plays the inherited keys again
    n_actions = len(bpy.data.actions)
    V.activate(sc, b)
    check(V.add_change(sc, b, cube, "location"), "Add to Variation on a keyed setting works")
    mine = V.action_of(cube)
    check(mine not in (orig, None) and len(bpy.data.actions) == n_actions + 1, "it gives the variation a copy of the keys")
    V.remove_change(sc, b, [V.make_key(cube, V.ANIM)])
    check(V.action_of(cube) == orig, "removing it plays Default's keys again")
    check(len(bpy.data.actions) == n_actions, "and the unused copy is deleted")

    # whole objects and materials
    added = V.add_changes(sc, b, V.element_paths(lamp) + V.element_paths(red))
    keys = V.changes(V.find(sc, b))
    paths = {V.split_key(k)[1] for k in keys}
    refs = {V.split_key(k)[0] for k in keys}
    check(added > 10 and "location" in paths and "energy" in paths, f"adding the whole lamp keeps its settings ({added})")
    check(V.ref_of(red) in refs, "adding the whole material keeps its settings")
    lamp.data.energy = 777.0
    tick()
    V.activate(sc, V.DEFAULT)
    check(abs(lamp.data.energy - 100.0) < 1e-4, "an added setting changes per variation")
    V.activate(sc, b)
    V.remove_change(sc, b, V.keys_of_items(sc, b, [lamp, red]))
    check(not V.changes(V.find(sc, b)), "Remove from Variation takes the whole items out")

    # save, reopen
    V.activate(sc, a)
    path = os.path.join(OUT, "variations_anim.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    sc = bpy.context.scene
    cube, lamp = bpy.data.objects["Cube"], bpy.data.objects["Lamp"]
    V.activate(sc, V.DEFAULT)
    at(sc, 10)
    check(abs(cube.location.x - 12.0) < 1e-4, "after reopening, Default plays its keys")
    V.activate(sc, a)
    at(sc, 10)
    check(abs(cube.location.x - 20.0) < 1e-4 and abs(lamp.data.energy - 500.0) < 1e-4,
          "after reopening, the variation plays its own keys")

    # deleting a variation deletes the copies only it used
    before = len(bpy.data.actions)
    V.delete(sc, a)
    check(len(bpy.data.actions) < before and sc.b4d_var_active == V.DEFAULT, "deleting a variation deletes its copies")
    at(sc, 10)
    check(abs(cube.location.x - 12.0) < 1e-4, "and Default plays its keys")
    check(not [x.name for x in bpy.data.actions if x.get("b4d_var_for") in (a, c)], "no copy of the deleted variations is left")
    check(not [x.name for x in bpy.data.actions if x.get("b4d_var_kept")], "Default's keys are no longer held for variations")
    print("VARIATIONS ANIM ENGINE", "FAILED: %d %s" % (len(FAIL), FAIL) if FAIL else "ALL OK", flush=True)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    FAIL.append("exception")
    print("VARIATIONS ANIM ENGINE FAILED: exception", flush=True)
