# Headless test of Layers: every switch does its job on Blender's side and gives back exactly what the user had,
# Solo hides what is on no soloed layer, nested layers and Ctrl-click, delete and merge, presets, the Manager switch in
# the Object Manager's rows, a variation keeping its own switches (and a renamed layer keeping them), save + reopen.
#   BLENDER_USER_CONFIG=<scratch> B4D_OUT=<scratch> Blender -b --factory-startup --python tools/tests/layers_engine.py
import json
import os
import sys

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from blenda4d import managers as M, material_tag, menus, render_settings, variations as V, layers as L  # noqa: E402

FAIL = []
OUT = os.environ.get("B4D_OUT", "/tmp")


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAIL.append(what)


def tick():
    bpy.context.view_layer.update()
    L.apply(bpy.context.scene)
    V.sweep()


def setup():
    menus.register()
    M.register()
    material_tag.register()
    render_settings.register()
    V.register()
    L.register()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)
    sc = bpy.context.scene

    def mesh(n):
        o = bpy.data.objects.new(n, bpy.data.meshes.new(n))
        sc.collection.objects.link(o)
        return o
    cube, sphere, ball = mesh("Cube"), mesh("Sphere"), mesh("Ball")
    ball.parent = cube
    cube.location.x = 0
    cube.keyframe_insert("location", index=0, frame=1)
    cube.location.x = 10
    cube.keyframe_insert("location", index=0, frame=11)
    cube.keyframe_insert("location", index=1, frame=1)
    sc.frame_set(6)
    cube.constraints.new("COPY_ROTATION").name = "Follow"
    d = cube.driver_add("scale", 2)
    d.driver.expression = "1.0"
    cube.modifiers.new("Bend it", "SIMPLE_DEFORM")
    sphere.modifiers.new("Smooth", "SUBSURF")
    tick()
    return cube, sphere, ball


