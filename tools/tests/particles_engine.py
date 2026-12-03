# Headless test of the particles module: the first emitter makes and links a Particle Group, stages run in Object
# Manager order, particles carry their data, forces and mappers change it, and the timings at 100k and 1M particles.
#   BLENDER_USER_CONFIG=<scratch> Blender -b --factory-startup --python tools/tests/particles_engine.py
import os
import sys
import time

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from blenda4d import bars, kinds, managers, menus, particles  # noqa: E402

FAIL = []
OUT = os.environ.get("B4D_OUT", "/tmp")


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAIL.append(what)


def setup():
    menus.register()
    bars.register()
    managers.register()
    bpy.utils.register_class(kinds.BLENDA4D_OT_add_kind)
    particles.register()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)
    sc = bpy.context.scene
    sc.render.fps = 30
    sc.frame_start, sc.frame_end = 0, 250


def make(kind):
    before = set(bpy.data.objects)
    bpy.ops.blenda4d.add_kind(kind=kind)
    return [o for o in bpy.data.objects if o not in before]


class Snap:
    """The group's particles copied out of the evaluated geometry (which is freed once read)."""
    def __init__(self, pc):
        self.n = len(pc.points) if pc is not None else 0
        self.data = {}
        if pc is not None:
            for a in pc.attributes:
                field = "vector" if a.data_type == "FLOAT_VECTOR" else "color" if a.data_type == "FLOAT_COLOR" else "value"
                try:
                    self.data[a.name] = [tuple(getattr(d, field)) if field != "value" or a.data_type in ("QUATERNION", "FLOAT4X4")
                                         else d.value for d in a.data]          # (copied: the geometry is freed)
                except AttributeError:
                    pass

    @property
    def points(self):
        return range(self.n)


def cloud(group):
    dg = bpy.context.evaluated_depsgraph_get()
    geo = group.evaluated_get(dg).evaluated_geometry()
    return Snap(geo.pointcloud)


def play_to(frame, start=0):
    """Step frame by frame from the start, as playback does (a simulation only advances one frame at a time)."""
    sc = bpy.context.scene
    times = []
    for f in range(start, frame + 1):
        t = time.perf_counter()
        sc.frame_set(f)
        bpy.context.evaluated_depsgraph_get()
        times.append(time.perf_counter() - t)
    return times


def attr(pc, name):
    return pc.data.get(name)


def test_basic():
    sc = bpy.context.scene
    new = make("pt_emitter")
    em = next(o for o in new if o.get("b4d_type") == "pt_emitter")
    grp = next((o for o in new if o.get("b4d_type") == "pt_group"), None)
    check(grp is not None, "the first emitter makes a Particle Group")
    check(em.b4d_pe_group == grp, "and is linked to it")
    new2 = make("pt_emitter")
    em2 = next(o for o in new2 if o.get("b4d_type") == "pt_emitter")
    check(not any(o.get("b4d_type") == "pt_group" for o in new2) and em2.b4d_pe_group == grp, "a second emitter joins the same group")
    bpy.data.objects.remove(em2)
    grp.b4d_pg_draw = "RADIUS"                          # (Dots sets a small viewport radius; this checks the data)
    em.b4d_pe_rate = 300.0
    em.b4d_pe_life = 20.0
    particles.sync(sc)
    play_to(10)
    pc = cloud(grp)
    n = pc.n
    check(90 <= n <= 110, f"Constant 300 per second at 30 fps: about 100 after 10 frames ({n})")
    for name in ("velocity", "Color", "radius", "age", "lifetime", "id"):
        check(name in pc.data, f"particles carry {name}")
    ids = attr(pc, "id")
    check(ids is not None and len(set(ids)) == len(ids), "every particle has its own id")
    vel = attr(pc, "velocity")
    check(vel and all(abs(v[1] - 1.0) < 1e-3 and abs(v[0]) < 1e-3 for v in vel), "they leave along the emitter's axis at 100 cm/s")
    rad = attr(pc, "radius")
    check(rad and all(abs(r - 0.01) < 1e-5 for r in rad), "radius 1 cm")
    play_to(40, 11)
    pc = cloud(grp)
    ages = attr(pc, "age")
    check(ages and max(ages) <= 20 / 30 + 1e-4, f"no particle outlives 20 frames (oldest {max(ages) * 30:.1f} frames)")
    return em, grp


