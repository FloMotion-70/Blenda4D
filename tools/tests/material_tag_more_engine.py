# Headless test of the Tag page's Side, Repetitions and Use UVW for Bump: each changes a small render for its own object
# only, zeros change nothing, and a material tagged by 0.1.58 moves onto the new mapping group with its links.
#   BLENDER_USER_CONFIG=<scratch> Blender -b --factory-startup --python tools/tests/material_tag_more_engine.py
import os
import sys

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from blenda4d import kinds, managers, material_tag, menus  # noqa: E402

FAIL = []
OUT = os.environ.get("B4D_OUT", "/tmp")


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAIL.append(what)


def setup():
    menus.register()
    managers.register()
    bpy.utils.register_class(kinds.BLENDA4D_OT_add_kind)
    material_tag.register()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)
    img = bpy.data.images.new("Grid", 64, 64)
    img.generated_type = "COLOR_GRID"
    mat = bpy.data.materials.new("Rock")
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        if n.type != "OUTPUT_MATERIAL":
            nt.nodes.remove(n)
    out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    em = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(tex.outputs["Color"], em.inputs["Color"])
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    # a second image used only as a bump map, shown as the emission strength through a Bump node's normal
    btex = nt.nodes.new("ShaderNodeTexChecker")
    btex.inputs["Scale"].default_value = 3.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 1.0
    nt.links.new(btex.outputs["Fac"], bump.inputs["Height"])
    dot = nt.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    dot.inputs[1].default_value = (0.6, 0.0, 0.8)
    nt.links.new(bump.outputs["Normal"], dot.inputs[0])
    nt.links.new(dot.outputs["Value"], em.inputs["Strength"])
    obs = []
    for name in ("A", "B"):
        bpy.ops.mesh.primitive_plane_add(size=2)
        ob = bpy.context.object
        ob.name = name
        ob.data.materials.append(mat)
        obs.append(ob)
    cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 2.2
    bpy.context.scene.collection.objects.link(cam)
    sc = bpy.context.scene
    sc.camera = cam
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 8
    sc.cycles.use_denoising = False
    sc.cycles.seed = 1
    sc.render.resolution_x = sc.render.resolution_y = 48
    sc.render.film_transparent = True
    return obs[0], obs[1], mat, tex, btex, cam


def render(ob):
    for o in bpy.data.objects:
        if o.type == "MESH":
            o.hide_render = o != ob
    sc = bpy.context.scene
    sc.render.filepath = os.path.join(OUT, "mt_more.png")
    bpy.ops.render.render(write_still=True)
    im = bpy.data.images.load(sc.render.filepath, check_existing=False)
    px = list(im.pixels)
    bpy.data.images.remove(im)
    return px


def alpha(px):
    return sum(px[3::4]) / max(len(px) // 4, 1)


def diff(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / max(len(a), 1)


def main():
    a, b, mat, tex, btex, cam = setup()
    cam.location, cam.rotation_euler = (0, 0, 5), (0, 0, 0)         # looking at the planes' front
    base_a, base_b = render(a), render(b)
    bpy.ops.blenda4d.mat_tag_pick(name="A", slot=0)
    t = a.b4d_mat_tags[0]

    # Side
    t.side = "FRONT"
    check(any(n.get(material_tag.MARK) == "side" for n in mat.node_tree.nodes), "Side adds the Tag Side nodes")
    check(diff(render(a), base_a) < 1e-4, f"Side Front, seen from the front: unchanged (alpha {alpha(render(a)):.2f})")
    t.side = "BACK"
    check(alpha(render(a)) < 0.02, f"Side Back, seen from the front: the material is gone ({alpha(render(a)):.2f})")
    check(diff(render(b), base_b) < 1e-4, "B (Side Both) is unchanged")
    cam.location, cam.rotation_euler = (0, 0, -5), (3.14159265, 0, 0)  # now from behind
    check(alpha(render(a)) > 0.8, f"Side Back, seen from behind: shows ({alpha(render(a)):.2f})")
    t.side = "FRONT"
    check(alpha(render(a)) < 0.02, f"Side Front, seen from behind: gone ({alpha(render(a)):.2f})")
    t.side = "BOTH"
    check(alpha(render(a)) > 0.8, "Side Both, seen from behind: shows")
    cam.location, cam.rotation_euler = (0, 0, 5), (0, 0, 0)

    # Repetitions
    t.length_u = t.length_v = 25.0                                  # four copies each way
    r_tiled = render(a)
    t.repetitions_u = 1
    check(any(n.get(material_tag.MARK) == "mask" for n in mat.node_tree.nodes), "Repetitions adds the tile-limit nodes")
    r_rep = render(a)
    check(diff(r_rep, r_tiled) > 0.01, f"Repetitions U 1 changes the render ({diff(r_rep, r_tiled):.4f})")
    t.repetitions_v = 2
    check(diff(render(a), r_rep) > 0.005, "Repetitions V 2 changes it again")
    t.repetitions_u = t.repetitions_v = 0
    check(diff(render(a), r_tiled) < 1e-4, "Repetitions 0: no limit, same as before")
    check(diff(render(b), base_b) < 1e-4, "B is unchanged by A's repetitions")

    # Use UVW for Bump
    bmap = material_tag._map_of(btex)
    cmap = material_tag._map_of(tex)
    check(bmap is not None and bmap.inputs["Is Bump"].default_value == 1.0, "the bump texture's mapping is marked as bump")
    check(cmap is not None and cmap.inputs["Is Bump"].default_value == 0.0, "the colour texture's mapping is not")
    r_on = render(a)
    t.use_uvw_for_bump = False
    r_off = render(a)
    check(diff(r_off, r_on) > 5e-4, f"Use UVW for Bump off changes the bump ({diff(r_off, r_on):.4f})")
    check(diff(r_off, base_a) > 0.01 and diff(render(b), base_b) < 1e-4, "the colour still follows the tag; B unchanged")
    t.use_uvw_for_bump = True
    check(diff(render(a), r_on) < 1e-4, "Use UVW for Bump on again: as before")
    t.length_u = t.length_v = 100.0
    t.use_uvw_for_bump = True
    check(diff(render(a), base_a) < 1e-4, "all back to defaults: the render is as at the start")

    # a material tagged by 0.1.58 moves onto the new group
    g = bpy.data.node_groups[material_tag.MAP_GROUP]
    old = bpy.data.node_groups.new("old", "ShaderNodeTree")
    for s in g.interface.items_tree:
        if s.item_type == "SOCKET" and s.name not in ("Extra", "Is Bump"):
            old.interface.new_socket(s.name, in_out=s.in_out, socket_type=s.socket_type)
    cmap.node_tree = old
    old.name = material_tag.MAP_GROUP
    g.name = "spare"
    t.length_u = 50.0
    cmap = material_tag._map_of(tex)
    check(cmap.node_tree.name == material_tag.MAP_GROUP and "Extra" in cmap.inputs and cmap.inputs["Extra"].links,
          "an older mapping node is moved onto the new group with Extra linked")
    check(tex.inputs["Vector"].links and tex.inputs["Vector"].links[0].from_node == cmap, "and still feeds its texture")
    check(diff(render(a), base_a) > 0.01, "and Length still changes the render")

    print("B4D FAIL" if FAIL else "B4D PASS", len(FAIL), FAIL, flush=True)


main()