def main():
    cube, sphere, ball = setup()
    sc = bpy.context.scene
    a = L.new(sc, "Props")
    b = L.new(sc, "Props")
    check(b.name == "Props.1", f"a second layer gets the next number ({b.name})")
    check(tuple(a.color) != tuple(b.color), "new layers get their own colour")
    ua, ub = a.uid, b.uid             # a layer is looked up again after the list changes (Blender moves the items)
    L.assign([cube], a.uid)
    tick()
    check(L.of(cube) == a and L.of(ball) is None, "an object's children keep their own layer")
    L.assign([cube], a.uid, kids=True)
    check(L.of(ball) == a, "with children (Ctrl/Cmd), they go on the layer too")
    L.assign([ball], 0)

    # View and Render, keeping the user's own dots
    M.set_vis(sphere, "hide_viewport", 2)              # the user hid the sphere
    a.view = False
    tick()
    check(cube.hide_viewport and not ball.hide_viewport, "View off hides the layer's object, not its child")
    a.view = True
    tick()
    check(not cube.hide_viewport and sphere.hide_viewport, "View on shows it again; the user's own hidden dot stays")
    a.render = False
    tick()
    check(cube.hide_render, "Render off keeps it out of renders")
    a.render = True
    tick()
    check(not cube.hide_render, "Render on puts it back")

    # Locked
    cube.hide_select = False
    a.locked = True
    tick()
    check(cube.hide_select, "Locked: the object cannot be selected")
    a.locked = False
    tick()
    check(not cube.hide_select, "Unlocked: selectable again")

    # Animation, a curve the user muted stays muted
    bag = L._bag(cube)
    fy = bag.fcurves.find("location", index=1)
    fy.mute = True
    a.animation = False
    tick()
    fx = bag.fcurves.find("location", index=0)
    check(fx.mute, "Animation off mutes the object's keys")
    cube.location.x = 3.0
    sc.frame_set(9)
    check(abs(cube.location.x - 3.0) < 1e-4, "with Animation off the object keeps its place on another frame")
    a.animation = True
    tick()
    check(not fx.mute and fy.mute, "Animation on plays again; the curve the user muted stays muted")

    # Expressions
    a.expressions = False
    tick()
    drv = cube.animation_data.drivers.find("scale", index=2)
    check(not cube.constraints["Follow"].enabled and drv.mute, "Expressions off: constraints and drivers stop")
    a.expressions = True
    tick()
    check(cube.constraints["Follow"].enabled and not drv.mute, "Expressions on: they work again")

    # Deformers (on the deformed object)
    a.deformers = False
    tick()
    check(not cube.modifiers["Bend it"].show_viewport, "Deformers off: what bends the object stops")
    a.deformers = True
    tick()
    check(cube.modifiers["Bend it"].show_viewport, "Deformers on: it bends again")

    # Generators on a plain object
    L.assign([sphere], b.uid)
    b.generators = False
    tick()
    check(not sphere.modifiers["Smooth"].show_viewport and sphere.type == "MESH",
          "Generators off: the plain object's Subdivision stops, the object stays")
    b.generators = True
    tick()
    check(sphere.modifiers["Smooth"].show_viewport, "Generators on: it subdivides again")

    # Manager: the Object Manager's rows
    class C:
        scene = sc
        window_manager = bpy.context.window_manager
    a.manager = False
    tick()
    names = [o.name for o, _d in M.visible_rows(C)]
    check("Cube" not in names and "Ball" in names, f"Manager off: the object leaves the Object Manager, its child stays ({names})")
    a.manager = True

    # Solo
    M.set_vis(sphere, "hide_viewport", 0)
    a.solo = True
    tick()
    check(not cube.hide_viewport and sphere.hide_viewport and ball.hide_viewport,
          "Solo: what is not on a soloed layer is hidden, objects on no layer too")
    a.solo = False
    tick()
    check(not sphere.hide_viewport and not ball.hide_viewport, "Solo off shows everything again")

    # nested layers and Ctrl-click
    c = L.new(sc, "Inner")
    L.reparent(sc, [c.uid], a.uid)
    check(L.depth(sc, c) == 1 and [l.name for l, _d in L.tree(sc)][:2] == ["Props", "Inner"], "a layer goes under another")
    L.reparent(sc, [a.uid], c.uid)
    check(a.parent == 0, "a layer never goes under its own child")
    L.set_switch(sc, a.uid, "view", False, branch=True)
    check(not a.view and not c.view, "Ctrl/Cmd-click sets the layers under it too")
    L.set_switch(sc, a.uid, "view", True, branch=True)

    # Variations keep a layer's switches; a renamed layer keeps them
    tick()
    V.ensure(sc)
    var = V.find(sc, V.new(sc, name="Night"))
    added = V.add_changes(sc, var.uid, L.switch_paths(sc, [a]))
    check(added == 11, f"a variation takes the layer's colour and ten switches ({added})")
    V.activate(sc, var.uid)
    a.view = False
    V.capture(sc)
    tick()
    V.activate(sc, V.DEFAULT)
    tick()
    check(a.view and not cube.hide_viewport, "Default shows the layer's own switch")
    a.name = "Hero"
    V.activate(sc, var.uid)
    tick()
    check(not a.view and cube.hide_viewport, "the variation shows its own switch (after the layer was renamed)")
    V.activate(sc, V.DEFAULT)
    tick()
    check(a.view and not cube.hide_viewport, "and Default shows the scene's again")
    keys = [k for k in V.changes(var) if "b4d_layers" in k]
    label = V.describe(keys[0])[1] if keys else ""
    check(label.startswith("Hero › "), f"the change list names the layer and its switch ({label})")
    check(V.value_text("b4d_layer", a.uid) == "Hero", "an item's layer shows as the layer's name, not its number")

    # presets, merge, delete
    path = os.path.join(OUT, "layers_preset.json")
    with open(path, "w") as f:
        json.dump(L.preset_dump(sc), f)
    before = len(L.items(sc))
    with open(path) as f:
        L.preset_merge(sc, json.load(f))
    check(len(L.items(sc)) == 2 * before, "Merge Layers Preset adds the saved layers")
    L.delete(sc, [l.uid for l in list(L.items(sc))[before:]])
    check(len(L.items(sc)) == before, "Delete removes layers")
    m = L.merge(sc, [ua, ub])
    check(L.of(cube) == m and L.of(sphere) == m and m.name == "Hero", "Merge Layers puts both layers' objects on one")
    check([l.name for l in L.items(sc) if l.uid in L.unused(sc)] == ["Inner"], "Delete Unused Layers finds the empty one")

    # save + reopen
    file = os.path.join(OUT, "layers_test.blend")
    m.view = False
    tick()
    bpy.ops.wm.save_as_mainfile(filepath=file)
    bpy.ops.wm.open_mainfile(filepath=file)
    sc = bpy.context.scene
    L._on_load()
    cube = bpy.data.objects["Cube"]
    check(len(sc.b4d_layers) >= 1 and L.of(cube).name == "Hero" and cube.hide_viewport,
          "the layers, the object's layer and the switch survive saving and reopening")
    L.of(cube).view = True
    tick()
    check(not cube.hide_viewport, "after reopening, View on shows the object")


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    FAIL.append("exception")
print("RESULT", "PASS" if not FAIL else f"FAIL {FAIL}", flush=True)