def test_stages(em, grp):
    sc = bpy.context.scene
    em.b4d_pe_speed_var = 50.0
    grav = next(o for o in make("pt_gravity") if o.get("b4d_type") == "pt_gravity")
    particles.sync(sc)
    play_to(15)
    vel = attr(cloud(grp), "velocity")
    check(vel and min(v[2] for v in vel) < -1.0, "Gravity pulls them down")
    speeds = [v[1] for v in vel]
    check(min(speeds) >= 0.75 - 1e-3 and max(speeds) <= 1.25 + 1e-3 and max(speeds) - min(speeds) > 0.3,
          f"Speed 100 with Variance 50 spreads 75 to 125 cm/s ({min(speeds) * 100:.0f} to {max(speeds) * 100:.0f})")
    grav.hide_viewport = True
    particles.sync(sc)
    check(all(k != "pt_gravity" for k, _o in particles.stages_of(grp, sc)), "a hidden force is left out")
    grav.hide_viewport = False
    # scoping: a force under another group does not act on this one
    other = particles.make_group(bpy.context)
    managers.place([grav], other, scene=sc)
    particles.sync(sc)
    check(all(o != grav for _k, o in particles.stages_of(grp, sc)), "Gravity under another group leaves this one alone")
    check(any(o == grav for _k, o in particles.stages_of(other, sc)), "and acts on its own group")
    managers.place([grav], None, scene=sc)
    bpy.data.objects.remove(other)
    # Color Mapper: Age %, gradient from the left end at birth
    cm = next(o for o in make("pt_colormapper") if o.get("b4d_type") == "pt_colormapper")
    managers.place([cm], None, scene=sc)                  # last: below the emitter
    particles.sync(sc)
    play_to(25)
    pc = cloud(grp)
    cols, ages = attr(pc, "Color"), attr(pc, "age")
    young = [c for c, a in zip(cols, ages) if a < 0.05]
    old = [c for c, a in zip(cols, ages) if a > 0.5]
    check(young and old and young[0][0] > old[0][0] + 0.2, "Color Mapper colours by age (young yellow, old purple)")
    order = [k for k, _o in particles.stages_of(grp, sc)]
    check(order.index("pt_emitter") < order.index("pt_colormapper"), f"stages run in Object Manager order {order}")
    tb = next(o for o in make("pt_turbulence") if o.get("b4d_type") == "pt_turbulence")
    fr = next(o for o in make("pt_friction") if o.get("b4d_type") == "pt_friction")
    particles.sync(sc)
    play_to(20)
    check(len(cloud(grp).points) > 0, "Turbulence and Friction build and run")
    for o in (grav, cm, tb, fr):
        bpy.data.objects.remove(o)
    em.b4d_pe_speed_var = 0.0
    particles.sync(sc)


def timing(em, grp, alive, label):
    """Emit so that `alive` particles live at once (lifetime 50 frames), with Gravity and Turbulence on."""
    sc = bpy.context.scene
    grav = next(o for o in make("pt_gravity") if o.get("b4d_type") == "pt_gravity")
    tb = next(o for o in make("pt_turbulence") if o.get("b4d_type") == "pt_turbulence")
    em.b4d_pe_per = "FRAME"
    em.b4d_pe_rate = alive / 50.0
    em.b4d_pe_life = 50.0
    em.b4d_pe_shape = "SPHERE"
    particles.sync(sc)
    t = play_to(80)
    n = len(cloud(grp).points)
    steady = t[55:]
    ms = 1000 * sum(steady) / len(steady)
    print(f"TIMING {label}: {n:,} particles alive, {ms:.1f} ms per simulated frame (gravity + turbulence), "
          f"{1000 / ms:.0f} frames per second of simulation", flush=True)
    check(n >= alive * 0.95, f"{label}: about {alive:,} alive ({n:,})")
    for o in (grav, tb):
        bpy.data.objects.remove(o)
    return n, ms


def render(grp):
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 8
    sc.render.resolution_x, sc.render.resolution_y = 320, 240
    cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam"))
    sc.collection.objects.link(cam)
    cam.location = (0, -4, 1.5)
    cam.rotation_euler = (1.25, 0, 0)
    sc.camera = cam
    sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN"))
    sun.data.energy = 3.0
    sun.rotation_euler = (0.6, 0.3, 0.4)
    sc.collection.objects.link(sun)
    em = next(o for o in sc.objects if o.get("b4d_type") == "pt_emitter")
    em.b4d_pe_color_mode = "CONSTANT"
    em.b4d_pe_color = (1.0, 0.1, 0.1)
    particles.sync(sc)
    play_to(60)                                          # the simulation is cached as it plays; a render reads that cache
    path = os.path.join(OUT, "particles_cycles.png")
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path)
    px = list(img.pixels)
    bg = px[0] + px[1] + px[2]                          # a corner: the background
    lit = sum(1 for i in range(0, len(px), 4) if abs(px[i] + px[i + 1] + px[i + 2] - bg) > 0.15)
    check(lit > 200, f"Cycles renders the particles as spheres ({lit} lit pixels, {path})")
    red = sum(1 for i in range(0, len(px), 4) if px[i] > 2 * px[i + 1] + 0.02)
    check(red > lit * 0.3, f"in their own colour: red Color gives red spheres ({red} red pixels)")


def test_mappers(em, grp):
    """Data Mapper: Radius grows with age, Opacity fades, Luminance lights; Color Mapper into Luminance."""
    sc = bpy.context.scene
    em.b4d_pe_life = 30.0
    em.b4d_pe_pradius = 2.0
    dm = next(o for o in make("pt_datamapper") if o.get("b4d_type") == "pt_datamapper")
    check(dm.b4d_pm_target == "RADIUS" and (dm.b4d_pm_lower, dm.b4d_pm_upper) == (100.0, 300.0), "Data Mapper starts on Radius 100% to 300%")
    particles.sync(sc)
    play_to(25)
    pc = cloud(grp)
    ages, rad = attr(pc, "age"), attr(pc, "radius")
    young = [r for r, a in zip(rad, ages) if a < 0.05]
    old = [r for r, a in zip(rad, ages) if a > 0.75]
    check(young and old and abs(young[0] - 0.02) < 0.002 and old[0] > 0.045,
          f"Radius grows with age (newborn {young[0] * 100:.1f} cm, old {old[0] * 100:.1f} cm)")
    dm.b4d_pm_target = "OPACITY"
    particles.sync(sc)
    play_to(25)
    pc = cloud(grp)
    tr, ages = attr(pc, "transparency"), attr(pc, "age")
    check(tr and max(t for t, a in zip(tr, ages) if a > 0.75) > 0.7 and min(tr) >= 0.0, "Opacity fades them out with age")
    dm.b4d_pm_target = "SPEED"
    particles.sync(sc)
    play_to(25)
    pc = cloud(grp)
    sp = [(v[0] ** 2 + v[1] ** 2 + v[2] ** 2) ** 0.5 for v in attr(pc, "velocity")]
    ages = attr(pc, "age")
    check(min(s for s, a in zip(sp, ages) if a > 0.75) < 0.3, "Speed slows them to a stop with age")
    bpy.data.objects.remove(dm)
    cm = next(o for o in make("pt_colormapper") if o.get("b4d_type") == "pt_colormapper")
    cm.b4d_pm_into_lum = True
    cm.b4d_pm_lum = 4.0
    particles.sync(sc)
    play_to(25)
    lum = attr(cloud(grp), "luminance")
    check(lum and 0.5 < max(lum) <= 4.0 + 1e-3, f"Color Mapper into Luminance lights them (up to {max(lum):.2f})")
    bpy.data.objects.remove(cm)
    em.b4d_pe_pradius = 1.0
    em.b4d_pe_life = 20.0
    particles.sync(sc)


def test_mesh_emitter(grp):
    """Mesh Emitter: made with a mesh selected it emits from it; Surface spots lie on the faces and leave along the
    normal; Points sit on the vertices; Volume spots are inside."""
    sc = bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(0, 0, 3.0))
    plane = bpy.context.object
    new = make("pt_meshemitter")
    me = next(o for o in new if o.get("b4d_type") == "pt_meshemitter")
    check(me.b4d_pe_object == plane and me.b4d_pe_group == grp, "Mesh Emitter made with a plane selected emits from it")
    others = [o for k, o in particles.stages_of(grp, sc) if k == "pt_emitter"]
    for o in others:
        o.hide_viewport = True
    me.b4d_pe_rate = 300.0
    me.b4d_pe_life = 0.0
    particles.sync(sc)
    play_to(1)
    pc = cloud(grp)
    pos, vel = attr(pc, "position"), attr(pc, "velocity")
    check(pc.n >= 8 and all(abs(p[2] - 3.0) < 0.05 and abs(p[0]) <= 1.01 and abs(p[1]) <= 1.01 for p in pos),
          f"Surface: born on the plane ({pc.n})")
    check(all(v[2] > 0.99 and abs(v[0]) < 1e-3 for v in vel), "and leave along its normal at 100 cm/s")
    check("_n" not in pc.data, "the leaving direction is not kept on the particles")
    play_to(30)
    n = cloud(grp).n
    check(280 <= n <= 320, f"Rate 300 per second: about 300 after a second ({n})")
    me.b4d_pe_source = "POINTS"
    particles.sync(sc)
    play_to(1)
    pos = attr(cloud(grp), "position")
    check(pos and all(abs(abs(p[0]) - 1) < 1e-3 and abs(abs(p[1]) - 1) < 1e-3 for p in pos), "Points: born on the vertices")
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 3.0))
    cube = bpy.context.object
    me.b4d_pe_object = cube
    me.b4d_pe_source = "VOLUME"
    particles.sync(sc)
    play_to(1)
    pc = cloud(grp)
    pos = attr(pc, "position")
    check(pc.n >= 5 and all(max(abs(p[0]), abs(p[1]), abs(p[2] - 3.0)) <= 0.51 for p in pos), f"Volume: born inside the cube ({pc.n})")
    for o in (me, plane, cube):
        bpy.data.objects.remove(o)
    for o in others:
        o.hide_viewport = False
    particles.sync(sc)


def _only(grp, keep):
    sc = bpy.context.scene
    hidden = [o for k, o in particles.stages_of(grp, sc) if k in particles.EMITTERS and o != keep]
    for o in hidden:
        o.hide_viewport = True
    return hidden


def test_mesh_restriction(grp):
    """Mesh Emitter Restriction (a Polygon Selection) and Vertex Map limit where particles are born."""
    import bmesh  # noqa: F401
    sc = bpy.context.scene
    me_data = bpy.data.meshes.new("two quads")
    v = [(-2, -0.5, 3), (-1, -0.5, 3), (-1, 0.5, 3), (-2, 0.5, 3), (1, -0.5, 3), (2, -0.5, 3), (2, 0.5, 3), (1, 0.5, 3)]
    me_data.from_pydata(v, [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    a = me_data.attributes.new("left", "BOOLEAN", "FACE")
    a.data[0].value, a.data[1].value = True, False
    quads = bpy.data.objects.new("Quads", me_data)
    sc.collection.objects.link(quads)
    vg = quads.vertex_groups.new(name="rightmap")
    vg.add([4, 5, 6, 7], 1.0, "REPLACE")
    vg.add([0, 1, 2, 3], 0.0, "REPLACE")
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    quads.select_set(True)
    bpy.context.view_layer.objects.active = quads
    me = next(o for o in make("pt_meshemitter") if o.get("b4d_type") == "pt_meshemitter")
    hidden = _only(grp, me)
    me.b4d_pe_rate, me.b4d_pe_life = 300.0, 0.0
    check(particles._selections(me, bpy.context, "") == ["left"] and particles._maps(me, bpy.context, "") == ["rightmap"],
          "Restriction and Vertex Map offer the object's selections and vertex groups")
    me.b4d_pe_restrict = "left"
    particles.sync(sc)
    play_to(30)
    pc = cloud(grp)
    pos = attr(pc, "position")
    check(280 <= pc.n <= 320 and all(p[0] < -0.99 for p in pos), f"Restriction: all {pc.n} born on the selected face only")
    me.b4d_pe_restrict, me.b4d_pe_map = "", "rightmap"
    particles.sync(sc)
    play_to(30)
    pc = cloud(grp)
    pos = attr(pc, "position")
    check(280 <= pc.n <= 320 and all(p[0] > 0.99 for p in pos), f"Vertex Map: all {pc.n} born where the map is 1, the count kept")
    me.b4d_pe_source, me.b4d_pe_map, me.b4d_pe_restrict = "POINTS", "", "left"
    particles.sync(sc)
    play_to(5)
    pos = attr(cloud(grp), "position")
    check(pos and all(p[0] < -0.99 for p in pos), "Points with a Restriction: only the selected face's points")
    for o in (me, quads):
        bpy.data.objects.remove(o)
    for o in hidden:
        o.hide_viewport = False
    particles.sync(sc)


def test_spline_emitter(grp):
    """Spline Emitter: made with a spline selected it emits from it; Along spots lie on the spline, Outward leaves
    square to it, Along (direction) leaves along it, Thickness keeps them that far off, Interval gives fixed spots,
    Points sits on the spline's points."""
    import math
    sc = bpy.context.scene
    bpy.ops.curve.primitive_bezier_circle_add(radius=1.0, location=(0, 0, 3.0))
    circ = bpy.context.object
    se = next(o for o in make("pt_splineemitter") if o.get("b4d_type") == "pt_splineemitter")
    check(se.b4d_pe_spline == circ and se.b4d_pe_group == grp, "Spline Emitter made with a spline selected emits from it")
    hidden = _only(grp, se)
    se.b4d_pe_rate, se.b4d_pe_life, se.b4d_pe_spread = 300.0, 0.0, 0.0
    particles.sync(sc)

    def ring(p):
        return math.hypot(math.hypot(p[0], p[1]) - 1.0, p[2] - 3.0)

    def born():                 # where each particle was born: back along its velocity by its age
        pc = cloud(grp)
        pos, vel, age = attr(pc, "position"), attr(pc, "velocity"), attr(pc, "age")
        return [tuple(p[i] - v[i] * a for i in range(3)) for p, v, a in zip(pos, vel, age)], vel

    def along(p, v):            # the share of the velocity along the circle
        t = (-p[1], p[0], 0.0)
        n = math.hypot(t[0], t[1]) or 1.0
        return abs((v[0] * t[0] + v[1] * t[1]) / n) / (math.sqrt(sum(c * c for c in v)) or 1.0)
    play_to(30)
    pc = cloud(grp)
    pos, vel = attr(pc, "position"), attr(pc, "velocity")
    check(280 <= pc.n <= 320, f"Rate 300 per second: about 300 after a second ({pc.n})")
    pos, vel = born()
    check(all(ring(p) < 0.02 for p in pos), "Along: born on the spline")
    check(all(along(p, w) < 0.05 for p, w in zip(pos, vel)), "Outward: they leave square to the spline")
    angs = [math.atan2(p[1], p[0]) for p in pos]
    check(max(angs) - min(angs) > 5.5, "and all round it")
    se.b4d_pe_sdir = "TANGENT"
    se.b4d_pe_thick = 20.0
    particles.sync(sc)
    play_to(5)
    pos, vel = born()
    check(pos and all(along(p, w) > 0.95 for p, w in zip(pos, vel)), "Direction Along: they leave along the spline")
    check(all(abs(ring(p) - 0.2) < 0.02 for p in pos), "Thickness 20 cm: born 20 cm off the spline")
    se.b4d_pe_thick, se.b4d_pe_sdist, se.b4d_pe_sinterval = 0.0, "INTERVAL", 50.0
    particles.sync(sc)
    play_to(10)
    pos = born()[0]
    spots = {(round(p[0], 2), round(p[1], 2)) for p in pos}
    check(len(spots) <= 13 and all(ring(p) < 0.02 for p in pos), f"Interval 50 cm: {len(spots)} fixed spots on a 6.3 m circle")
    se.b4d_pe_ssource = "POINTS"
    particles.sync(sc)
    play_to(10)
    pos = born()[0]
    spots = {(round(p[0], 2), round(p[1], 2)) for p in pos}
    check(pos and len(spots) <= circ.data.resolution_u * 4 and all(ring(p) < 0.02 for p in pos),
          f"Points: born at its {len(spots)} points")
    for o in (se, circ):
        bpy.data.objects.remove(o)
    for o in hidden:
        o.hide_viewport = False
    particles.sync(sc)


def test_kill_spin(em, grp):
    """Kill removes particles everywhere, by a chance per second, or inside its ball or box; Spin turns their
    rotation a full turn every Time seconds, slowed by Friction, about a set axis, their travel or a random one."""
    import math
    from mathutils import Vector
    sc = bpy.context.scene
    saved = {k: getattr(em, k) for k in ("b4d_pe_shape", "b4d_pe_rate", "b4d_pe_per", "b4d_pe_life", "b4d_pe_speed", "b4d_pe_spread", "b4d_pe_direction")}
    hidden = [o for k, o in particles.stages_of(grp, sc) if o != em and not o.hide_viewport]
    for o in hidden:
        o.hide_viewport = True
    em.b4d_pe_shape, em.b4d_pe_rate, em.b4d_pe_per, em.b4d_pe_life = "POINT", 300.0, "SECOND", 0.0
    em.b4d_pe_speed, em.b4d_pe_spread, em.b4d_pe_direction = 100.0, 0.0, "AXIS"
    k = next(o for o in make("pt_kill") if o.get("b4d_type") == "pt_kill")
    check(particles.stages_of(grp, sc)[-1] == ("pt_kill", k), "Kill acts on the group, after the emitter")
    particles.sync(sc)
    play_to(20)
    check(cloud(grp).n == 0, "Kill Everywhere at 100%: none survive")
    k.b4d_pk_chance = 50.0
    play_to(60)
    n = cloud(grp).n
    check(250 <= n <= 400, f"Chance 50% a second: about 325 of 600 left after 2 seconds ({n})")
    eloc = em.matrix_world.translation.copy()
    axis = (em.matrix_world.to_3x3() @ Vector((0, 1, 0))).normalized()
    centre = eloc + axis * 1.0
    k.location = centre
    k.b4d_pk_chance, k.b4d_pk_area, k.b4d_pk_radius = 100.0, "SPHERE", 30.0
    particles.sync(sc)
    play_to(75)
    pos = [Vector(p) for p in attr(cloud(grp), "position") or []]
    check(pos and all((p - centre).length > 0.26 for p in pos), f"Sphere: none inside the ball ({len(pos)} outside it)")
    check(all((p - eloc).dot(axis) < 0.74 for p in pos), "and every one that flew into it died there")
    k.b4d_pk_area, k.b4d_pk_size = "BOX", (60.0, 60.0, 60.0)
    particles.sync(sc)
    play_to(75)
    pos = [Vector(p) for p in attr(cloud(grp), "position") or []]
    check(pos and all((p - eloc).dot(axis) < 0.74 for p in pos), f"Box: every one that flew into it died there ({len(pos)})")
    bpy.data.objects.remove(k)

    sp = next(o for o in make("pt_spin") if o.get("b4d_type") == "pt_spin")
    sp.b4d_ps_time, sp.b4d_ps_axis, sp.b4d_ps_vector = 1.0, "CUSTOM", (0.0, 0.0, 1.0)
    particles.sync(sc)
    play_to(12)
    pc = cloud(grp)
    rot, age = attr(pc, "rotation"), attr(pc, "age")

    def turned(q):
        return 2 * math.acos(max(-1.0, min(1.0, abs(q[0]))))
    ok = rot and all(abs(turned(q) - min((2 * math.pi * a) % (2 * math.pi), 2 * math.pi - (2 * math.pi * a) % (2 * math.pi))) < 0.02
                     for q, a in zip(rot, age))
    check(bool(ok), f"Spin Time 1 s: each particle has turned 360 degrees per second of its age ({len(rot or [])})")
    check(all(abs(q[1]) < 1e-4 and abs(q[3]) < 1e-4 for q in rot), "about the shown Z axis (Blender Y)")
    sp.b4d_ps_friction = 50.0
    play_to(12)
    pc = cloud(grp)
    rot, age = attr(pc, "rotation"), attr(pc, "age")
    oldest = max(range(len(age)), key=lambda i: age[i])
    dt = 1 / 30
    want = sum(2 * math.pi * 0.5 ** (i * dt) * dt for i in range(round(age[oldest] / dt)))
    check(abs(turned(rot[oldest]) - want) < 0.05, f"Friction 50%: slower as they age ({turned(rot[oldest]):.2f} rad, expected {want:.2f})")
    sp.b4d_ps_friction, sp.b4d_ps_axis = 0.0, "TRAVEL"
    particles.sync(sc)
    play_to(6)
    pc = cloud(grp)
    rot, vel = attr(pc, "rotation"), attr(pc, "velocity")
    al = [abs(Vector(q[1:]).normalized().dot(Vector(v).normalized())) for q, v in zip(rot, vel) if Vector(q[1:]).length > 1e-4]
    check(al and min(al) > 0.99, "Travel: about the way they are going")
    sp.b4d_ps_axis = "RANDOM"
    particles.sync(sc)
    play_to(6)
    rot = attr(cloud(grp), "rotation")
    axes = {tuple(round(c, 2) for c in Vector(q[1:]).normalized()) for q in rot if Vector(q[1:]).length > 1e-4}
    check(len(axes) > len(rot) * 0.8, f"Random: each about an axis of its own ({len(axes)} axes)")
    bpy.data.objects.remove(sp)
    for key, v in saved.items():
        setattr(em, key, v)
    for o in hidden:
        o.hide_viewport = False
    particles.sync(sc)


def test_forces(em, grp):
    """Wind brings particles to its speed by Response; Rotation swirls them round its axis; Attractor pulls them in
    under its Speed Limit; Field Force pushes only where its fields reach (a field made with it selected joins its
    list, through the real create path)."""
    import math
    from mathutils import Vector
    from blenda4d import moclone_fx_ui
    try:
        moclone_fx_ui.register()
    except Exception as ex:          # (already registered)
        print("note: fields register:", ex)
    sc = bpy.context.scene
    saved = {k: getattr(em, k) for k in ("b4d_pe_shape", "b4d_pe_rate", "b4d_pe_per", "b4d_pe_life", "b4d_pe_speed", "b4d_pe_spread", "b4d_pe_direction")}
    hidden = [o for k, o in particles.stages_of(grp, sc) if o != em and not o.hide_viewport]
    for o in hidden:
        o.hide_viewport = True
    em.b4d_pe_shape, em.b4d_pe_rate, em.b4d_pe_per, em.b4d_pe_life, em.b4d_pe_speed = "POINT", 300.0, "SECOND", 0.0, 0.0
    eloc = em.matrix_world.translation.copy()

    def snap():
        pc = cloud(grp)
        return [Vector(p) for p in attr(pc, "position")], [Vector(v) for v in attr(pc, "velocity")], attr(pc, "age")

    def one(k):
        for o in bpy.context.view_layer.objects:
            o.select_set(False)
        o = next(o for o in make(k) if o.get("b4d_type") == k)
        o.location = eloc
        return o
    w = one("pt_wind")
    particles.sync(sc)
    play_to(60)
    pos, vel, age = snap()
    i = max(range(len(age)), key=lambda j: age[j])
    want = 2.0 * (1 - 0.5 ** age[i])
    check(abs(vel[i].y - want) < 0.05 * want and abs(vel[i].x) + abs(vel[i].z) < 1e-3,
          f"Wind 200 cm/s, Response 50%: after {age[i]:.2f} s a particle goes {vel[i].y * 100:.0f} cm/s along its Z (expected {want * 100:.0f})")
    bpy.data.objects.remove(w)

    r = one("pt_rotation")
    r.location = eloc + Vector((1.0, 0, 0))
    particles.sync(sc)
    play_to(10)
    pos, vel, age = snap()
    c = r.location
    al = [v.normalized().dot(Vector((0, 0, 1)).cross(p - c).normalized()) for p, v in zip(pos, vel) if v.length > 1e-6]
    check(al and min(al) > 0.99, "Rotation: they swirl round its Y axis, counter-clockwise from above")
    bpy.data.objects.remove(r)

    a = one("pt_attractor")
    a.location = eloc + Vector((0, 0, 1.0))
    a.b4d_pf_limit = 20.0
    particles.sync(sc)
    play_to(45)
    pos, vel, age = snap()
    check(max(v.length for v in vel) <= 0.2001, f"Attractor Speed Limit 20 cm/s: none faster ({max(v.length for v in vel) * 100:.1f})")
    check(all(v.dot(a.location - p) > 0 for p, v in zip(pos, vel) if v.length > 1e-6), "and they head for its centre")
    bpy.data.objects.remove(a)

    ff = one("pt_fieldforce")
    ff.select_set(True)
    bpy.context.view_layer.objects.active = ff
    particles.sync(sc)
    play_to(15)
    pos, vel, age = snap()
    check(all(v.y > 0.01 for v, g in zip(vel, age) if g > 0.1), "Field Force with no fields: pushes everywhere along its Z")
    sph = next(o for o in make("fd_sphere") if o.get("b4d_type") == "fd_sphere")
    check([f.obj for f in ff.b4d_field_list] == [sph], "a Spherical Field made with the Field Force selected joins its Fields list")
    sph.location = eloc + Vector((10, 10, 10))
    bpy.context.view_layer.update()
    play_to(15)
    pos, vel, age = snap()
    check(all(v.length < 1e-6 for v in vel), "the list rebuilt the force on its own: with the field far away, nothing moves")
    sph.location = eloc
    sph.b4d_fd_radius = 1000.0
    play_to(15)
    pos, vel, age = snap()
    check(all(v.y > 0.01 for v, g in zip(vel, age) if g > 0.1), "moved over the particles, the field lets it push them")
    for o in (ff, sph):
        bpy.data.objects.remove(o)
    for key, v in saved.items():
        setattr(em, key, v)
    for o in hidden:
        o.hide_viewport = False
    particles.sync(sc)


def test_collide(em, grp):
    """Collide: particles fired at a floor with a Collider Body tag stop at it and bounce; Kill removes them."""
    sc = bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=20.0, location=(0, 0, -1.0))
    floor = bpy.context.object
    bpy.ops.rigidbody.object_add(type="PASSIVE")
    em.rotation_euler = (-1.5708, 0.0, 0.0)              # fire straight down
    em.b4d_pe_speed = 300.0
    em.b4d_pe_life = 0.0
    col = next(o for o in make("pt_collide") if o.get("b4d_type") == "pt_collide")
    particles.sync(sc)
    play_to(40)
    pc = cloud(grp)
    zs = [p[2] for p in attr(pc, "position")]
    check(min(zs) > -1.0 - 1e-3, f"no particle passes through the floor (lowest {min(zs):.3f})")
    check(any(v[2] > 0.1 for v in attr(pc, "velocity")), "and some bounce back up")
    col.b4d_pc_mode = "KILL"
    particles.sync(sc)
    play_to(40)
    zs = [p[2] for p in attr(cloud(grp), "position")]
    check(zs and min(zs) > -1.0 and max(zs) <= 0.0, f"Kill: they die at the floor ({len(zs)} still falling)")
    floor.hide_viewport = True
    particles.sync(sc)
    play_to(40)
    zs = [p[2] for p in attr(cloud(grp), "position")]
    check(min(zs) < -1.5, "a hidden collider is not hit")
    for o in (col, floor):
        bpy.data.objects.remove(o)
    em.rotation_euler = (0.0, 0.0, 0.0)
    em.b4d_pe_speed = 100.0
    em.b4d_pe_life = 20.0
    particles.sync(sc)


def test_push(em, grp):
    """Push Objects: a stream of particles shoves a Rigid Body box along a floor; without it the box stays put."""
    sc = bpy.context.scene
    bpy.ops.mesh.primitive_plane_add(size=20.0, location=(0, 0, 0))
    floor = bpy.context.object
    bpy.ops.rigidbody.object_add(type="PASSIVE")
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))
    box = bpy.context.object
    bpy.ops.rigidbody.object_add(type="ACTIVE")
    box.rigid_body.mass = 1.0
    sc.rigidbody_world.point_cache.frame_start = 0
    em.location = (-2.0, 0.0, 0.5)
    em.rotation_euler = (0.0, 0.0, -1.5708)              # fire along +X, at the box
    em.b4d_pe_shape = "RECTANGLE"
    em.b4d_pe_size = (30.0, 30.0, 30.0)
    em.b4d_pe_rate = 600.0
    em.b4d_pe_speed = 600.0
    em.b4d_pe_life = 0.0
    col = next(o for o in make("pt_collide") if o.get("b4d_type") == "pt_collide")
    col.b4d_pc_mass = 50.0
    moved = {}
    for push in (False, True):
        col.b4d_pc_push = push
        particles.sync(sc)
        play_to(60)
        moved[push] = box.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.translation.x
    check(abs(moved[False]) < 0.01, f"without Push Objects the box stays put ({moved[False]:.3f} m)")
    check(moved[True] > 0.2, f"with it, the particles shove the box along (+{moved[True]:.2f} m in 2 seconds)")
    fields = [o for o in sc.objects if o.get("b4d_push_body") == box.name]
    check(len(fields) == 1 and fields[0].get("b4d_internal") and fields[0].hide_get(), "through one hidden field of its own")
    for o in (col, floor, box, *fields):
        bpy.data.objects.remove(o)
    em.location = (0.0, 0.0, 0.0)
    em.rotation_euler = (0.0, 0.0, 0.0)
    em.b4d_pe_speed = 100.0
    em.b4d_pe_life = 20.0
    em.b4d_pe_rate = 300.0
    particles.sync(sc)


def volume(grp):
    """Render as Volume: the group's geometry becomes a cloud with density, color and mask grids (shown in the viewport
    here, since a headless run evaluates as the viewport does)."""
    sc = bpy.context.scene
    grp.b4d_pg_render = "VOLUME"
    grp.b4d_pg_vol_view = True
    particles.sync(sc)
    play_to(30)
    geo = grp.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
    vol = geo.volume
    names = sorted(g.name for g in vol.grids) if vol is not None else []
    check(all(n in names for n in ("density", "color", "mask")), f"Volume makes a cloud with its own grids ({names})")
    grp.b4d_pg_vol_view = False
    particles.sync(sc)
    play_to(2)
    geo = grp.evaluated_get(bpy.context.evaluated_depsgraph_get()).evaluated_geometry()
    check(geo.volume is None, "and leaves the viewport to the particles unless Show in Viewport is on")
    grp.b4d_pg_render = "SOLID"
    particles.sync(sc)


def main():
    setup()
    em, grp = test_basic()
    test_stages(em, grp)
    test_mappers(em, grp)
    test_mesh_emitter(grp)
    test_mesh_restriction(grp)
    test_spline_emitter(grp)
    test_kill_spin(em, grp)
    test_forces(em, grp)
    test_collide(em, grp)
    test_push(em, grp)
    timing(em, grp, 100_000, "100k")
    timing(em, grp, 1_000_000, "1M")
    volume(grp)
    render(grp)
    print("PARTICLES ENGINE", "PASSED" if not FAIL else f"FAILED {len(FAIL)}: {FAIL}", flush=True)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    print("PARTICLES ENGINE CRASHED", flush=True)
sys.stdout.flush()
os._exit(0)
